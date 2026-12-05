"""Prepare and run a one-way search independently of its interface.

Broad destinations (regions and countries) are fetched in batches per day,
explicitly chosen airports alone per day. Every matching flight is kept and
grouped by destination city.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from fli.core import format_validation_error, parse_cabin_class, parse_max_stops
from fli.models import PassengerInfo
from pydantic import ValidationError

from flight_search.airports import (
    AirportInfo,
    CityGroup,
    build_city_groups,
    load_airports,
)
from flight_search.cache import Cache
from flight_search.combine import (
    FlightOption,
    filter_airlines,
    filter_departures,
    option_rank,
)
from flight_search.config import (
    DEFAULT_MAX_DISTANCE_KM,
    KARLSRUHE,
    WEEKDAY_NAMES,
    Coordinate,
    SearchSettings,
)
from flight_search.dates import parse_date, parse_weekdays
from flight_search.destinations import (
    BrowserDestinationChoice,
    DestinationChoice,
    explicit_codes,
    select_destinations,
)
from flight_search.discover import batch_key, plan_batches
from flight_search.fli_api import (
    BudgetExceeded,
    RequestBudget,
    destination_batch_size,
    resolve_airport,
)
from flight_search.leg_options import (
    LegTransport,
    OnewayCancelled,
    SearchCancelled,
    cached_leg_options,
    fetch_leg_options,
)
from flight_search.search import SearchProgress
from flight_search.search_setup import (
    AirportLoader,
    SearchInputError,
    checked,
    checked_clock,
    parse_airline_codes,
)
from flight_search.windows import DepartureWindow

# LOG-DECISION-99: up to 13 distinct origins share every request, so at least
# one destination fits beside them under the limit of 14 airports; origins are
# never split across requests.
MAX_ONEWAY_ORIGINS = 13


class OnewayError(ValueError):
    """Invalid one-way search parameters, with the warnings found so far.

    ``field`` names the query attribute the error concerns; ``None`` means it
    concerns several fields or none the form shows.
    """

    def __init__(
        self,
        message: str,
        warnings: tuple[str, ...] = (),
        *,
        field: str | None = None,
    ) -> None:
        super().__init__(message)
        self.warnings = tuple(warnings)
        self.field = field


class OnewayAborted(RuntimeError):
    """Too many fetches failed to continue usefully; no result is published."""


@dataclass(frozen=True, slots=True)
class OnewayQuery:
    origins: tuple[str, ...]
    start: str
    end: str
    depart_days: tuple[str, ...] = ()
    """Empty means every weekday."""
    regions: tuple[str, ...] = ()
    """Chosen regions, united with ``countries`` (LOG-DECISION-99)."""
    countries: frozenset[str] = frozenset()
    configured_regions: Mapping[str, frozenset[str]] = field(default_factory=dict)
    center: Coordinate = KARLSRUHE
    max_distance_km: float | None = DEFAULT_MAX_DISTANCE_KM
    """The radius of the region ``weekend`` around ``center``, as in roundtrip."""
    airports: tuple[str, ...] = ()
    """Explicitly chosen destination airports, each fetched alone."""
    configured_destination: DestinationChoice | None = None
    """The browser's configured destination preset, if one was selected."""
    exclude_countries: frozenset[str] = frozenset()
    exclude_codes: frozenset[str] = frozenset()
    """Airports left out of the broad and the explicit destinations."""
    include_small: bool = False
    """Let small airports join the broad destinations; named ones always count."""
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
    """Every matching flight in core rank order."""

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


def _origins(values: tuple[str, ...]) -> tuple[str, ...]:
    origins = tuple(dict.fromkeys(values))
    if not origins:
        raise OnewayError("At least one home airport is required.", field="origins")
    if len(origins) > MAX_ONEWAY_ORIGINS:
        raise OnewayError(
            f"At most {MAX_ONEWAY_ORIGINS} home airports can be searched at once.",
            field="origins",
        )
    for code in origins:
        try:
            resolve_airport(code)
        except ValueError as exc:
            raise OnewayError(
                f"Unknown home airport code {code}.", field="origins"
            ) from exc
    return origins


