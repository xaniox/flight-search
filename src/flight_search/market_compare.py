"""Compare one exact itinerary across the Google Flights markets: resolve it, plan
and run the requests, rank the markets and build the result."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from functools import partial
from threading import Event
from typing import Any

from flight_search import fli_api, links
from flight_search.booking_browser import (
    UNCHECKED,
    BookingBrowser,
    BookingBrowserUnavailable,
    BookingItem,
    BrowserBooking,
    PagesUnanswered,
    vendor_label,
)
from flight_search.combine import LEG_ADAPTER, FlightOption, one_offer_per_flight
from flight_search.config import SearchSettings
from flight_search.markets import Market, load_markets
from flight_search.oneway import OnewayResult
from flight_search.search import SearchResult
from flight_search.web_results import (
    OutboundProjection,
    combination_id,
    confirmed_pairs,
)
from flight_search.windows import HourBounds

#: The abort thresholds of discovery and one-way (ADR 0003), shared by the
#: shopping phase so a throttled comparison does not keep spending requests.
MIN_CONSECUTIVE_FAILURES = 8
FAILURE_RATIO = 0.1
RATIO_MIN_DONE = 20
#: The vendor phase aborts on a wider share: one broken page is common.
VENDOR_FAILURE_RATIO = 0.25
#: Beside the own market so many cheaper ones get a round-trip price: each is one
#: page more at Google (ADR 0005).
MAX_ROUND_TRIPS = 10

#: The reason the history keeps for a comparison that ended at the own market.
OWN_MARKET_STOP = "stopped: a flight is not listed in the market of the search"


class UnknownTarget(LookupError):
    """The selected row does not identify a target of the current result."""


@dataclass(frozen=True, slots=True)
class Match:
    """The option that matches a target physical itinerary."""

    option: FlightOption | None
    status: str
    position: int | None = None


@dataclass(frozen=True, slots=True)
class MarketLeg:
    """One direction of a market comparison, in the reference currency.

    ``raw_options`` is the whole answer in Google's order for the market
    history: None when no answer came, ``()`` for an empty one. ``option`` is
    ``raw_options[selected_position]``. ``shopping_finished_at`` is None when
    the request was never sent.
    """

    status: str
    option: FlightOption | None = None
    error: str | None = None
    raw_options: tuple[FlightOption, ...] | None = None
    selected_position: int | None = None
    shopping_finished_at: datetime | None = None


def _money(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


@dataclass(frozen=True, slots=True)
class MarketResult:
    """One market's price for the target's required legs.

    ``confirmed_roundtrip`` is the ticket for both flights.
    """

    code: str
    name: str
    outbound: MarketLeg
    return_leg: MarketLeg | None
    confirmed_outbound: BrowserBooking = UNCHECKED
    confirmed_return: BrowserBooking = UNCHECKED
    confirmed_roundtrip: BrowserBooking = UNCHECKED

    @property
    def _legs(self) -> list[tuple[MarketLeg, BrowserBooking]]:
        legs = [(self.outbound, self.confirmed_outbound)]
        if self.return_leg is not None:
            legs.append((self.return_leg, self.confirmed_return))
        return legs

    @property
    def status(self) -> str:
        """The market status: priced only when every required leg is priced."""
        return next(
            (leg.status for leg, _ in self._legs if leg.status != "priced"), "priced"
        )

    @property
    def vendor_eligible(self) -> bool:
        """Whether every required leg retained an option to book."""
        return all(leg.option is not None for leg, _ in self._legs)

    @property
    def total(self) -> float | None:
        """The summed leg prices, or None when the market is not fully priced."""
        if self.status != "priced":
            return None
        return sum(leg.option.price for leg, _ in self._legs if leg.option is not None)

    @property
    def misses_flight(self) -> bool:
        """Whether the market answered without one of the flights."""
        return any(leg.status == "not_seen" for leg, _ in self._legs)

    @property
    def confirmation_status(self) -> str:
        """Whether every required leg, some of them, or none were confirmed."""
        confirmed = [booking.price is not None for _, booking in self._legs]
        if all(confirmed):
            return "full"
        return "partial" if any(confirmed) else "none"

    @property
    def confirmed_total(self) -> float | None:
        """Vendor prices where confirmed, shopping prices for the other legs."""
        if self.confirmation_status == "none":
            return None
        total = 0.0
        for leg, booking in self._legs:
            price = booking.price
            if price is None:
                # A no-price or wrong-currency shopping leg has no usable
                # reference-currency price to fall back to.
                if leg.option is None or leg.status != "priced":
                    return None
                price = leg.option.price
            total += price
        return total

    @property
    def ranking_total(self) -> float | None:
        """The price of separate tickets: the confirmed total when available,
        otherwise the shopping total."""
        if self.confirmation_status in ("full", "partial"):
            return self.confirmed_total
        return self.total

    @property
    def one_ticket(self) -> bool:
        """Whether the round-trip ticket is cheaper than separate tickets."""
        both = _money(self.confirmed_roundtrip.price)
        separate = _money(self.ranking_total)
        return both is not None and (separate is None or both < separate)

    @property
    def best_total(self) -> float | None:
        """The price of the better ticket, by which the markets are ranked."""
        if self.one_ticket:
            return self.confirmed_roundtrip.price
        return self.ranking_total

    @property
    def ranked(self) -> bool:
        """Whether this market has a total that can be ranked."""
        return self.best_total is not None

    @property
    def conversion_rank(self) -> int:
        """0 when each flight of the better ticket has a vendor that charges the
        reference currency, 1 when one is converted, 2 without a vendor price."""
        bookings = (
            [self.confirmed_roundtrip]
            if self.one_ticket
            else [booking for _, booking in self._legs]
        )
        vendors = [booking.offers for booking in bookings]
        if not all(vendors):
            return 2
        charged_directly = all(
            any(offer.original is None for offer in offers) for offers in vendors
        )
        return 0 if charged_directly else 1

    @property
    def checked(self) -> bool:
        """Whether the better ticket consists of vendor prices alone."""
        return self.conversion_rank < 2


def _market_order(result: MarketResult) -> tuple:
    """The best total first, then ``conversion_rank`` and the English name; markets
    without a price last, by code."""
    best = _money(result.best_total)
    if best is None:
        return (True, 0.0, 0, "", result.code)
    name = result.name.casefold()
    return (False, best, result.conversion_rank, name, result.code)


def _cheaper_markets(
    results: Iterable[MarketResult], own: str | None
) -> list[MarketResult]:
    """The markets with a lower best total than the own one, in the order of the
    result; every market with a price when the own one has none."""
    ranked = sorted((r for r in results if r.ranked), key=_market_order)
    limit = next((_money(r.best_total) for r in ranked if r.code == own), None)
    if limit is None:
        return ranked
    return [
        r
        for r in ranked
        if (total := _money(r.best_total)) is not None and total < limit
    ]


@dataclass(frozen=True, slots=True)
class ComparisonTarget:
    """The exact flights, dates and IDs a market comparison will search for."""

    kind: str
    id: str
    label: str
    currency: str
    outbound: FlightOption
    return_option: FlightOption | None
    outbound_date: date
    return_date: date | None
    outbound_id: str
    return_id: str | None
    adults: int = 1

    def summary(self) -> dict:
        """The target fields the browser dialog shows."""
        return {
            "kind": self.kind,
            "id": self.id,
            "outbound_id": self.outbound_id,
            "return_id": self.return_id,
            "label": self.label,
            "currency": self.currency,
            "outbound": _leg_summary(self.outbound, self.outbound_date),
            "return": (
                _leg_summary(self.return_option, self.return_date)
                if self.return_option is not None and self.return_date is not None
                else None
            ),
            "adults": self.adults,
        }

    def settings(self, base: SearchSettings) -> SearchSettings:
        """The search settings this comparison uses for its market searches."""
        return replace(base, adults=self.adults)


def target_for_flights(
    outbound: FlightOption, returning: FlightOption | None, *, adults: int
) -> ComparisonTarget:
    """Describe cached flights independently of a browser search."""
    day = _departure_date(outbound)
    return_day = _departure_date(returning) if returning is not None else None
    return_id = returning.identity if returning is not None else None
    return ComparisonTarget(
        kind="pair" if returning is not None else "oneway",
        id=combination_id(outbound.identity, return_id)
        if return_id
        else outbound.identity,
        label=_label(outbound, day, return_day),
        currency=outbound.currency,
        outbound=outbound,
        return_option=returning,
        outbound_date=day,
        return_date=return_day,
        outbound_id=outbound.identity,
        return_id=return_id,
        adults=adults,
    )


def _leg_summary(option: FlightOption, day: date) -> dict:
    return {
        "route": f"{option.origin} → {option.destination}",
        "date": day.isoformat(),
        "flights": [LEG_ADAPTER.dump_python(leg, mode="json") for leg in option.legs],
        "duration": option.duration,
        "layovers": [
            {"airport": airport, "minutes": minutes}
            for airport, minutes in option.layovers
        ],
    }


def _label(option: FlightOption, depart: date, ret: date | None = None) -> str:
    route = f"{option.origin} → {option.destination}"
    if ret is None:
        return f"{route} · {depart.isoformat()}"
    return f"{route} · {depart.isoformat()} – {ret.isoformat()}"


def _departure_date(option: FlightOption) -> date:
    return datetime.fromisoformat(option.departure).date()


def resolve_target(
    result: SearchResult | OnewayResult,
    *,
    kind: str,
    settings: SearchSettings,
    row: str | None = None,
    outbound: str | None = None,
    return_id: str | None = None,
    outbound_projection: OutboundProjection | None = None,
    adults: int | None = None,
) -> ComparisonTarget:
    """Resolve a browser row or combination to its exact comparison target.

    The flight data always comes from the current result or its stored
    projection; the browser only supplies IDs. Raises ``UnknownTarget`` when
    the IDs do not identify a row that can still be compared.
    """
    if kind == "pair":
        if not isinstance(result, SearchResult) or row is None:
            raise UnknownTarget("a pair comparison needs a search result row.")
        resolved = _pair_target(result, row, settings)
    elif kind == "combination":
        if outbound is None or return_id is None or outbound_projection is None:
            raise UnknownTarget(
                "a combination comparison needs an outbound and a return row."
            )
        resolved = _combination_target(outbound, return_id, outbound_projection)
    elif kind == "oneway":
        if not isinstance(result, OnewayResult) or row is None:
            raise UnknownTarget("a one-way comparison needs a one-way result row.")
        resolved = _oneway_target(result, row)
    else:
        raise UnknownTarget(f"unknown comparison kind {kind!r}.")
    return replace(
        resolved,
        adults=settings.adults if adults is None else adults,
    )


def _pair_target(
    result: SearchResult, row: str, settings: SearchSettings
) -> ComparisonTarget:
    for pair in confirmed_pairs(result, settings):
        if pair.id != row:
            continue
        itinerary = pair.itinerary
        return ComparisonTarget(
            kind="pair",
            id=pair.id,
            label=_label(itinerary.out, itinerary.depart_date, itinerary.return_date),
            currency=itinerary.out.currency,
            outbound=itinerary.out,
            return_option=itinerary.ret,
            outbound_date=itinerary.depart_date,
            return_date=itinerary.return_date,
            outbound_id=itinerary.out.identity,
            return_id=itinerary.ret.identity,
        )
    raise UnknownTarget(f"unknown pair row {row!r}.")


def _combination_target(
    outbound_id: str, return_id: str, projection: OutboundProjection
) -> ComparisonTarget:
    pair = projection.pair(outbound_id, return_id)
    if pair is None:
        raise UnknownTarget(f"unknown combination {outbound_id!r}/{return_id!r}.")
    outbound, inbound = pair
    if outbound.identity != outbound_id or inbound.identity != return_id:
        raise UnknownTarget(f"unknown combination {outbound_id!r}/{return_id!r}.")
    outbound_date = _departure_date(outbound)
    return_date = _departure_date(inbound)
    return ComparisonTarget(
        kind="combination",
        id=combination_id(outbound_id, return_id),
        label=_label(outbound, outbound_date, return_date),
        currency=outbound.currency,
        outbound=outbound,
        return_option=inbound,
        outbound_date=outbound_date,
        return_date=return_date,
        outbound_id=outbound_id,
        return_id=return_id,
    )


def _oneway_target(result: OnewayResult, row: str) -> ComparisonTarget:
    matching = one_offer_per_flight(
        flight.option
        for city in result.cities
        for flight in city.flights
        if flight.option.identity == row
    )
    if not matching:
        raise UnknownTarget(f"unknown one-way row {row!r}.")
    [outbound] = matching
    return target_for_flights(outbound, None, adults=SearchSettings().adults)


def _as_datetime(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


@dataclass(frozen=True, slots=True)
class _LegIdentity:
    """The fields that identify a physical flight on either side."""

    origin: str
    destination: str
    departure: datetime
    arrival: datetime
    selling: str
    flight_number: str
    operator: str
    operator_reported: bool


def _leg_identity(leg: Any) -> _LegIdentity:
    return _LegIdentity(
        origin=leg.origin,
        destination=leg.destination,
        departure=_as_datetime(leg.departure),
        arrival=_as_datetime(leg.arrival),
        selling=leg.airline,
        flight_number=str(leg.flight_number),
        operator=leg.operating_airline,
        operator_reported=bool(leg.operating_airline_reported),
    )


def _legs_match(target: _LegIdentity, candidate: _LegIdentity) -> bool:
    if (target.origin, target.destination) != (
        candidate.origin,
        candidate.destination,
    ):
        return False
    if target.departure != candidate.departure or target.arrival != candidate.arrival:
        return False

    if target.operator_reported and candidate.operator_reported:
        return target.operator == candidate.operator
    if not target.operator_reported and not candidate.operator_reported:
        return (
            target.selling == candidate.selling
            and target.flight_number == candidate.flight_number
        )

    # Only one side reported an operator. Codeshares still match when the
    # reported operator is the other side's seller; a shared flight number
    # across unrelated airlines is not enough.
    reported, unreported = (
        (target, candidate) if target.operator_reported else (candidate, target)
    )
    return reported.operator == unreported.selling


def matches_physical(target: FlightOption, candidate: FlightOption) -> bool:
    """Whether a result is the same physical itinerary as the target.

    Codeshares match when the reported operators, route and scheduled times
    agree, even if their marketing flight numbers differ.
    """
    if len(candidate.legs) != len(target.legs):
        return False
    try:
        legs = [_leg_identity(leg) for leg in candidate.legs]
    except (AttributeError, TypeError, ValueError):
        return False
    return all(
        _legs_match(_leg_identity(target_leg), candidate_leg)
        for target_leg, candidate_leg in zip(target.legs, legs, strict=True)
    )


def best_matching_result(
    target: FlightOption, results: Iterable[FlightOption]
) -> Match:
    """The cheapest physical match, or nothing seen."""
    best: FlightOption | None = None
    best_position: int | None = None
    for position, option in enumerate(results):
        if not matches_physical(target, option):
            continue
        # Strictly cheaper: of two equal matches the first one stays.
        if best is None or option.price < best.price:
            best, best_position = option, position
    if best is not None:
        return Match(option=best, status="priced", position=best_position)
    return Match(option=None, status="not_seen")


def departure_hour_restriction(target: FlightOption) -> HourBounds | None:
    """Focus the market search on the target's first-leg departure hour."""
    if not target.legs:
        return None
    hour = datetime.fromisoformat(target.legs[0].departure).hour
    if hour == 0:
        return None
    return HourBounds(earliest_departure=hour, latest_departure=hour)


