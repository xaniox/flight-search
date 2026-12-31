"""Phase 2: confirm candidates with detailed searches and combine open jaws."""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import date
from threading import Event
from time import monotonic

from flight_search import fli_api
from flight_search.candidates import Candidate
from flight_search.combine import (
    FlightOption,
    Itinerary,
    combine_itineraries,
    filter_airlines,
    filter_departures,
    filter_return_legs,
    one_offer_per_flight,
)
from flight_search.config import SearchSettings
from flight_search.coverage import CacheCoverage
from flight_search.discover import SingleKey
from flight_search.fallbacks import Fallbacks, read_only
from flight_search.fli_api import RequestBudget
from flight_search.leg_options import (
    Direction,
    cache_gaps,
    cached_leg_options,
    check_cancelled,
    fetch_leg_options,
)
from flight_search.store import FareQuery, FlightStore, LegQuery
from flight_search.transport import LegTransport
from flight_search.windows import DepartureWindow, ReturnWindow

logger = logging.getLogger(__name__)
roundtrip_logger = logger.getChild("roundtrip")


def fetch_options(
    *,
    origins: tuple[str, ...],
    airports: tuple[str, ...],
    day: date,
    direction: Direction,
    restrictions,
    settings: SearchSettings,
    cache: FlightStore,
    budget: RequestBudget,
    fallbacks: Fallbacks | None = None,
    cancel: Event | None = None,
    transport: LegTransport | None = None,
    coverage: CacheCoverage | None = None,
) -> list[FlightOption] | None:
    """The unfiltered options of ``airports``; a fetch of one airport buys
    from ``fallbacks`` when they may buy (ADR 0018).

    None while that airport's fallback stays open: Google answered it empty
    and no provider did, so a deep search asks it again (docs/behaviour.md,
    Paid fallbacks). With ``coverage``, None while the cache leaves an airport
    open.
    """
    started = monotonic()
    listed = ", ".join(airports)
    route = "Outbound" if direction == "out" else "Return"
    source = "cache"

    def announce() -> None:
        logger.debug(
            "Fetching %s %s from Google · %s",
            route.lower(),
            day,
            listed,
        )

    def send() -> None:
        nonlocal source
        source = "Google"

    query = LegQuery(origins, airports, day, direction, restrictions, settings)
    resolution = fetch_leg_options(
        query,
        store=cache,
        budget=budget,
        fallbacks=fallbacks,
        transport=transport,
        cancel=cancel,
        before_acquire=announce,
        before_request=send,
        coverage=coverage,
    )
    options = list(resolution.options)
    logger.debug(
        "%s %s · %s · %s in %.0f ms · options: %d",
        route,
        day,
        listed,
        source,
        (monotonic() - started) * 1000,
        len(options),
    )
    # A cache-only read stays open, and a fetch that may buy; the others never
    # buy (ADR 0018).
    if cache_gaps(query, resolution, fallbacks):
        return None
    return options


def cached_options(
    *,
    origins: tuple[str, ...],
    airports: tuple[str, ...],
    day: date,
    direction: Direction,
    restrictions,
    settings: SearchSettings,
    cache: FlightStore,
    fallbacks: Fallbacks | None = None,
) -> list[FlightOption] | None:
    """The options ``fetch_options`` would return from the cache, or None.

    Sends no request; an entry that is missing or expired, or an open
    fallback, gives None. A missing entry is not counted as a cache miss, as
    nothing was fetched instead.
    """
    return cached_leg_options(
        LegQuery(origins, airports, day, direction, restrictions, settings),
        cache,
        fallbacks,
    )


