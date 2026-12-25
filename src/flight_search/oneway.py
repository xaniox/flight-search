"""Prepare and run a one-way search independently of its interface.

Broad destinations (regions and countries) are fetched in batches per day,
explicitly chosen airports alone per day. Every matching flight is kept and
grouped by destination city.
"""

from __future__ import annotations

import threading
from collections.abc import Collection, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from flight_search.airports import (
    AirportInfo,
    CityGroup,
    build_city_groups,
    load_airports,
)
from flight_search.combine import (
    FlightOption,
    filter_airlines,
    filter_departures,
    one_offer_per_flight,
    option_rank,
)
from flight_search.config import (
    WEEKDAY_NAMES,
    Coordinate,
    SearchSettings,
)
from flight_search.dates import parse_date, parse_weekdays
from flight_search.destinations import (
    DestinationChoice,
    Selection,
    select_destinations,
)
from flight_search.discover import plan_batches
from flight_search.fallbacks import Fallbacks, read_only
from flight_search.fli_api import (
    BudgetExceeded,
    RequestBudget,
    destination_batch_size,
    known_airlines,
    resolve_airport,
)
from flight_search.leg_options import (
    OnewayCancelled,
    SearchCancelled,
    cached_leg_options,
    fetch_leg_options,
    plan_leg,
)
from flight_search.search import SearchProgress
from flight_search.search_setup import (
    AirportLoader,
    SearchInputError,
    check_known_airline,
    checked,
    checked_clock,
    checked_settings,
    parse_airline_codes,
)
from flight_search.store import FlightStore, LegQuery, StoreError
from flight_search.transport import LegTransport
from flight_search.windows import DepartureWindow

# Origins are never split across requests; the cap and its live check: ADR 0018.
MAX_ONEWAY_ORIGINS = 10


class OnewayError(SearchInputError):
    """Invalid one-way search parameters, with the warnings found so far."""


class OnewayAborted(RuntimeError):
    """Too many fetches failed to continue usefully; no result is published."""


@dataclass(frozen=True, slots=True)
class OnewayQuery:
    origins: tuple[str, ...]
    start: str
    end: str
    depart_days: tuple[str, ...] = ()
    """Empty means every weekday."""
    destination: DestinationChoice = field(default_factory=DestinationChoice)
    center: Coordinate | None = None
    """Where ``within_km`` counts from: the file's ``home``, if any."""
    depart_after: str | None = None
    depart_before: str | None = None
    airline_codes: tuple[str, ...] = ()
    allow_codeshare: bool = False
    settings: SearchSettings = field(default_factory=SearchSettings)
    batch_size: int | None = None
    concurrency: int = 6


@dataclass(frozen=True, slots=True)
class OnewayPlan:
    start: date
    end: date
    depart_days: frozenset[int]
    origins: tuple[str, ...]
    days: tuple[date, ...]
    destinations: tuple[AirportInfo, ...]
    explicit: tuple[AirportInfo, ...]
    batches: tuple[tuple[str, ...], ...]
    estimated_requests: int
    warnings: tuple[str, ...]
    window: DepartureWindow
    airlines: frozenset[str]
    allow_codeshare: bool
    settings: SearchSettings
    concurrency: int

    @property
    def fetches(self) -> list[tuple[date, tuple[str, ...]]]:
        """Every planned (day, destination codes) fetch."""
        groups = [*self.batches, *((a.iata,) for a in self.explicit)]
        return [(day, codes) for day in self.days for codes in groups]


@dataclass(frozen=True, slots=True)
class OnewayFlight:
    day: date
    option: FlightOption


@dataclass(frozen=True, slots=True)
class OnewayFailure:
    day: date
    codes: tuple[str, ...]
    message: str


@dataclass(frozen=True, slots=True)
class OnewayCity:
    city: CityGroup
    flights: tuple[OnewayFlight, ...]
    """Every matching flight of a day once, in core rank order."""

    @property
    def best(self) -> OnewayFlight:
        return self.flights[0]


