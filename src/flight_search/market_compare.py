"""Resolve a selected browser row to the exact itinerary to compare."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from functools import partial
from threading import Event, Lock
from typing import Any, cast
from uuid import UUID

from flight_search import fli_api, links
from flight_search.booking_browser import (
    BookingBrowser,
    BookingBrowserUnavailable,
    BookingItem,
    BookingPageObservation,
    PagesUnanswered,
    best_offers,
    vendor_label,
)
from flight_search.combine import LEG_ADAPTER, FlightOption
from flight_search.config import SearchSettings
from flight_search.leg_options import Direction
from flight_search.markets import Market, load_markets
from flight_search.oneway import OnewayResult
from flight_search.search import SearchResult
from flight_search.store import (
    ComparisonKind,
    ComparisonStatus,
    ConfirmationStatus,
    MarketComparisonRecord,
    MarketLegRecord,
    MarketResultRecord,
    MarketVendorOfferRecord,
    MarketVendorPageRecord,
    ShoppingStatus,
    VendorStatus,
)
from flight_search.web_results import (
    OutboundProjection,
    _content_id,
    _option_id,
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


@dataclass(frozen=True, slots=True)
class ConfirmedLeg:
    """The cheapest bookable fare found for one market leg.

    ``pages`` holds every load of the booking page, ``chosen`` the
    (page_no, position) of the offer behind the price, the first of ``offers``.
    """

    status: str
    price: float | None = None
    currency: str | None = None
    error: str | None = None
    pages: tuple[BookingPageObservation, ...] = ()
    chosen: tuple[int, int] | None = None

    @property
    def offers(self) -> list[fli_api.VendorOffer]:
        """Every vendor that sells for the price, in the order the user sees."""
        if self.status != "full":
            return []
        return [offer for _, offer in best_offers(self.pages, self.currency)]


def _confirmed_price(confirmed: ConfirmedLeg | None) -> float | None:
    """The usable vendor price, if this leg was confirmed in the reference currency."""
    if confirmed is None or confirmed.status != "full":
        return None
    return confirmed.price


@dataclass(frozen=True, slots=True)
class MarketResult:
    """One market's price for the target's required legs."""

    code: str
    name: str
    outbound: MarketLeg
    return_leg: MarketLeg | None
    confirmed_outbound: ConfirmedLeg | None = None
    confirmed_return: ConfirmedLeg | None = None

    @property
    def status(self) -> str:
        """The market status: priced only when every required leg is priced."""
        if self.outbound.status != "priced":
            return self.outbound.status
        if self.return_leg is not None:
            return self.return_leg.status
        return "priced"

    @property
    def vendor_eligible(self) -> bool:
        """Whether every required leg retained an option to book."""
        legs = [self.outbound]
        if self.return_leg is not None:
            legs.append(self.return_leg)
        return all(leg.option is not None for leg in legs)

    @property
    def total(self) -> float | None:
        """The summed leg prices, or None when the market is not fully priced."""
        if self.status != "priced":
            return None
        outbound = self.outbound.option
        if outbound is None:
            return None
        total = outbound.price
        return_leg = self.return_leg.option if self.return_leg is not None else None
        if self.return_leg is not None:
            if return_leg is None:
                return None
            total += return_leg.price
        return total

    @property
    def misses_flight(self) -> bool:
        """Whether the market answered without one of the flights."""
        legs = (self.outbound, self.return_leg)
        return any(leg is not None and leg.status == "not_seen" for leg in legs)

    @property
    def _confirmations(self) -> list[ConfirmedLeg | None]:
        confirmations = [self.confirmed_outbound]
        if self.return_leg is not None:
            confirmations.append(self.confirmed_return)
        return confirmations

    @property
    def confirmation_status(self) -> str:
        """Whether every required leg, some of them, or none were confirmed."""
        confirmations = self._confirmations
        confirmed = sum(
            1 for item in confirmations if _confirmed_price(item) is not None
        )
        if confirmed == 0:
            return "none"
        if confirmed == len(confirmations):
            return "full"
        return "partial"

    @property
    def confirmed_total(self) -> float | None:
        """Vendor prices where confirmed, shopping prices for the other legs."""
        if self.confirmation_status == "none":
            return None
        legs = [(self.outbound, self.confirmed_outbound)]
        if self.return_leg is not None:
            legs.append((self.return_leg, self.confirmed_return))
        total = 0.0
        for leg, confirmed in legs:
            price = _confirmed_price(confirmed)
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
        """The confirmed total when available, otherwise the shopping total."""
        if self.confirmation_status in ("full", "partial"):
            return self.confirmed_total
        return self.total

    @property
    def ranked(self) -> bool:
        """Whether this market has a total that can be ranked."""
        return self.ranking_total is not None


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
    search_adults: int = 1

    def summary(self) -> dict:
        """The target fields the browser dialog shows."""
        shopping_total = None
        if self.adults == self.search_adults:
            shopping_total = round(
                self.outbound.price
                + (self.return_option.price if self.return_option is not None else 0.0),
                2,
            )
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
            "shopping_total": shopping_total,
        }

    def settings(self, base: SearchSettings) -> SearchSettings:
        """The search settings this comparison uses for its market searches."""
        return replace(base, adults=self.adults)


def _leg_summary(option: FlightOption, day: date) -> dict:
    return {
        "route": f"{option.origin} → {option.destination}",
        "date": day.isoformat(),
        "flights": [LEG_ADAPTER.dump_python(leg, mode="json") for leg in option.legs],
        "departure": option.departure,
        "arrival": option.arrival,
        "duration": option.duration,
        "stops": option.stops,
        "price": round(option.price, 2),
        "currency": option.currency,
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
        search_adults=settings.adults,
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
            outbound_id=_option_id(itinerary.out, outbound=True),
            return_id=_option_id(itinerary.ret, outbound=False),
        )
    raise UnknownTarget(f"unknown pair row {row!r}.")


def _combination_target(
    outbound_id: str, return_id: str, projection: OutboundProjection
) -> ComparisonTarget:
    pair = projection.pair(outbound_id, return_id)
    if pair is None:
        raise UnknownTarget(f"unknown combination {outbound_id!r}/{return_id!r}.")
    outbound, inbound = pair
    if (
        _option_id(outbound, outbound=True) != outbound_id
        or _option_id(inbound, outbound=False) != return_id
    ):
        raise UnknownTarget(f"unknown combination {outbound_id!r}/{return_id!r}.")
    outbound_date = _departure_date(outbound)
    return_date = _departure_date(inbound)
    return ComparisonTarget(
        kind="combination",
        id=_content_id(outbound_id, return_id),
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
    for city in result.cities:
        for flight in city.flights:
            flight_id = _option_id(flight.option, outbound=True)
            if flight_id != row:
                continue
            return ComparisonTarget(
                kind="oneway",
                id=flight_id,
                label=_label(flight.option, flight.day),
                currency=flight.option.currency,
                outbound=flight.option,
                return_option=None,
                outbound_date=flight.day,
                return_date=None,
                outbound_id=flight_id,
                return_id=None,
            )
    raise UnknownTarget(f"unknown one-way row {row!r}.")


def _clean_code(value: Any) -> str:
    name = getattr(value, "name", value)
    return "" if name is None else str(name).removeprefix("_")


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
        selling=_clean_code(leg.airline),
        flight_number=str(leg.flight_number),
        operator=_clean_code(leg.operating_airline),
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
    """The markets one comparison will search and its request estimate."""

    target: ComparisonTarget
    markets: tuple[Market, ...]
    requests: int
    vendor_requests: int
    passes: int = 1

    @property
    def vendor_requests_max(self) -> int:
        """The most pages the vendor phase opens: every eligible leg twice."""
        return self.requests * 2


def plan_market_comparison(
    target: ComparisonTarget,
    markets: Iterable[Market] | None = None,
    *,
    thorough: bool = False,
) -> MarketComparisonPlan:
    """Plan one comparison across the full snapshot or a given market list."""
    snapshot = tuple(load_markets() if markets is None else markets)
    per_market = 1 if target.kind == "oneway" else 2
    requests = len(snapshot) * per_market
    passes = 2 if thorough else 1
    return MarketComparisonPlan(target, snapshot, requests, requests * passes, passes)


class _VendorCancel:
    """Stop the browser phase on either outer cancellation or a failure abort."""

    def __init__(self, outer: Event, stop: Event) -> None:
        self.outer = outer
        self.stop = stop

    def is_set(self) -> bool:
        return self.outer.is_set() or self.stop.is_set()


class _Observed(dict[int, MarketResult]):
    """The job's results by plan index, written by the job thread only.

    Every accepted answer and vendor confirmation lands here before the
    browser hears of it, so a snapshot taken after a cancel or an error holds
    all of them; workers still running after a cancel never write here.
    """

    def __init__(self) -> None:
        super().__init__()
        self._lock = Lock()

    def __setitem__(self, index: int, result: MarketResult) -> None:
        with self._lock:
            super().__setitem__(index, result)

    def snapshot(self) -> tuple[MarketResult, ...]:
        with self._lock:
            return tuple(self[index] for index in sorted(self))


class MarketComparisonJob:
    """Run one comparison plan, reporting each market as it completes."""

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
        self._results = _Observed()

    def run(
        self,
        *,
        cancel: Event,
        progress: Callable[[MarketResult], None],
        on_phase: Callable[[str, int, int], None] | None = None,
    ) -> list[MarketResult]:
        """Fetch every market, then price every eligible leg in one browser phase.

        The own market (``settings.country``) goes first and alone. When it
        does not list a flight, the run ends there with
        ``stopped_at_own_market``, unless ``all_markets`` asks for the rest.
        On cancellation, markets that already completed are returned in market
        order; queued fetches are dropped and running fetches are not awaited.
        A shopping abort drains the requests already in flight, keeps their
        rows, and skips the browser phase. The browser phase prices every
        required leg of every vendor-eligible market, reporting a market row
        again once all of its legs are done. A browser failure is recorded on
        ``vendor_error`` and never raised.
        """
        self.vendor_error = None
        self.shopping_error = None
        self.stopped_at_own_market = False
        results = self._results = _Observed()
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

        if on_phase is not None:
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
                    progress(result)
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
                if on_phase is not None:
                    on_phase("searching", len(results), total_markets)
                # After an abort, only drain the requests already in flight;
                # submit_next adds nothing while stop is set.
                while len(pending) < self.workers and submit_next():
                    pass
            if cancel.is_set() or stop.is_set():
                for future in pending:
                    future.cancel()
                self._collect(
                    [future for future in pending if future.done()],
                    owners,
                    results,
                    progress,
                )
            if stop.is_set() and not cancel.is_set() and not self.stopped_at_own_market:
                self.shopping_error = (
                    f"shopping phase aborted after {failed} of "
                    f"{done_count} markets failed"
                )
        finally:
            executor.shutdown(
                wait=False, cancel_futures=cancel.is_set() or stop.is_set()
            )
        if not cancel.is_set() and not stop.is_set():
            self._price_vendors(results, cancel, progress, on_phase)
        return list(results.snapshot())

    def observed_results(self) -> tuple[MarketResult, ...]:
        """An immutable snapshot of the finished markets in plan order."""
        return self._results.snapshot()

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

    @staticmethod
    def _collect(
        futures: Iterable[Future[MarketResult | None]],
        owners: dict[Future[MarketResult | None], int],
        results: dict[int, MarketResult],
        progress: Callable[[MarketResult], None],
    ) -> None:
        for future in futures:
            if future.cancelled() or not future.done():
                continue
            result = future.result()
            if result is None:
                continue
            results[owners[future]] = result
            progress(result)

    def _price_vendors(
        self,
        results: dict[int, MarketResult],
        cancel: Event,
        progress: Callable[[MarketResult], None],
        on_phase: Callable[[str, int, int], None] | None,
    ) -> None:
        """Price every required leg of every vendor-eligible market."""
        items: list[BookingItem] = []
        slots: dict[int, tuple[int, str]] = {}
        remaining: dict[int, int] = {}
        target = self.plan.target
        for index in sorted(results):
            result = results[index]
            if not result.vendor_eligible:
                continue
            market = Market(result.code, result.name)
            legs = [("out", target.outbound)]
            if result.return_leg is not None:
                if target.return_option is None:
                    continue
                legs.append(("ret", target.return_option))
            for direction, option in legs:
                item = BookingItem(market, option)
                items.append(item)
                slots[id(item)] = (index, direction)
                remaining[index] = remaining.get(index, 0) + 1
        if not items or cancel.is_set():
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
        total = len(items)
        emitted: set[int] = set()
        stop = Event()
        vendor_cancel = _VendorCancel(cancel, stop)
        failed = 0
        aborted = False

        def record(item: BookingItem, booking: Any) -> None:
            nonlocal done, failed, aborted
            index, direction = slots[id(item)]
            confirmed = ConfirmedLeg(
                booking.status,
                price=booking.price,
                currency=booking.currency,
                error=booking.error,
                pages=booking.pages,
                chosen=booking.chosen,
            )
            result = results[index]
            if direction == "out":
                result = replace(result, confirmed_outbound=confirmed)
            else:
                result = replace(result, confirmed_return=confirmed)
            results[index] = result
            done += 1
            if booking.status == "failed":
                failed += 1
            remaining[index] -= 1
            if not aborted and failed > total * VENDOR_FAILURE_RATIO:
                aborted = True
                stop.set()
                if not cancel.is_set() and self.vendor_error is None:
                    self.vendor_error = (
                        f"vendor phase aborted after {failed} of {done} pages failed"
                    )
            if on_phase is not None:
                on_phase("vendors", done, total)
            if remaining[index] == 0 and index not in emitted:
                emitted.add(index)
                progress(results[index])

        if on_phase is not None:
            on_phase("vendors", 0, total)
        try:
            provider.price_many(items, cancel=vendor_cancel, progress=record)
        except (BookingBrowserUnavailable, PagesUnanswered) as exc:
            if not cancel.is_set():
                self.vendor_error = str(exc) or type(exc).__name__
        except Exception as exc:  # noqa: BLE001 - vendor failure must not raise
            if not cancel.is_set():
                self.vendor_error = f"{type(exc).__name__}: {exc}"


# --- market history (ADR 0017) -------------------------------------------------


def _page_record(page: BookingPageObservation) -> MarketVendorPageRecord:
    return MarketVendorPageRecord(
        page_no=page.page_no,
        finished_at=page.finished_at,
        outcome=page.outcome,
        # The form of a vendor is not kept: it is large and soon of no use.
        offers=tuple(
            MarketVendorOfferRecord(
                vendor=offer.vendor,
                price=offer.price,
                currency=offer.currency,
                airline_direct=offer.airline_direct,
                fare_name=offer.fare_name,
                original_amount=offer.original.amount if offer.original else None,
                original_currency=offer.original.currency if offer.original else None,
            )
            for offer in page.offers
        ),
        error=page.error,
    )


def _leg_record(
    direction: Direction,
    target: FlightOption,
    leg: MarketLeg,
    confirmed: ConfirmedLeg | None,
) -> MarketLegRecord:
    if leg.raw_options is not None:
        fetch_state = "received"
    elif leg.shopping_finished_at is not None:
        fetch_state = "request_failed"
    else:
        fetch_state = "not_requested"
    bounds = departure_hour_restriction(target)
    return MarketLegRecord(
        direction=direction,
        departure_hour=bounds.earliest_departure if bounds is not None else None,
        shopping_fetch_state=fetch_state,
        shopping_finished_at=leg.shopping_finished_at,
        shopping_status=cast(ShoppingStatus, leg.status),
        shopping_error=leg.error,
        options=leg.raw_options or (),
        selected_position=leg.selected_position,
        vendor_status=(
            cast(VendorStatus, confirmed.status) if confirmed is not None else None
        ),
        vendor_error=confirmed.error if confirmed is not None else None,
        pages=(
            tuple(_page_record(page) for page in confirmed.pages)
            if confirmed is not None
            else ()
        ),
        chosen=confirmed.chosen if confirmed is not None else None,
    )


def history_record(
    target: ComparisonTarget,
    results: Iterable[MarketResult],
    settings: SearchSettings,
    *,
    attempt_id: UUID,
    status: str,
    thorough: bool,
    started_at: datetime,
    finished_at: datetime,
    planned_markets: int,
    errors: Mapping[str, str | None],
) -> MarketComparisonRecord:
    """Map a finished comparison to its history record; no I/O.

    ``errors`` holds ``error``, ``shopping_error`` and ``vendor_error``.
    """
    markets = []
    for result in results:
        legs = [
            _leg_record(
                "out", target.outbound, result.outbound, result.confirmed_outbound
            )
        ]
        if result.return_leg is not None and target.return_option is not None:
            legs.append(
                _leg_record(
                    "ret",
                    target.return_option,
                    result.return_leg,
                    result.confirmed_return,
                )
            )
        markets.append(
            MarketResultRecord(
                market=result.code,
                name=result.name,
                status=cast(ShoppingStatus, result.status),
                shopping_total=result.total,
                confirmed_total=result.confirmed_total,
                ranking_total=result.ranking_total,
                confirmation_status=cast(
                    ConfirmationStatus, result.confirmation_status
                ),
                vendor_eligible=result.vendor_eligible,
                legs=tuple(legs),
            )
        )
    return MarketComparisonRecord(
        attempt_id=attempt_id,
        kind=cast(ComparisonKind, target.kind),
        status=cast(ComparisonStatus, status),
        thorough=thorough,
        started_at=started_at,
        finished_at=finished_at,
        planned_markets=planned_markets,
        settings=settings,
        out_day=target.outbound_date,
        ret_day=target.return_date,
        target_out=target.outbound,
        target_ret=target.return_option,
        markets=tuple(markets),
        error=errors.get("error"),
        shopping_error=errors.get("shopping_error"),
        vendor_error=errors.get("vendor_error"),
    )


def winner_code(results: Iterable[MarketResult]) -> str | None:
    """The code of the cheapest market by ranking total, or None."""
    ranked = [result for result in results if result.ranking_total is not None]
    if not ranked:
        return None
    return min(ranked, key=lambda result: (result.ranking_total, result.code)).code


def _money(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


def _clickable_markets(results: Iterable[MarketResult], own: str | None) -> set[str]:
    """The markets whose vendors the finished result can open.

    The own market and those with a lower total; without an own price those with
    the lowest total. A form is about 6 KB per vendor, so the others only name
    their vendors.
    """
    totals = {
        result.code: round(result.ranking_total, 2)
        for result in results
        if result.ranking_total is not None
    }
    if own in totals:
        cheaper = {code for code, total in totals.items() if total < totals[own]}
        return cheaper | {own}
    lowest = min(totals.values(), default=None)
    return {code for code, total in totals.items() if total == lowest}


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


def _confirmed_payload(
    confirmed: ConfirmedLeg | None, *, clickable: bool
) -> dict | None:
    """The browser fields of one leg's vendor confirmation, if it was checked."""
    if confirmed is None:
        return None
    return {
        "status": confirmed.status,
        "price": _money(confirmed.price),
        "currency": confirmed.currency,
        "offers": [
            _offer_payload(offer, clickable=clickable) for offer in confirmed.offers
        ],
        "error": confirmed.error,
    }