def _settings(settings: SearchSettings) -> SearchSettings:
    """The request settings, checked as the transport will check them.

    ``max_stops`` ``2+`` means at most two stops, which Google calls ``2``.
    """
    if settings.max_stops == "2+":
        settings = replace(settings, max_stops="2")
    for name, validator, value in (
        ("max_stops", parse_max_stops, settings.max_stops),
        ("cabin", parse_cabin_class, settings.cabin),
    ):
        try:
            validator(value)
        except ValueError as exc:
            raise OnewayError(f"{name}: {exc}") from exc
    try:
        PassengerInfo(adults=settings.adults)
    except ValidationError as exc:
        raise OnewayError(f"adults: {format_validation_error(exc)}") from exc
    return settings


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
) -> tuple[tuple[AirportInfo, ...], tuple[AirportInfo, ...], list[str]]:
    """All destinations, the explicit ones among them, and the warnings.

    The codes named one by one, chosen or from the configured preset, are
    explicit as in roundtrip (``explicit_codes``).
    """
    choice = BrowserDestinationChoice(
        regions=query.regions,
        countries=query.countries,
        codes=query.airports,
        configured_regions=query.configured_regions,
        configured_default=query.configured_destination,
        max_distance_km=query.max_distance_km,
        exclude_codes=frozenset(origins) | query.exclude_codes,
        include_small=query.include_small,
        exclude_countries=query.exclude_countries,
    )
    try:
        selected, warnings = select_destinations(
            choice, airports=catalogue, center=query.center
        )
    except ValueError as exc:
        raise OnewayError(str(exc), field="regions") from exc
    named = explicit_codes(choice)
    return selected, tuple(a for a in selected if a.iata in named), warnings


def prepare_oneway(
    query: OnewayQuery,
    *,
    today: date,
    airport_loader: AirportLoader = load_airports,
    airline_source: str = "airline_codes",
) -> OnewayPlan:
    """Validate the query and plan its fetches without sending a request."""
    settings = _settings(query.settings)
    start, end, depart_days, days = _dates(query, today)
    window = checked(
        OnewayError,
        None,
        DepartureWindow,
        after=checked_clock(OnewayError, "depart_after", query.depart_after),
        before=checked_clock(OnewayError, "depart_before", query.depart_before),
    )
    try:
        airlines = parse_airline_codes(query.airline_codes, source=airline_source)
    except SearchInputError as exc:
        raise OnewayError(str(exc), field=exc.field) from exc
    origins = _origins(query.origins)

    catalogue = airport_loader(include_small=True)
    selected, explicit, warnings = _destinations(query, origins, catalogue)
    if not selected:
        raise OnewayError(
            "No destination airports selected.", tuple(warnings), field="regions"
        )

    size = destination_batch_size(len(origins), query.batch_size)
    batches, _ = plan_batches(
        (a.iata for a in selected), {a.iata for a in explicit}, size
    )
    return OnewayPlan(
        start=start,
        end=end,
        depart_days=depart_days,
        origins=origins,
        days=days,
        destinations=tuple(sorted(selected, key=lambda a: a.iata)),
        explicit=explicit,
        batches=tuple(batches),
        estimated_requests=len(days) * (len(batches) + len(explicit)),
        warnings=tuple(warnings),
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
    codes: tuple[str, ...],
    *,
    cache: Cache,
    budget: RequestBudget,
    transport: LegTransport | None = None,
    cancel: threading.Event | None = None,
) -> OnewayOutcome:
    """Fetch one day and destination set; a failure is recorded, not raised."""
    restrictions = plan.window.restrictions()
    outcome = OnewayOutcome()
    if cancel is not None and cancel.is_set():
        outcome.skipped = True
        return outcome

    def sent() -> None:
        outcome.requested = True

    try:
        options = fetch_leg_options(
            _key(plan, day, codes),
            home=plan.origins,
            codes=codes,
            day=day,
            direction="out",
            restrictions=restrictions,
            settings=plan.settings,
            cache=cache,
            budget=budget,
            transport=transport,
            cancel=cancel,
            before_request=sent,
        )
    except SearchCancelled:
        outcome.skipped = True
        return outcome
    except Exception as exc:  # noqa: BLE001 - one bad fetch must not kill the run
        message = (
            str(exc)
            if isinstance(exc, BudgetExceeded)
            else f"{type(exc).__name__}: {exc}"
        )
        outcome.failure = OnewayFailure(day, codes, message)
        return outcome
    outcome.flights = _flights(plan, day, codes, options)
    return outcome


def _key(plan: OnewayPlan, day: date, codes: tuple[str, ...]) -> dict:
    # The cache key ignores the order in which the origins were given.
    return batch_key(
        tuple(sorted(plan.origins)),
        codes,
        day,
        "out",
        plan.settings,
        plan.window.restrictions(),
    )


def _flights(
    plan: OnewayPlan,
    day: date,
    codes: tuple[str, ...],
    options: list[FlightOption],
) -> list[OnewayFlight]:
    """The fetched options of a day and destination set that match the plan."""
    options = filter_departures(options, plan.window)
    options = filter_airlines(options, plan.airlines, plan.allow_codeshare)
    return [
        OnewayFlight(day, option) for option in options if option.destination in codes
    ]