@dataclass(frozen=True, slots=True)
class OnewayResult:
    cities: tuple[OnewayCity, ...]
    failures: tuple[OnewayFailure, ...]
    requests: int
    """Transport calls actually made."""
    alone: frozenset[tuple[date, str]] = frozenset()
    """(day, airport) fetched alone and successfully, reusable by a deep search."""


def _flight_rank(flight: OnewayFlight) -> tuple:
    return option_rank(flight.option)


def _city_flights(flights: Iterable[OnewayFlight]) -> tuple[OnewayFlight, ...]:
    """One offer per day and flight, in core rank order."""
    by_day: dict[date, list[FlightOption]] = {}
    for flight in flights:
        by_day.setdefault(flight.day, []).append(flight.option)
    return tuple(
        sorted(
            (
                OnewayFlight(day, option)
                for day, options in by_day.items()
                for option in one_offer_per_flight(options)
            ),
            key=_flight_rank,
        )
    )


def _origins(values: tuple[str, ...]) -> tuple[str, ...]:
    origins = tuple(dict.fromkeys(values))
    if not origins:
        raise OnewayError("At least one origin airport is required.", field="origins")
    if len(origins) > MAX_ONEWAY_ORIGINS:
        raise OnewayError(
            f"At most {MAX_ONEWAY_ORIGINS} origin airports can be searched at once.",
            field="origins",
        )
    for code in origins:
        try:
            resolve_airport(code)
        except ValueError as exc:
            raise OnewayError(
                f"Unknown origin airport code {code}.", field="origins"
            ) from exc
    return origins


def _dates(
    query: OnewayQuery, today: date
) -> tuple[date, date, frozenset[int], tuple[date, ...]]:
    start = checked(OnewayError, "start", parse_date, query.start)
    end = checked(OnewayError, "end", parse_date, query.end)
    if start < today:
        raise OnewayError("Start date is in the past.", field="start")
    if start > end:
        raise OnewayError("End date is before the start date.", field="end")
    weekdays = checked(
        OnewayError, "depart_days", parse_weekdays, query.depart_days or WEEKDAY_NAMES
    )
    days = tuple(
        start + timedelta(days=offset)
        for offset in range((end - start).days + 1)
        if (start + timedelta(days=offset)).weekday() in weekdays
    )
    if not days:
        raise OnewayError("No departure day in the range matches the weekdays.")
    return start, end, weekdays, days


def _destinations(
    query: OnewayQuery, origins: tuple[str, ...], catalogue: tuple[AirportInfo, ...]
) -> Selection:
    """The query's destinations without its origins.

    The codes named one by one are explicit as in roundtrip
    (``Selection.explicit``).
    """
    return select_destinations(
        query.destination, airports=catalogue, center=query.center, origins=origins
    )


def prepare_oneway(
    query: OnewayQuery,
    *,
    today: date,
    airport_loader: AirportLoader = load_airports,
    airline_source: str = "airline_codes",
) -> OnewayPlan:
    """Validate the query and plan its fetches without sending a request."""
    settings = checked_settings(OnewayError, query.settings)
    start, end, depart_days, days = _dates(query, today)
    window = checked(
        OnewayError,
        None,
        DepartureWindow,
        after=checked_clock(OnewayError, "depart_after", query.depart_after),
        before=checked_clock(OnewayError, "depart_before", query.depart_before),
    )
    try:
        airlines, airline_warnings = parse_airline_codes(
            query.airline_codes, source=airline_source, known=known_airlines()
        )
    except SearchInputError as exc:
        raise OnewayError(str(exc), field=exc.field) from exc
    origins = _origins(query.origins)

    catalogue = airport_loader()
    selection = _destinations(query, origins, catalogue)
    warnings = (*airline_warnings, *selection.warnings)
    if not selection.destinations:
        raise OnewayError(
            "No destination airports selected.",
            warnings=warnings,
            field="destination",
        )
    check_known_airline(OnewayError, airlines, airline_warnings, warnings)

    size = destination_batch_size(len(origins), query.batch_size)
    batches, _ = plan_batches(
        (a.iata for a in selection.destinations), selection.explicit, size
    )
    explicit = tuple(a for a in selection.destinations if a.iata in selection.explicit)
    return OnewayPlan(
        start=start,
        end=end,
        depart_days=depart_days,
        origins=origins,
        days=days,
        destinations=selection.destinations,
        explicit=explicit,
        batches=tuple(batches),
        estimated_requests=len(days) * (len(batches) + len(explicit)),
        warnings=warnings,
        window=window,
        airlines=airlines,
        allow_codeshare=query.allow_codeshare,
        settings=settings,
        concurrency=max(1, query.concurrency),
    )


