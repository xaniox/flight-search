"""Prepare a round-trip search independently of its interface."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

from flight_search.airports import load_airports
from flight_search.candidates import request_estimate
from flight_search.config import Coordinate, SearchSettings
from flight_search.dates import (
    count_date_pairs,
    count_feasible_dates,
    expand_date_pairs,
    parse_date,
    parse_weekdays,
    unique_dates,
)
from flight_search.destinations import (
    DestinationChoice,
    Selection,
    select_destinations,
)
from flight_search.discover import discovery_jobs, plan_batches
from flight_search.fli_api import (
    destination_batch_size,
    known_airlines,
    resolve_airport,
)
from flight_search.leg_options import plan_leg
from flight_search.search import SearchRequest
from flight_search.search_setup import (
    AirportLoader,
    SearchInputError,
    check_known_airline,
    checked,
    checked_clock,
    checked_settings,
    parse_airline_codes,
)
from flight_search.store import FlightStore
from flight_search.windows import DepartureWindow, ReturnWindow


class RoundtripError(SearchInputError):
    """Invalid round-trip search parameters."""


# Counted before the pairs are built: a wide range with many nights would
# otherwise allocate millions of pairs before any check.
MAX_DATE_PAIRS = 100_000
# Origins are never split and Google takes 14 airports per request; with 8
# origins a batch still holds 6 destinations, more would multiply the
# requests (ADR 0018).
MAX_ROUNDTRIP_ORIGINS = 8


class RoundtripDatePairError(RoundtripError):
    """The date range and nights allow more date pairs than one search builds."""

    def __init__(self, date_pairs: int, max_date_pairs: int) -> None:
        super().__init__(
            f"Date pairs ({date_pairs}) exceed the limit ({max_date_pairs}). "
            "Narrow the date range or the nights."
        )
        self.date_pairs = date_pairs
        self.max_date_pairs = max_date_pairs


@dataclass(frozen=True, slots=True)
class RoundtripQuery:
    start: str
    end: str
    depart_days: tuple[str, ...]
    return_days: tuple[str, ...]
    min_nights: int
    max_nights: int
    origins: tuple[str, ...]
    destination: DestinationChoice
    center: Coordinate | None
    settings: SearchSettings
    max_requests: int
    depart_after: str | None = None
    depart_before: str | None = None
    return_depart_after: str | None = None
    return_arrive_before: str | None = None
    airline_codes: tuple[str, ...] = ()
    allow_codeshare: bool = False
    batch_size: int | None = None
    max_candidates: int = 60
    concurrency: int = 6
    per_city: int = 3


@dataclass(frozen=True, slots=True)
class RoundtripPlan:
    request: SearchRequest
    warnings: tuple[str, ...]
    estimated_requests: int
    max_requests: int
    start: date
    end: date
    depart_days: frozenset[int]
    return_days: frozenset[int]
    depart_dates: tuple[date, ...]
    return_dates: tuple[date, ...]

    @property
    def origins(self) -> tuple[str, ...]:
        return self.request.origins


def resolve_roundtrip_destinations(
    origins: tuple[str, ...],
    choice: DestinationChoice,
    *,
    center: Coordinate | None,
    airport_loader: AirportLoader,
    warn_unknown_origins: bool = False,
) -> Selection:
    airports = airport_loader()
    warnings = []
    if warn_unknown_origins:
        known = {airport.iata for airport in airports}
        warnings.extend(
            f"Unknown or unsupported airport code: {code}"
            for code in origins
            if code not in known
        )
    if not origins:
        raise ValueError("At least one origin airport is required")

    selection = select_destinations(
        choice, airports=airports, center=center, origins=origins
    )
    return replace(selection, warnings=(*warnings, *selection.warnings))


def prepare_roundtrip(
    query: RoundtripQuery,
    *,
    today: date,
    airport_loader: AirportLoader = load_airports,
    warn_unknown_origins: bool = False,
    airline_source: str = "airline_codes",
) -> RoundtripPlan:
    """Resolve inputs and estimate a search without creating resources or running it."""
    settings = checked_settings(RoundtripError, query.settings)
    start = checked(RoundtripError, "start", parse_date, query.start)
    end = checked(RoundtripError, "end", parse_date, query.end)
    depart_days = checked(
        RoundtripError, "depart_days", parse_weekdays, query.depart_days
    )
    return_days = checked(
        RoundtripError, "return_days", parse_weekdays, query.return_days
    )
    depart_count, return_count = checked(
        RoundtripError,
        None,
        count_feasible_dates,
        start,
        end,
        depart_days,
        return_days,
        query.min_nights,
        query.max_nights,
    )
    depart_window = checked(
        RoundtripError,
        None,
        DepartureWindow,
        after=checked_clock(RoundtripError, "depart_after", query.depart_after),
        before=checked_clock(RoundtripError, "depart_before", query.depart_before),
    )
    return_window = checked(
        RoundtripError,
        None,
        ReturnWindow,
        depart_after=checked_clock(
            RoundtripError, "return_depart_after", query.return_depart_after
        ),
        arrive_before=checked_clock(
            RoundtripError, "return_arrive_before", query.return_arrive_before
        ),
    )
    airlines, airline_warnings = parse_airline_codes(
        query.airline_codes, source=airline_source, known=known_airlines()
    )

    if start < today:
        raise RoundtripError("Start date is in the past.", field="start")
    if not depart_count:
        raise RoundtripError(
            "No departure and return dates in the range match the weekdays and nights."
        )
    origins = query.origins
    if not origins:
        raise RoundtripError(
            "At least one origin airport is required.", field="origins"
        )
    if len(origins) > MAX_ROUNDTRIP_ORIGINS:
        raise RoundtripError(
            f"At most {MAX_ROUNDTRIP_ORIGINS} origin airports can be searched at once; "
            "Google accepts 14 airports per request.",
            field="origins",
        )
    for code in origins:
        try:
            resolve_airport(code)
        except ValueError as exc:
            raise RoundtripError(
                f"Unknown origin airport code {code}.", field="origins"
            ) from exc

    selection = resolve_roundtrip_destinations(
        origins,
        query.destination,
        center=query.center,
        airport_loader=airport_loader,
        warn_unknown_origins=warn_unknown_origins,
    )
    destinations = selection.destinations
    warnings = (*airline_warnings, *selection.warnings)
    if not destinations:
        raise RoundtripError(
            "No destination airports selected.",
            warnings=warnings,
            field="destination",
        )
    check_known_airline(RoundtripError, airlines, airline_warnings, warnings)

    explicit = selection.explicit
    batch_size = destination_batch_size(len(origins), query.batch_size)
    estimated_requests = request_estimate(
        [a.iata for a in destinations],
        depart_count,
        return_count,
        origin_count=len(origins),
        batch_size=batch_size,
        max_candidates=query.max_candidates,
        explicit=explicit,
    )
    date_pairs = count_date_pairs(
        start, end, depart_days, return_days, query.min_nights, query.max_nights
    )
    if date_pairs > MAX_DATE_PAIRS:
        raise RoundtripDatePairError(date_pairs, MAX_DATE_PAIRS)
    pairs = expand_date_pairs(
        start, end, depart_days, return_days, query.min_nights, query.max_nights
    )
    depart_dates, return_dates = unique_dates(pairs)
    request = SearchRequest(
        origins=origins,
        destinations=destinations,
        pairs=tuple(pairs),
        depart_window=depart_window,
        return_window=return_window,
        settings=settings,
        batch_size=batch_size,
        concurrency=max(1, query.concurrency),
        max_candidates=query.max_candidates,
        per_city=max(1, query.per_city),
        airlines=airlines,
        allow_codeshare=query.allow_codeshare,
        explicit=explicit,
    )
    return RoundtripPlan(
        request=request,
        warnings=warnings,
        estimated_requests=estimated_requests,
        max_requests=query.max_requests,
        start=start,
        end=end,
        depart_days=depart_days,
        return_days=return_days,
        depart_dates=tuple(depart_dates),
        return_dates=tuple(return_dates),
    )


def uncached_requests(plan: RoundtripPlan, cache: FlightStore) -> int:
    """The estimate with only the discovery fetches the cache leaves open.

    The cache answers a fetch by the same rule as the run (ADR 0005), the
    stored paid answers of every provider included (ADR 0018); it counts
    Google requests only, so it needs no fallbacks.

    The confirmations stay an upper bound: which of them the cache answers
    depends on the outcome of discovery.
    """
    request = plan.request
    size = destination_batch_size(len(request.origins), request.batch_size)
    batches, singles = plan_batches(
        (a.iata for a in request.destinations), request.explicit, size
    )
    jobs = discovery_jobs(
        request.origins,
        batches,
        singles,
        plan.depart_dates,
        plan.return_dates,
        request.settings,
        request.depart_window,
        request.return_window,
    )
    discovery = sum(bool(plan_leg(job, cache).rest) for job in jobs)
    return discovery + (request.max_candidates * 2 if batches else 0)
