"""Phase 2: confirm candidates with detailed searches and combine open jaws."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date
from threading import Event
from time import monotonic

from flight_search import fli_api
from flight_search.cache import Cache
from flight_search.candidates import Candidate
from flight_search.combine import (
    FlightOption,
    Itinerary,
    combine_itineraries,
    filter_airlines,
    filter_departures,
    filter_return_legs,
)
from flight_search.config import SearchSettings
from flight_search.discover import SingleKey
from flight_search.fli_api import RequestBudget
from flight_search.leg_options import (
    Direction,
    LegTransport,
    cached_leg_options,
    check_cancelled,
    fetch_leg_options,
)
from flight_search.windows import DepartureWindow, ReturnWindow, restrictions_key

logger = logging.getLogger(__name__)
roundtrip_logger = logger.getChild("roundtrip")


def _detail_key(
    origins: tuple[str, ...],
    airports: tuple[str, ...],
    day: date,
    direction: Direction,
    settings: SearchSettings,
    restrictions,
) -> dict:
    return {
        "phase": "detail",
        # Keeps its name "home" like the discovery key (discover.batch_key).
        "home": list(origins),
        "city": list(airports),
        "date": day.isoformat(),
        "direction": direction,
        "restrictions": restrictions_key(restrictions),
        "settings": settings.cache_key(),
    }


def fetch_options(
    *,
    origins: tuple[str, ...],
    airports: tuple[str, ...],
    day: date,
    direction: Direction,
    restrictions,
    settings: SearchSettings,
    cache: Cache,
    budget: RequestBudget,
    cancel: Event | None = None,
    transport: LegTransport | None = None,
) -> list[FlightOption]:
    started = monotonic()
    listed = ", ".join(airports)
    route = "Outbound" if direction == "out" else "Return"
    key = _detail_key(origins, airports, day, direction, settings, restrictions)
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

    options = fetch_leg_options(
        key,
        trip_origins=origins,
        trip_destinations=airports,
        day=day,
        direction=direction,
        restrictions=restrictions,
        settings=settings,
        cache=cache,
        budget=budget,
        transport=transport,
        cancel=cancel,
        before_acquire=announce,
        before_request=send,
    )
    logger.debug(
        "%s %s · %s · %s in %.0f ms · options: %d",
        route,
        day,
        listed,
        source,
        (monotonic() - started) * 1000,
        len(options),
    )
    return options


def cached_options(
    *,
    origins: tuple[str, ...],
    airports: tuple[str, ...],
    day: date,
    direction: Direction,
    restrictions,
    settings: SearchSettings,
    cache: Cache,
) -> list[FlightOption] | None:
    """The options ``fetch_options`` would return from the cache, or None.

    Sends no request; an entry that is missing or expired gives None. A missing
    entry is not counted as a cache miss, as nothing was fetched instead.
    """
    key = _detail_key(origins, airports, day, direction, settings, restrictions)
    return cached_leg_options(key, cache) if cache.fresh(key) else None


def _roundtrip(
    *,
    origins: tuple[str, ...],
    airports: tuple[str, ...],
    depart_date: date,
    return_date: date,
    settings: SearchSettings,
    cache: Cache,
    budget: RequestBudget,
) -> float | None:
    started = monotonic()
    listed = ", ".join(airports)
    key = {
        "phase": "roundtrip",
        # Keeps its name "home" like the discovery key (discover.batch_key).
        "home": list(origins),
        "city": list(airports),
        "depart": depart_date.isoformat(),
        "return": return_date.isoformat(),
        "settings": settings.cache_key(),
    }
    cached = cache.get(key)
    source = "cache"
    if isinstance(cached, (int, float)):
        price = float(cached)
    elif cached == "none":
        price = None
    else:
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
        cache.put(key, price if price is not None else "none")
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
    """The reused single-fetch options of one city key and the codes left to fetch.

    An airport whose single fetch in discovery succeeded is not fetched again
    (ADR 0004); the city's other airports are fetched together. A
    failed single fetch is not reused: it is refetched here and charged to the
    budget, so the request estimate of an all-explicit run is a lower bound.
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


def confirm_options(
    candidates: Sequence[Candidate],
    *,
    origins: tuple[str, ...],
    settings: SearchSettings,
    cache: Cache,
    budget: RequestBudget,
    depart_window: DepartureWindow,
    return_window: ReturnWindow,
    progress: Callable[[int], None] | None = None,
    singles: Mapping[SingleKey, Sequence[FlightOption]] | None = None,
    cancel: Event | None = None,
    transport: LegTransport | None = None,
) -> dict[OptionKey, tuple[FlightOption, ...]]:
    """Fetch the complete, unfiltered options of every shortlisted candidate.

    Each candidate costs one fetch per direction, in shortlist order, even when
    an earlier candidate already asked for the same city, day and direction.
    With the cache on, the cache answers the repeat, so request and cache
    counts stay as before. With the cache off, the repeat is fetched again and
    its answer overwrites the earlier entry for that city, day and direction.

    The options of an explicit airport come from its successful single fetch
    in discovery (``singles``), also with the cache off; the fetch asks only
    for the city's other airports, or is left out when none remain. The
    options of both go under the same city, day and direction.

    Phase 1 only returns the cheapest page rows, so its prices are an upper
    bound for each city, not a provable lower bound. We therefore confirm a
    fixed shortlist (``--max-candidates``) and rank the confirmed itineraries;
    the result is the best of the shortlist rather than a globally proven
    optimum.
    """
    options: dict[OptionKey, tuple[FlightOption, ...]] = {}
    for index, candidate in enumerate(candidates, 1):
        city = candidate.city
        for day, direction, window in (
            (candidate.pair.depart, "out", depart_window),
            (candidate.pair.ret, "ret", return_window),
        ):
            check_cancelled(cancel)
            key = (city.key, day, direction)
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
                    cancel=cancel,
                    transport=transport,
                )
                if remaining
                else []
            )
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
    """Apply the search filters for one city, date and direction."""
    available = options.get(key, ())
    _, day, direction = key
    if direction == "out":
        within_window = filter_departures(available, depart_window)
    else:
        within_window = filter_return_legs(available, return_window, day)
    return filter_airlines(within_window, airlines, allow_codeshare)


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

    An itinerary whose (outbound, return) signature an earlier candidate
    already produced is dropped. Every call builds new Itinerary objects.
    """
    results: list[Itinerary] = []
    seen: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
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
        for itinerary in combine_itineraries(
            city_key=city.key,
            city=city.display,
            country=city.country,
            city_codes=city.codes,
            depart_date=depart,
            return_date=ret,
            outbound_options=out_options,
            return_options=ret_options,
            compatible=compatible,
        ):
            signature = (itinerary.out.signature, itinerary.ret.signature)
            if signature in seen:
                continue
            seen.add(signature)
            results.append(itinerary)

    results.sort(key=lambda item: item.sort_key)
    return results


def add_roundtrip_comparison(
    itineraries: Iterable[Itinerary],
    *,
    origins: tuple[str, ...],
    settings: SearchSettings,
    cache: Cache,
    budget: RequestBudget,
) -> None:
    """Fill ``roundtrip_price`` for each itinerary, reusing per city/date results."""
    for itinerary in itineraries:
        itinerary.roundtrip_price = _roundtrip(
            origins=origins,
            airports=itinerary.city_codes,
            depart_date=itinerary.depart_date,
            return_date=itinerary.return_date,
            settings=settings,
            cache=cache,
            budget=budget,
        )