@dataclass(slots=True)
class OnewayOutcome:
    """What one fetch of a day and destination set brought."""

    flights: list[OnewayFlight] = field(default_factory=list)
    failure: OnewayFailure | None = None
    requested: bool = False
    skipped: bool = False
    # An active paid provider was not asked yet for the one airport (ADR 0018).
    fallback_pending: bool = False

    @property
    def done_alone(self) -> bool:
        """Whether this fetch of one airport left nothing to fetch for it."""
        return self.failure is None and not self.skipped and not self.fallback_pending


@dataclass(slots=True)
class _Tally:
    """Counts finished fetches and decides when the run is aborted.

    The thresholds are those of discovery: a series of failures, or after 20
    fetches a share of failures above ``failure_ratio``. Fetches report here
    from their worker threads, so no further fetch starts once it is set.
    """

    failure_ratio: float
    min_consecutive_failures: int
    done: int = 0
    failed: int = 0
    consecutive: int = 0
    first_failure: OnewayFailure | None = None
    aborted: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, outcome: OnewayOutcome) -> None:
        if outcome.skipped:
            return
        with self.lock:
            self.done += 1
            if outcome.failure is None:
                self.consecutive = 0
                return
            self.failed += 1
            self.consecutive += 1
            self.first_failure = self.first_failure or outcome.failure
            if self.consecutive >= self.min_consecutive_failures or (
                self.done >= 20 and self.failed / self.done > self.failure_ratio
            ):
                self.aborted.set()


def fetch_oneway(
    plan: OnewayPlan,
    day: date,
    destinations: tuple[str, ...],
    *,
    cache: FlightStore,
    budget: RequestBudget,
    fallbacks: Fallbacks | None = None,
    transport: LegTransport | None = None,
    cancel: threading.Event | None = None,
) -> OnewayOutcome:
    """Fetch one day and destination set; a failure is recorded, not raised.

    A fetch of one airport buys from ``fallbacks`` when they may buy
    (ADR 0018).
    """
    outcome = OnewayOutcome()
    if cancel is not None and cancel.is_set():
        outcome.skipped = True
        return outcome

    def sent() -> None:
        outcome.requested = True

    try:
        resolution = fetch_leg_options(
            _query(plan, day, destinations),
            store=cache,
            budget=budget,
            fallbacks=fallbacks,
            transport=transport,
            cancel=cancel,
            before_request=sent,
        )
    except SearchCancelled:
        outcome.skipped = True
        return outcome
    except StoreError:
        # A failing cache ends the run with its cause (ADR 0017).
        raise
    except Exception as exc:  # noqa: BLE001 - one bad fetch must not kill the run
        message = (
            str(exc)
            if isinstance(exc, BudgetExceeded)
            else f"{type(exc).__name__}: {exc}"
        )
        outcome.failure = OnewayFailure(day, destinations, message)
        return outcome
    outcome.flights = _flights(plan, day, destinations, resolution.options)
    outcome.fallback_pending = resolution.fallback_pending
    return outcome


def _query(plan: OnewayPlan, day: date, destinations: tuple[str, ...]) -> LegQuery:
    return LegQuery(
        plan.origins,
        destinations,
        day,
        "out",
        plan.window.restrictions(),
        plan.settings,
    )