def _roundtrip(
    *,
    origins: tuple[str, ...],
    airports: tuple[str, ...],
    depart_date: date,
    return_date: date,
    settings: SearchSettings,
    cache: FlightStore,
    budget: RequestBudget,
) -> float | None:
    started = monotonic()
    listed = ", ".join(airports)
    query = FareQuery(origins, airports, depart_date, return_date, settings)
    asked, price = cache.roundtrip(query)
    source = "cache"
    if not asked:
        roundtrip_logger.debug(
            "Fetching %s to %s from Google · %s",
            depart_date,
            return_date,
            listed,
        )
        # A round-trip search costs 1 + top_n fetches; top_n=1 keeps it at two.
        budget.acquire(2)
        source = "Google"
        price = fli_api.roundtrip_price(
            list(origins), list(airports), depart_date, return_date, settings
        )
        cache.put_roundtrip(query, price)
    roundtrip_logger.debug(
        "%s to %s · %s · %s in %.0f ms · %s",
        depart_date,
        return_date,
        listed,
        source,
        (monotonic() - started) * 1000,
        f"{price} {settings.currency}" if price is not None else "no fare found",
    )
    return price


OptionKey = tuple[str, date, Direction]
"""(city key, day, direction) of one phase-2 fetch.

Defined here, where confirmation creates the options; ``search.py`` imports it
from here, as this module does not import ``search.py``.
"""


def reuse_singles(
    key: OptionKey,
    airports: tuple[str, ...],
    singles: Mapping[SingleKey, Sequence[FlightOption]],
) -> tuple[tuple[FlightOption, ...], tuple[str, ...]]:
    """The reused discovery options of one city key and the codes left to fetch.

    An airport whose single fetch in discovery succeeded is not fetched again
    (ADR 0004), nor are the city's other airports when they were a batch of
    their own; else these are fetched together. A failed fetch is not reused:
    it is refetched here and charged to the budget, so the request estimate of
    an all-explicit run is a lower bound. A fetch whose fallback stayed open is
    not reused either.
    """
    _, day, direction = key
    reused: list[FlightOption] = []
    remaining: list[str] = []
    for code in airports:
        found = singles.get((code, day, direction))
        if found is None:
            remaining.append(code)
        else:
            reused.extend(found)
    return tuple(reused), tuple(remaining)


def confirmation_may_buy(airports: Collection[str]) -> bool:
    """Whether the fetch of a city's ``airports`` may buy from the paid
    fallbacks: only with one airport, as of several one can be missing only
    because the others crowded it out (ADR 0018)."""
    return len(airports) == 1


def confirm_options(
    candidates: Sequence[Candidate],
    *,
    origins: tuple[str, ...],
    settings: SearchSettings,
    cache: FlightStore,
    budget: RequestBudget,
    depart_window: DepartureWindow,
    return_window: ReturnWindow,
    fallbacks: Fallbacks | None = None,
    progress: Callable[[int], None] | None = None,
    singles: Mapping[SingleKey, Sequence[FlightOption]] | None = None,
    cancel: Event | None = None,
    transport: LegTransport | None = None,
    coverage: CacheCoverage | None = None,
) -> dict[OptionKey, tuple[FlightOption, ...]]:
    """Fetch the complete, unfiltered options of every shortlisted candidate.

    Each city, day and direction is fetched once, in shortlist order, with or
    without the cache (ADR 0005); candidates that share one share its options.

    The options of an explicit airport come from its successful single fetch
    in discovery (``singles``), also with the cache off, and so do those of a
    batch of exactly the city's other airports; the fetch asks only for the
    airports left, or is left out when none remain. The
    options of both go under the same city, day and direction.

    Phase 1 only returns the cheapest page rows, so its prices are an upper
    bound for each city, not a provable lower bound. We therefore confirm a
    fixed shortlist (``--max-candidates``) and rank the confirmed itineraries;
    the result is the best of the shortlist rather than a globally proven
    optimum.

    Only the fetch of a city with one airport may buy from ``fallbacks``
    (ADR 0018); while its fallback stays open, its key is left out and not
    asked again.
    """
    options: dict[OptionKey, tuple[FlightOption, ...]] = {}
    asked: set[OptionKey] = set()
    for index, candidate in enumerate(candidates, 1):
        city = candidate.city
        for day, direction, window in (
            (candidate.pair.depart, "out", depart_window),
            (candidate.pair.ret, "ret", return_window),
        ):
            check_cancelled(cancel)
            key = (city.key, day, direction)
            if key in asked:
                continue
            asked.add(key)
            reused, remaining = reuse_singles(key, city.codes, singles or {})
            fetched = (
                fetch_options(
                    origins=origins,
                    airports=remaining,
                    day=day,
                    direction=direction,
                    restrictions=window.restrictions(),
                    settings=settings,
                    cache=cache,
                    budget=budget,
                    fallbacks=(
                        fallbacks
                        if confirmation_may_buy(city.codes)
                        else read_only(fallbacks)
                    ),
                    cancel=cancel,
                    transport=transport,
                    coverage=coverage,
                )
                if remaining
                else []
            )
            if fetched is not None:
                options[key] = (*reused, *fetched)
        if progress:
            progress(index)
    return options