def fetch_market_leg(
    target: FlightOption,
    day: date,
    market: Market,
    settings: SearchSettings,
    *,
    transport: Callable[..., list[Any]] | None = None,
) -> MarketLeg:
    """Search one direction in one market and classify the matched result."""
    market_settings = replace(settings, country=market.code)
    search = transport if transport is not None else fli_api.detail_results
    # Two error boundaries: a transport error leaves no answer, an error in
    # matching keeps the answer for the history.
    try:
        raw = tuple(
            search(
                [target.origin],
                [target.destination],
                day,
                departure_hour_restriction(target),
                market_settings,
            )
        )
    except Exception as exc:  # noqa: BLE001 - one bad market must not stop the job
        return MarketLeg(
            "failed",
            error=f"{type(exc).__name__}: {exc}",
            shopping_finished_at=datetime.now(UTC),
        )
    answered = partial(
        MarketLeg, raw_options=raw, shopping_finished_at=datetime.now(UTC)
    )
    try:
        match = best_matching_result(target, raw)
    except Exception as exc:  # noqa: BLE001 - one bad market must not stop the job
        return answered("failed", error=f"{type(exc).__name__}: {exc}")
    if match.option is None or match.status != "priced":
        return answered("not_seen")
    if match.option.currency != settings.currency:
        status = "currency_mismatch"
    else:
        status = "priced"
    return answered(status, option=match.option, selected_position=match.position)