def _flights(
    plan: OnewayPlan,
    day: date,
    codes: tuple[str, ...],
    options: Sequence[FlightOption],
) -> list[OnewayFlight]:
    """The fetched options of a day and destination set that match the plan."""
    options = filter_departures(options, plan.window)
    options = filter_airlines(options, plan.airlines, plan.allow_codeshare)
    return [
        OnewayFlight(day, option) for option in options if option.destination in codes
    ]


def cached_oneway(
    plan: OnewayPlan,
    day: date,
    destinations: tuple[str, ...],
    cache: FlightStore,
    fallbacks: Fallbacks | None = None,
) -> OnewayOutcome | None:
    """What ``fetch_oneway`` would bring from the cache, or None; sends no request.

    None also while a fallback is open. A missing entry is not counted as a
    cache miss, as nothing was fetched.
    """
    options = cached_leg_options(_query(plan, day, destinations), cache, fallbacks)
    if options is None:
        return None
    return OnewayOutcome(flights=_flights(plan, day, destinations, options))


def run_oneway(
    plan: OnewayPlan,
    *,
    cache: FlightStore,
    budget: RequestBudget,
    fallbacks: Fallbacks | None = None,
    progress: SearchProgress | None = None,
    cancel: threading.Event | None = None,
    transport: LegTransport | None = None,
    failure_ratio: float = 0.1,
    min_consecutive_failures: int = 8,
) -> OnewayResult:
    """Fetch every planned day and destination set and group the flights by city.

    A failed fetch is recorded and the run continues, as in discovery, until
    ``min_consecutive_failures`` fail in a row or, after 20 fetches, more than
    ``failure_ratio`` of them failed: then no further fetch starts and
    OnewayAborted is raised, as it is when every fetch failed. Once ``cancel`` is set,
    no further fetch starts; running ones finish, then OnewayCancelled is raised.
    A cancel set only after every fetch has started does not discard the result;
    the caller (the web server) checks the event itself before publishing.
    Unless the search was cancelled, the cached single fetches of the cities
    found are added (``load_cached``).

    Only the fetch of an explicit airport may buy from ``fallbacks``, not a
    batch that holds one airport (ADR 0018); ``fetches`` does not tell them
    apart, so the plan's explicit airports do.
    """
    tally = _Tally(failure_ratio, min_consecutive_failures)
    explicit = {airport.iata for airport in plan.explicit}

    def fetch(day: date, codes: tuple[str, ...]) -> OnewayOutcome:
        if tally.aborted.is_set():
            return OnewayOutcome()
        try:
            outcome = fetch_oneway(
                plan,
                day,
                codes,
                cache=cache,
                budget=budget,
                fallbacks=(
                    fallbacks
                    if len(codes) == 1 and codes[0] in explicit
                    else read_only(fallbacks)
                ),
                transport=transport,
                cancel=cancel,
            )
        except StoreError:
            # A failing cache ends the run: no further fetch starts (ADR 0017).
            tally.aborted.set()
            raise
        tally.add(outcome)
        return outcome

    fetches = plan.fetches
    update = progress.start("One-way search", len(fetches)) if progress else None
    try:
        with ThreadPoolExecutor(
            max_workers=plan.concurrency, thread_name_prefix="oneway"
        ) as pool:
            try:
                futures = [pool.submit(fetch, day, codes) for day, codes in fetches]
                for done, future in enumerate(as_completed(futures), start=1):
                    # Raises a StoreError at once, so the queued fetches drop.
                    future.result()
                    if update:
                        update(done)
            except BaseException:
                # Ctrl-C, also while submitting, or a failing cache: drop the
                # queued fetches; running ones end on their own.
                pool.shutdown(cancel_futures=True)
                raise
        outcomes = [future.result() for future in futures]
    finally:
        if progress:
            progress.stop()
    # A small search may end before eight failures in a row.
    if tally.aborted.is_set() or 0 < tally.failed == len(fetches):
        first = tally.first_failure
        assert first is not None  # the tally aborts only after a failure
        raise OnewayAborted(
            f"{tally.failed} of {tally.done} processed one-way requests failed; "
            f"first: {first.day.isoformat()} {','.join(first.codes)}: {first.message}"
        )
    if any(outcome.skipped for outcome in outcomes):
        raise OnewayCancelled("the one-way search was cancelled.")

    result = OnewayResult(
        cities=_assemble_cities(
            build_city_groups(plan.destinations),
            [flight for outcome in outcomes for flight in outcome.flights],
        ),
        failures=tuple(o.failure for o in outcomes if o.failure is not None),
        requests=sum(o.requested for o in outcomes),
        alone=frozenset(
            (day, codes[0])
            for (day, codes), outcome in zip(fetches, outcomes, strict=True)
            if len(codes) == 1 and outcome.done_alone
        ),
    )
    if cancel is not None and cancel.is_set():
        return result
    return load_cached(plan, result, cache, fallbacks)