def _leg_payload(
    leg: MarketLeg,
    confirmed: ConfirmedLeg | None,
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
    *,
    clickable: bool = False,
) -> dict:
    """Serialize one market's comparison result for the browser dialog.

    Only a ``clickable`` market carries the forms that open its vendors.
    """
    market_settings = replace(target.settings(settings), country=result.code)
    outbound = _leg_payload(
        result.outbound,
        result.confirmed_outbound,
        market_settings,
        target.outbound,
        clickable=clickable,
    )
    return_leg = None
    if result.return_leg is not None and target.return_option is not None:
        return_leg = _leg_payload(
            result.return_leg,
            result.confirmed_return,
            market_settings,
            target.return_option,
            clickable=clickable,
        )

    outbound_option = (
        result.outbound.option
        if result.outbound.option is not None
        else target.outbound
    )
    return_option = None
    if result.return_leg is not None:
        return_option = (
            result.return_leg.option
            if result.return_leg.option is not None
            else target.return_option
        )
    if return_option is not None:
        booking_url = links.itinerary_url(
            outbound_option, return_option, market_settings
        )
    else:
        booking_url = links.leg_url(outbound_option, market_settings)

    error = result.outbound.error
    if error is None and result.return_leg is not None:
        error = result.return_leg.error
    return {
        "code": result.code,
        "name": result.name,
        "status": result.status,
        "ranked": result.ranked,
        "outbound": outbound,
        "return": return_leg,
        "total": _money(result.total),
        "confirmed_total": _money(result.confirmed_total),
        "ranking_total": _money(result.ranking_total),
        "confirmation_status": result.confirmation_status,
        "delta_to_current": None,
        "booking_url": booking_url,
        "error": error,
    }