def _cancelled(cancel: Event | None, stop: Event | None) -> bool:
    return (cancel is not None and cancel.is_set()) or (
        stop is not None and stop.is_set()
    )


def compare_market(
    target: ComparisonTarget,
    market: Market,
    settings: SearchSettings,
    *,
    transport: Callable[..., list[Any]] | None = None,
    cancel: Event | None = None,
    stop: Event | None = None,
) -> MarketResult:
    """Fetch and classify every required leg of ``target`` in one market."""
    return_option = target.return_option
    return_date = target.return_date
    has_return = return_option is not None and return_date is not None
    if _cancelled(cancel, stop):
        return MarketResult(
            market.code,
            market.name,
            MarketLeg("failed", error="cancelled"),
            MarketLeg("failed", error="cancelled") if has_return else None,
        )
    outbound = fetch_market_leg(
        target.outbound, target.outbound_date, market, settings, transport=transport
    )
    return_leg = None
    if return_option is not None and return_date is not None:
        if _cancelled(cancel, stop):
            return_leg = MarketLeg("failed", error="cancelled")
        else:
            return_leg = fetch_market_leg(
                return_option,
                return_date,
                market,
                settings,
                transport=transport,
            )
    return MarketResult(market.code, market.name, outbound, return_leg)


@dataclass(frozen=True, slots=True)
class MarketComparisonPlan:
    """The markets one comparison will search and its request estimate.

    ``booking_pages`` are the most booking pages that can be due, each once.
    """

    target: ComparisonTarget
    markets: tuple[Market, ...]
    requests: int
    booking_pages: int
    passes: int = 1

    @property
    def vendor_requests(self) -> int:
        """The booking pages opened when none needs a second load of its own."""
        return self.booking_pages * self.passes

    @property
    def vendor_requests_max(self) -> int:
        """The most pages opened: every booking page twice."""
        return self.booking_pages * 2