def _assemble_cities(
    groups: Iterable[CityGroup], flights: Collection[OnewayFlight]
) -> tuple[OnewayCity, ...]:
    """The cities of ``groups`` that have a flight, with their flights, in the
    core rank order of their best flight."""
    cities = []
    for group in groups:
        codes = set(group.codes)
        matching = _city_flights(f for f in flights if f.option.destination in codes)
        if matching:
            cities.append(OnewayCity(group, matching))
    return tuple(sorted(cities, key=lambda city: _flight_rank(city.best)))


def load_cached(
    plan: OnewayPlan,
    result: OnewayResult,
    cache: FlightStore,
    fallbacks: Fallbacks | None = None,
) -> OnewayResult:
    """Add each single fetch of a city in the result that is fresh in the cache.

    A deep search fetches every airport of a city alone; a new search with the
    same plan loads those fetches, so the city keeps its flights and has
    nothing left to fetch. Sends no request; cities not in the result stay out.
    """
    if not cache.active:
        return result
    for entry in result.cities:
        outcomes = [
            (day, code, outcome)
            for day in plan.days
            for code in entry.city.codes
            if (day, code) not in result.alone
            and (outcome := cached_oneway(plan, day, (code,), cache, fallbacks))
            is not None
        ]
        if outcomes:
            result = add_city_flights(result, entry.city, outcomes)
    return result


def uncached_requests(plan: OnewayPlan, cache: FlightStore) -> int:
    """The planned fetches for which the cache leaves a destination open.

    The same rule as the run, so estimate and run agree (ADR 0005); it counts
    Google requests only, so it needs no fallbacks: a stored paid answer
    counts whichever provider is active (ADR 0018).
    """
    return sum(
        bool(plan_leg(_query(plan, day, destinations), cache).rest)
        for day, destinations in plan.fetches
    )


def add_city_flights(
    result: OnewayResult,
    city: CityGroup,
    outcomes: list[tuple[date, str, OnewayOutcome]],
) -> OnewayResult:
    """Merge single-airport fetches of one city into the result.

    Each flight of a day is kept once (``one_offer_per_flight``). A failure of
    an earlier fetch no longer counts for an airport and day fetched alone
    successfully now.
    """
    alone = frozenset(
        (day, code) for day, code, outcome in outcomes if outcome.done_alone
    )
    previous = next((c for c in result.cities if c.city.key == city.key), None)
    flights = _city_flights(
        (
            *(previous.flights if previous else ()),
            *(f for _, _, outcome in outcomes for f in outcome.flights),
        )
    )
    cities = [c for c in result.cities if c.city.key != city.key]
    if flights:
        cities.append(OnewayCity(city, flights))
    cities.sort(key=lambda entry: _flight_rank(entry.best))
    failures = []
    for failure in result.failures:
        codes = tuple(c for c in failure.codes if (failure.day, c) not in alone)
        if codes:
            failures.append(replace(failure, codes=codes))
    failures += [o.failure for _, _, o in outcomes if o.failure is not None]
    return OnewayResult(
        cities=tuple(cities),
        failures=tuple(failures),
        requests=result.requests + sum(o.requested for _, _, o in outcomes),
        alone=result.alone | alone,
    )