def _market_order(row: dict) -> tuple:
    """Ranked rows by ranking total, then shopping total; unranked rows last."""
    ranking = row["ranking_total"]
    total = row["total"]
    return (
        ranking is None,
        ranking if ranking is not None else float("inf"),
        total if total is not None else float("inf"),
        row["code"],
    )


def comparison_payload(
    target: ComparisonTarget,
    results: Iterable[MarketResult],
    settings: SearchSettings,
    *,
    status: str,
    winner: str | None,
    error: str | None = None,
    search: dict | None = None,
    vendors: dict | None = None,
    vendor_requests: int = 0,
    estimated_seconds: int = 0,
    passes: int = 1,
    vendor_error: str | None = None,
    shopping_error: str | None = None,
    stopped: bool = False,
) -> dict:
    """The final comparison object: sorted markets and savings vs. the current market."""
    settings = target.settings(settings)
    results = list(results)
    clickable = _clickable_markets(results, settings.country)
    markets = [
        market_payload(result, target, settings, clickable=result.code in clickable)
        for result in results
    ]
    markets.sort(key=_market_order)

    if search is None:
        search = {"done": len(results), "total": len(results)}
    if vendors is None:
        total = 0
        done = 0
        for result in results:
            if not result.vendor_eligible:
                continue
            slots = [result.confirmed_outbound]
            if result.return_leg is not None:
                slots.append(result.confirmed_return)
            total += len(slots)
            done += sum(1 for slot in slots if slot is not None)
        vendors = {"done": done, "total": total}

    current = settings.country
    current_row = next((row for row in markets if row["code"] == current), None)
    current_total = None
    if current_row is not None:
        current_total = current_row["ranking_total"]
        if current_total is None:
            current_total = current_row["total"]
    for row in markets:
        ranking = row["ranking_total"]
        row["delta_to_current"] = (
            _money(ranking - current_total)
            if ranking is not None and current_total is not None
            else None
        )

    return {
        "target": target.summary(),
        # Every market is fetched and ranked in the display currency, while the
        # target's own total stays in the currency the original search returned.
        "currency": settings.currency,
        "phase": "done",
        "search": search,
        "vendors": vendors,
        "vendor_requests": vendor_requests,
        "estimated_seconds": estimated_seconds,
        "passes": passes,
        "status": status,
        "markets": markets,
        "winner": winner,
        "current": current,
        "checked_at": datetime.now(UTC).isoformat(),
        "error": error,
        "vendor_error": vendor_error,
        "shopping_error": shopping_error,
        # The own market does not list a flight, so no other market was asked.
        "stopped": stopped,
    }