def plan_market_comparison(
    target: ComparisonTarget,
    markets: Iterable[Market] | None = None,
    *,
    thorough: bool = False,
) -> MarketComparisonPlan:
    """Plan one comparison across the full snapshot or a given market list."""
    snapshot = tuple(load_markets() if markets is None else markets)
    oneway = target.kind == "oneway"
    requests = len(snapshot) * (1 if oneway else 2)
    round_trips = 0 if oneway else min(len(snapshot), MAX_ROUND_TRIPS + 1)
    return MarketComparisonPlan(
        target,
        snapshot,
        requests,
        requests + round_trips,
        passes=2 if thorough else 1,
    )


class _VendorCancel:
    """Stop the browser phase on either outer cancellation or a failure abort."""

    def __init__(self, outer: Event, stop: Event) -> None:
        self.outer = outer
        self.stop = stop

    def is_set(self) -> bool:
        return self.outer.is_set() or self.stop.is_set()


#: The index of a result, the field its booking goes to, and the page to open.
_DuePage = tuple[int, str, BookingItem]


class MarketComparisonJob:
    """Run one comparison plan.

    ``results`` holds the finished markets in plan order, also after ``run`` was
    cancelled or raised; only the thread of ``run`` writes them.
    """

    def __init__(
        self,
        plan: MarketComparisonPlan,
        settings: SearchSettings,
        *,
        transport: Callable[..., list[Any]] | None = None,
        booking_provider: Any | None = None,
        workers: int = 6,
        browser_concurrency: int | None = None,
        thorough: bool = False,
        all_markets: bool = False,
    ) -> None:
        if workers < 1:
            raise ValueError("a comparison job needs at least one worker.")
        if browser_concurrency is not None and browser_concurrency < 1:
            raise ValueError("the booking browser needs at least one worker.")
        self.plan = plan
        self.settings = settings
        self.transport = transport
        self.booking_provider = booking_provider
        self.workers = workers
        self.browser_concurrency = browser_concurrency or workers
        self.thorough = thorough
        self.all_markets = all_markets
        self.vendor_error: str | None = None
        self.shopping_error: str | None = None
        self.stopped_at_own_market = False
        self._results: dict[int, MarketResult] = {}

    @property
    def results(self) -> list[MarketResult]:
        return [self._results[index] for index in sorted(self._results)]

    def run(
        self,
        *,
        cancel: Event,
        on_phase: Callable[[str, int, int], None],
    ) -> None:
        """Fetch every market, then price every eligible leg in one browser phase
        and the round-trip tickets of the cheapest markets in another.

        The own market (``settings.country``) goes first and alone. When it
        does not list a flight, the run ends there with
        ``stopped_at_own_market``, unless ``all_markets`` asks for the rest.
        Cancellation drops queued work and waits for started requests to finish
        before the shared comparison slot can be released. A shopping abort
        keeps the results it collected and skips the browser phase. A browser
        failure is recorded on ``vendor_error`` and never raised; after one no
        round trip is priced.
        """
        self.vendor_error = None
        self.shopping_error = None
        self.stopped_at_own_market = False
        results = self._results = {}
        owners: dict[Future[MarketResult | None], int] = {}
        pending: set[Future[MarketResult | None]] = set()
        total_markets = len(self.plan.markets)
        own = self.settings.country
        ordered = sorted(
            enumerate(self.plan.markets), key=lambda entry: entry[1].code != own
        )
        check_own = not self.all_markets and bool(ordered) and ordered[0][1].code == own
        markets = iter(ordered)
        stop = Event()

        def submit_next() -> bool:
            """Submit one more market unless the phase must stop first."""
            for index, market in markets:
                if cancel.is_set() or stop.is_set():
                    return False
                future = executor.submit(self._fetch, market, cancel, stop)
                pending.add(future)
                owners[future] = index
                return True
            return False

        on_phase("searching", 0, total_markets)
        executor = ThreadPoolExecutor(max_workers=self.workers)
        try:
            # Keep only a worker's worth of requests in flight, so an abort
            # stops queued markets instead of sending all of them. The own
            # market starts alone: its answer decides whether others follow.
            for _ in range(1 if check_own else self.workers):
                if not submit_next():
                    break
            done_count = 0
            failed = 0
            consecutive_failures = 0
            while pending and not cancel.is_set():
                finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in finished:
                    result = future.result()
                    if result is None:
                        continue
                    results[owners[future]] = result
                    done_count += 1
                    if check_own and result.code == own and result.misses_flight:
                        self.stopped_at_own_market = True
                        stop.set()
                    if result.status == "failed":
                        failed += 1
                        consecutive_failures += 1
                        if not stop.is_set() and (
                            consecutive_failures >= MIN_CONSECUTIVE_FAILURES
                            or (
                                done_count >= RATIO_MIN_DONE
                                and failed / done_count > FAILURE_RATIO
                            )
                        ):
                            stop.set()
                    else:
                        consecutive_failures = 0
                on_phase("searching", len(results), total_markets)
                # After an abort, only drain the requests already in flight;
                # submit_next adds nothing while stop is set.
                while len(pending) < self.workers and submit_next():
                    pass
            if cancel.is_set() or stop.is_set():
                # Google was asked already, so the answers of started requests count.
                started = [future for future in pending if not future.cancel()]
                for future in started:
                    result = future.result()
                    if result is not None:
                        results[owners[future]] = result
            if stop.is_set() and not cancel.is_set() and not self.stopped_at_own_market:
                self.shopping_error = (
                    f"shopping phase aborted after {failed} of "
                    f"{done_count} markets failed"
                )
        finally:
            executor.shutdown(
                wait=True, cancel_futures=cancel.is_set() or stop.is_set()
            )
        if not cancel.is_set() and not stop.is_set():
            self._price_vendors(cancel, on_phase)
            self._price_round_trips(cancel, on_phase)

    def _fetch(self, market: Market, cancel: Event, stop: Event) -> MarketResult | None:
        if _cancelled(cancel, stop):
            return None
        return compare_market(
            self.plan.target,
            market,
            self.settings,
            transport=self.transport,
            cancel=cancel,
            stop=stop,
        )

    def _price_vendors(
        self, cancel: Event, on_phase: Callable[[str, int, int], None]
    ) -> None:
        """Price every required leg of every vendor-eligible market."""
        target = self.plan.target
        pages: list[_DuePage] = []
        for index, result in sorted(self._results.items()):
            if not result.vendor_eligible:
                continue
            market = Market(result.code, result.name)
            item = BookingItem(market, (target.outbound,))
            pages.append((index, "confirmed_outbound", item))
            if target.return_option is not None:
                item = BookingItem(market, (target.return_option,))
                pages.append((index, "confirmed_return", item))
        self._price_pages("vendors", pages, cancel, on_phase, VENDOR_FAILURE_RATIO)

    def _price_round_trips(
        self, cancel: Event, on_phase: Callable[[str, int, int], None]
    ) -> None:
        """Price one ticket for both flights in the own and the cheapest markets."""
        if self.plan.target.return_option is None or self.vendor_error is not None:
            return
        own = self.settings.country
        indexes = {result.code: index for index, result in self._results.items()}
        candidates = [result for result in self.results if result.code == own]
        candidates += _cheaper_markets(self.results, own)[:MAX_ROUND_TRIPS]
        pages: list[_DuePage] = []
        for result in candidates:
            outbound = result.outbound.option
            inbound = result.return_leg.option if result.return_leg else None
            if outbound is not None and inbound is not None:
                market = Market(result.code, result.name)
                item = BookingItem(market, (outbound, inbound))
                pages.append((indexes[result.code], "confirmed_roundtrip", item))
        # So few pages that a share of failures says nothing.
        self._price_pages("roundtrip", pages, cancel, on_phase, None)

    def _price_pages(
        self,
        phase: str,
        pages: list[_DuePage],
        cancel: Event,
        on_phase: Callable[[str, int, int], None],
        failure_ratio: float | None,
    ) -> None:
        """Open the booking pages of one phase and keep each answer in its result.

        A share of failures above ``failure_ratio`` ends the phase with
        ``vendor_error``.
        """
        if not pages or cancel.is_set():
            return

        provider = (
            self.booking_provider
            if self.booking_provider is not None
            else BookingBrowser(
                self.settings,
                thorough=self.thorough,
                concurrency=self.browser_concurrency,
            )
        )
        done = 0
        total = len(pages)
        places = {id(item): (index, name) for index, name, item in pages}
        stop = Event()
        vendor_cancel = _VendorCancel(cancel, stop)
        failed = 0
        aborted = False

        def record(item: BookingItem, booking: BrowserBooking) -> None:
            nonlocal done, failed, aborted
            index, name = places[id(item)]
            self._results[index] = replace(self._results[index], **{name: booking})
            done += 1
            if booking.status == "failed":
                failed += 1
            if (
                not aborted
                and failure_ratio is not None
                and failed > total * failure_ratio
            ):
                aborted = True
                stop.set()
                if not cancel.is_set() and self.vendor_error is None:
                    self.vendor_error = (
                        f"aborted after {failed} of {done} booking pages failed"
                    )
            on_phase(phase, done, total)

        on_phase(phase, 0, total)
        try:
            provider.price_many(
                [item for _, _, item in pages], cancel=vendor_cancel, progress=record
            )
        except (BookingBrowserUnavailable, PagesUnanswered) as exc:
            if not cancel.is_set():
                self.vendor_error = str(exc) or type(exc).__name__
        except Exception as exc:  # noqa: BLE001 - vendor failure must not raise
            if not cancel.is_set():
                self.vendor_error = f"{type(exc).__name__}: {exc}"