def cached_oneway(
    plan: OnewayPlan, day: date, codes: tuple[str, ...], cache: Cache
) -> OnewayOutcome | None:
    """What ``fetch_oneway`` would bring from the cache, or None; sends no request.

    A missing entry is not counted as a cache miss, as nothing was fetched.
    """
    key = _key(plan, day, codes)
    options = cached_leg_options(key, cache) if cache.fresh(key) else None
    if options is None:
        return None
    return OnewayOutcome(flights=_flights(plan, day, codes, options))


def run_oneway(
    plan: OnewayPlan,
    *,
    cache: Cache,
    budget: RequestBudget,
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
    OnewayAborted is raised. Once ``cancel`` is set,
    no further fetch starts; running ones finish, then OnewayCancelled is raised.
    A cancel set only after every fetch has started does not discard the result;
    the caller (the web server) checks the event itself before publishing.
    Unless the search was cancelled, the cached single fetches of the cities
    found are added (``load_cached``).
    """
    tally = _Tally(failure_ratio, min_consecutive_failures)

    def fetch(day: date, codes: tuple[str, ...]) -> OnewayOutcome:
        if tally.aborted.is_set():
            return OnewayOutcome()
        outcome = fetch_oneway(
            plan,
            day,
            codes,
            cache=cache,
            budget=budget,
            transport=transport,
            cancel=cancel,
        )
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
                for done, _ in enumerate(as_completed(futures), start=1):
                    if update:
                        update(done)
            except BaseException:
                # Ctrl-C, also while submitting: drop the queued fetches;
                # running ones end on their own.
                pool.shutdown(cancel_futures=True)
                raise
        outcomes = [future.result() for future in futures]
    finally:
        if progress:
            progress.stop()
    if tally.aborted.is_set():
        first = tally.first_failure
        raise OnewayAborted(
            f"{tally.failed} of {tally.done} processed one-way requests failed; "
            f"first: {first.day.isoformat()} {','.join(first.codes)}: {first.message}"
        )
    if any(outcome.skipped for outcome in outcomes):
        raise OnewayCancelled("the one-way search was cancelled.")

    flights = [flight for outcome in outcomes for flight in outcome.flights]
    cities = []
    for group in build_city_groups(plan.destinations):
        codes = set(group.codes)
        matching = sorted(
            (f for f in flights if f.option.destination in codes), key=_flight_rank
        )
        if matching:
            cities.append(OnewayCity(group, tuple(matching)))
    cities.sort(key=lambda city: _flight_rank(city.best))
    result = OnewayResult(
        cities=tuple(cities),
        failures=tuple(o.failure for o in outcomes if o.failure is not None),
        requests=sum(o.requested for o in outcomes),
        alone=frozenset(
            (day, codes[0])
            for (day, codes), outcome in zip(fetches, outcomes, strict=True)
            if len(codes) == 1 and outcome.failure is None
        ),
    )
    if cancel is not None and cancel.is_set():
        return result
    return load_cached(plan, result, cache)


def load_cached(plan: OnewayPlan, result: OnewayResult, cache: Cache) -> OnewayResult:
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
            and (outcome := cached_oneway(plan, day, (code,), cache)) is not None
        ]
        if outcomes:
            result = add_city_flights(result, entry.city, outcomes)
    return result


def uncached_requests(plan: OnewayPlan, cache: Cache) -> int:
    """The planned fetches whose answer is not fresh in the cache."""
    return sum(not cache.fresh(_key(plan, day, codes)) for day, codes in plan.fetches)


def add_city_flights(
    result: OnewayResult,
    city: CityGroup,
    outcomes: list[tuple[date, str, OnewayOutcome]],
) -> OnewayResult:
    """Merge single-airport fetches of one city into the result.

    Equal flights are kept once. A failure of an earlier fetch no longer
    counts for an airport and day fetched alone successfully now.
    """
    alone = frozenset(
        (day, code)
        for day, code, outcome in outcomes
        if outcome.failure is None and not outcome.skipped
    )
    previous = next((c for c in result.cities if c.city.key == city.key), None)
    flights = {
        (flight.day, flight.option): flight
        for flight in (
            *(previous.flights if previous else ()),
            *(f for _, _, outcome in outcomes for f in outcome.flights),
        )
    }
    cities = [c for c in result.cities if c.city.key != city.key]
    if flights:
        cities.append(
            OnewayCity(city, tuple(sorted(flights.values(), key=_flight_rank)))
        )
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