def eligible_options(
    key: OptionKey,
    options: Mapping[OptionKey, Sequence[FlightOption]],
    *,
    depart_window: DepartureWindow,
    return_window: ReturnWindow,
    airlines: frozenset[str],
    allow_codeshare: bool,
) -> list[FlightOption]:
    """The flights of one city, date and direction that pass the search
    filters, one offer per flight."""
    available = options.get(key, ())
    _, day, direction = key
    if direction == "out":
        within_window = filter_departures(available, depart_window)
    else:
        within_window = filter_return_legs(available, return_window, day)
    return one_offer_per_flight(
        filter_airlines(within_window, airlines, allow_codeshare)
    )


def rank_itineraries(
    candidates: Iterable[Candidate],
    options: Mapping[OptionKey, Sequence[FlightOption]],
    *,
    depart_window: DepartureWindow,
    return_window: ReturnWindow,
    airlines: frozenset[str] = frozenset(),
    allow_codeshare: bool = False,
    compatible: Callable[[FlightOption, FlightOption], bool] | None = None,
) -> list[Itinerary]:
    """Combine each candidate's options inside the windows that pass the
    airline check, cheapest first.

    Every call builds new Itinerary objects.
    """
    results: list[Itinerary] = []
    for candidate in candidates:
        city = candidate.city
        depart, ret = candidate.pair.depart, candidate.pair.ret
        out_options, ret_options = (
            eligible_options(
                key,
                options,
                depart_window=depart_window,
                return_window=return_window,
                airlines=airlines,
                allow_codeshare=allow_codeshare,
            )
            for key in ((city.key, depart, "out"), (city.key, ret, "ret"))
        )
        results += combine_itineraries(
            city_key=city.key,
            city=city.display,
            country=city.country,
            city_codes=city.codes,
            depart_date=depart,
            return_date=ret,
            outbound_options=out_options,
            return_options=ret_options,
            compatible=compatible,
        )

    results.sort(key=lambda item: item.sort_key)
    return results


def add_roundtrip_comparison(
    itineraries: Iterable[Itinerary],
    *,
    origins: tuple[str, ...],
    settings: SearchSettings,
    cache: FlightStore,
    budget: RequestBudget,
) -> None:
    """Fill ``roundtrip_price`` for each itinerary.

    The fare of a city's airports and dates is asked once, with or without the
    cache (ADR 0005); the itineraries that share them share it.
    """
    fares: dict[tuple[tuple[str, ...], date, date], float | None] = {}
    for itinerary in itineraries:
        trip = (itinerary.city_codes, itinerary.depart_date, itinerary.return_date)
        if trip not in fares:
            airports, depart_date, return_date = trip
            fares[trip] = _roundtrip(
                origins=origins,
                airports=airports,
                depart_date=depart_date,
                return_date=return_date,
                settings=settings,
                cache=cache,
                budget=budget,
            )
        itinerary.roundtrip_price = fares[trip]