def winner_code(results: Iterable[MarketResult]) -> str | None:
    """The code of the first market with a price in the result, or None."""
    ranked = [result for result in results if result.ranked]
    return min(ranked, key=_market_order).code if ranked else None


def _sections(results: Iterable[MarketResult], own: str | None) -> dict[str, str]:
    """The part of the result each market stands in, by code.

    The best total is compared with that of the own market. When that one has no
    price, the markets with the lowest total are the cheaper ones.
    """
    results = list(results)
    totals = {result.code: _money(result.best_total) for result in results}
    own_total = totals.get(own) if own is not None else None
    lowest = min((t for t in totals.values() if t is not None), default=None)

    def section(result: MarketResult) -> str:
        total = totals[result.code]
        if result.code == own:
            return "own"
        if total is None:
            return "unchecked"
        if total == lowest if own_total is None else total < own_total:
            return "cheaper"
        if not result.checked:
            return "unchecked"
        return "same" if total == own_total else "more"

    return {result.code: section(result) for result in results}


def _offer_payload(offer: fli_api.VendorOffer, *, clickable: bool) -> dict:
    original = offer.original
    click = offer.click if clickable else None
    return {
        "vendor": vendor_label(offer),
        "original": (
            {"amount": _money(original.amount), "currency": original.currency}
            if original is not None
            else None
        ),
        "click": (
            {"url": click.url, "fields": [list(field) for field in click.fields]}
            if click is not None
            else None
        ),
    }


def _confirmed_payload(booking: BrowserBooking, *, clickable: bool) -> dict | None:
    """The browser fields of one vendor confirmation, if it was checked."""
    if booking.status is None:
        return None
    offers = booking.offers
    return {
        "status": booking.status,
        "price": _money(booking.price),
        "currency": booking.currency if offers else None,
        "offers": [_offer_payload(offer, clickable=clickable) for offer in offers],
        "error": booking.error,
    }


def _leg_payload(
    leg: MarketLeg,
    confirmed: BrowserBooking,
    settings: SearchSettings,
    fallback: FlightOption,
    *,
    clickable: bool,
) -> dict:
    """One direction of a market row, with its link in that market's locale."""
    option = leg.option
    link_option = option if option is not None else fallback
    return {
        "status": leg.status,
        "price": _money(option.price) if option is not None else None,
        "currency": option.currency if option is not None else None,
        "booking_url": links.leg_url(link_option, settings),
        "confirmed": _confirmed_payload(confirmed, clickable=clickable),
        "error": leg.error,
    }


def market_payload(
    result: MarketResult,
    target: ComparisonTarget,
    settings: SearchSettings,
    section: str,
    *,
    vendor_forms: bool = True,
) -> dict:
    """Serialize one market's comparison result for the browser dialog.

    A form that opens a vendor is about 6 KB, so only the own market and the
    cheaper ones carry them.
    """
    clickable = vendor_forms and (
        section == "cheaper" or (section == "own" and result.ranked)
    )
    market_settings = replace(target.settings(settings), country=result.code)
    outbound = _leg_payload(
        result.outbound,
        result.confirmed_outbound,
        market_settings,
        target.outbound,
        clickable=clickable,
    )
    return_leg = None
    roundtrip = None
    if result.return_leg is not None and target.return_option is not None:
        return_leg = _leg_payload(
            result.return_leg,
            result.confirmed_return,
            market_settings,
            target.return_option,
            clickable=clickable,
        )
        roundtrip = {
            "booking_url": links.itinerary_url(
                result.outbound.option or target.outbound,
                result.return_leg.option or target.return_option,
                market_settings,
            ),
            "confirmed": _confirmed_payload(
                result.confirmed_roundtrip, clickable=clickable
            ),
        }

    error = result.outbound.error
    if error is None and result.return_leg is not None:
        error = result.return_leg.error
    return {
        "code": result.code,
        "name": result.name,
        "status": result.status,
        "section": section,
        "checked": result.checked,
        "outbound": outbound,
        "return": return_leg,
        "roundtrip": roundtrip,
        "best_total": _money(result.best_total),
        "one_ticket": result.one_ticket,
        "error": error,
    }


def comparison_payload(
    target: ComparisonTarget,
    results: Iterable[MarketResult],
    settings: SearchSettings,
    *,
    status: str,
    finished_at: datetime,
    passes: int,
    error: str | None = None,
    vendor_error: str | None = None,
    shopping_error: str | None = None,
    stopped: bool = False,
    vendor_forms: bool = True,
) -> dict:
    """The final comparison object, of a run or from the history: the
    markets in their order and sections."""
    settings = target.settings(settings)
    results = sorted(results, key=_market_order)
    sections = _sections(results, settings.country)
    markets = [
        market_payload(
            result, target, settings, sections[result.code], vendor_forms=vendor_forms
        )
        for result in results
    ]

    return {
        "target": target.summary(),
        # Every market is fetched and ranked in the display currency, while the
        # target's own total stays in the currency the original search returned.
        "currency": settings.currency,
        "phase": "done",
        "passes": passes,
        "status": status,
        "markets": markets,
        "winner": winner_code(results),
        "current": settings.country,
        "checked_at": finished_at.isoformat(),
        "error": error,
        "vendor_error": vendor_error,
        "shopping_error": shopping_error,
        # The own market does not list a flight, so no other market was asked.
        "stopped": stopped,
    }
