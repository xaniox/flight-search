"""The search core: discovery, candidate selection and confirmation.

Free of argparse and rich, so the command line and later front ends share it.
The result keeps the unfiltered phase-2 options. ``SearchResult.itineraries()``
applies the time windows and airline filter, then ranks the itineraries.
The caller can limit how many to return.
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from threading import Event
from typing import Protocol

from flight_search.airports import AirportInfo, CityGroup, build_city_groups
from flight_search.candidates import Candidate, build_candidates, select_candidates
from flight_search.combine import FlightOption, Itinerary
from flight_search.config import SearchSettings
from flight_search.coverage import CacheCoverage
from flight_search.dates import DatePair, unique_dates
from flight_search.detail import (
    OptionKey,
    SingleKey,
    cached_options,
    confirm_options,
    confirmation_may_buy,
    fetch_options,
    rank_itineraries,
    reuse_singles,
)
from flight_search.discover import DiscoveryResult, plan_batches, run_discovery
from flight_search.fallbacks import Fallbacks, read_only
from flight_search.fli_api import RequestBudget, destination_batch_size
from flight_search.leg_options import (
    Direction,
    SearchCancelled,
    check_cancelled,
)
from flight_search.store import FlightStore, StoreError
from flight_search.transport import LegTransport
from flight_search.windows import DepartureWindow, ReturnWindow

logger = logging.getLogger(__name__)

__all__ = [
    "CacheFailed",
    "FetchFailed",
    "OptionKey",
    "SearchProgress",
    "SearchRequest",
    "SearchResult",
    "SearchStats",
    "add_confirmed",
    "fetch_unconfirmed",
    "load_known",
    "missing_fetches",
    "next_candidates",
    "run_search",
    "unpriced_candidate",
]


class SearchProgress(Protocol):
    """Where a search reports its phases; ``start`` returns the update callback."""

    def start(self, description: str, total: int) -> Callable[[int], None]: ...

    def stop(self) -> None: ...

    def discovered(self, failures: Sequence[str]) -> None: ...


@dataclass(frozen=True, slots=True)
class SearchRequest:
    """The resolved inputs of one search."""

    origins: tuple[str, ...]
    destinations: tuple[AirportInfo, ...]
    pairs: tuple[DatePair, ...]
    depart_window: DepartureWindow
    return_window: ReturnWindow
    settings: SearchSettings
    batch_size: int
    concurrency: int
    max_candidates: int
    per_city: int
    airlines: frozenset[str] = frozenset()
    """IATA codes every leg must be sold and operated by; empty means any."""
    allow_codeshare: bool = False
    """Check only the selling airline of each leg against ``airlines``."""
    explicit: frozenset[str] = frozenset()
    """Destination codes fetched alone per date and direction (ADR 0004).

    A named airport can be missing from a shared batch result page, so broad
    destinations go in batches and named ones alone.
    """

    def window(self, direction: Direction) -> DepartureWindow | ReturnWindow:
        """The time window of the flights in ``direction``."""
        return self.depart_window if direction == "out" else self.return_window


@dataclass(frozen=True, slots=True)
class SearchStats:
    destination_airports: int
    cities: int
    date_pairs: int
    distinct_departure_dates: int
    distinct_return_dates: int
    batch_size: int
    candidates: int
    shortlisted: int
    discovery_requests: int


@dataclass(frozen=True, slots=True)
class SearchResult:
    request: SearchRequest
    shortlist: tuple[Candidate, ...]
    options: Mapping[OptionKey, tuple[FlightOption, ...]]
    stats: SearchStats
    failures: tuple[str, ...]
    candidates: tuple[Candidate, ...] = ()
    """Every ranked phase-1 candidate; the shortlist is the confirmed part."""
    discovery: DiscoveryResult | None = None
    """Phase 1: prices, failed fetches and reusable options."""

    @property
    def singles(self) -> Mapping[SingleKey, tuple[FlightOption, ...]]:
        """The unfiltered options discovery got for a city's confirmation."""
        return self.discovery.singles if self.discovery else {}

    def itineraries(
        self, *, compatible: Callable[[FlightOption, FlightOption], bool] | None = None
    ) -> list[Itinerary]:
        """Rank confirmed itineraries after applying the time and airline filters."""
        return rank_itineraries(
            self.shortlist,
            self.options,
            depart_window=self.request.depart_window,
            return_window=self.request.return_window,
            airlines=self.request.airlines,
            allow_codeshare=self.request.allow_codeshare,
            compatible=compatible,
        )


def run_search(
    request: SearchRequest,
    *,
    cache: FlightStore,
    budget: RequestBudget,
    fallbacks: Fallbacks | None = None,
    progress: SearchProgress | None = None,
    cancel: Event | None = None,
    transport: LegTransport | None = None,
    coverage: CacheCoverage | None = None,
) -> SearchResult:
    """Run discovery, select the shortlist and confirm it.

    Then every pair whose two directions are known without a fetch is
    confirmed too (``load_known``), unless the search was cancelled.
    """
    destinations = request.destinations
    cities = build_city_groups(destinations)
    pairs = list(request.pairs)
    depart_dates, return_dates = unique_dates(pairs)
    batch_size = destination_batch_size(len(request.origins), request.batch_size)
    batches, singles = plan_batches(
        (a.iata for a in destinations), request.explicit, batch_size
    )
    explicit = frozenset(singles)
    batch_count = max(1, len(batches) + len(singles))

    update = (
        progress.start(
            "Pricing destinations",
            (len(depart_dates) + len(return_dates)) * batch_count,
        )
        if progress
        else None
    )
    try:
        discovery = run_discovery(
            destinations=tuple(a.iata for a in destinations),
            origins=request.origins,
            depart_dates=depart_dates,
            return_dates=return_dates,
            depart_window=request.depart_window,
            return_window=request.return_window,
            settings=request.settings,
            cache=cache,
            budget=budget,
            fallbacks=fallbacks,
            batch_size=batch_size,
            concurrency=request.concurrency,
            progress=update,
            airlines=request.airlines,
            allow_codeshare=request.allow_codeshare,
            explicit=explicit,
            city_airports=[city.codes for city in cities],
            cancel=cancel,
            transport=transport,
            coverage=coverage,
        )
    finally:
        if progress:
            progress.stop()
    failures = tuple(discovery.failures)
    check_cancelled(cancel)
    if progress:
        progress.discovered(failures)

    candidates = build_candidates(cities, discovery.screens, pairs)
    shortlist = tuple(
        select_candidates(
            candidates, per_city=request.per_city, limit=request.max_candidates
        )
    )[: max(0, request.max_candidates)]
    logger.debug(
        "Shortlisted %d of %d candidates",
        len(shortlist),
        len(candidates),
    )
    options: dict[OptionKey, tuple[FlightOption, ...]] = {}
    if shortlist:
        update = (
            progress.start("Confirming candidates", len(shortlist))
            if progress
            else None
        )
        try:
            options = confirm_options(
                shortlist,
                origins=request.origins,
                settings=request.settings,
                cache=cache,
                budget=budget,
                depart_window=request.depart_window,
                return_window=request.return_window,
                fallbacks=fallbacks,
                progress=update,
                singles=discovery.singles,
                cancel=cancel,
                transport=transport,
                coverage=coverage,
            )
        finally:
            if progress:
                progress.stop()

    stats = SearchStats(
        destination_airports=len(destinations),
        cities=len(cities),
        date_pairs=len(pairs),
        distinct_departure_dates=len(depart_dates),
        distinct_return_dates=len(return_dates),
        batch_size=batch_size,
        candidates=len(candidates),
        shortlisted=len(shortlist),
        discovery_requests=discovery.requests,
    )
    result = SearchResult(
        request=request,
        # A candidate with a key left open is not confirmed (confirm_options).
        shortlist=tuple(
            c
            for c in shortlist
            if (c.city.key, c.pair.depart, "out") in options
            and (c.city.key, c.pair.ret, "ret") in options
        ),
        options=options,
        stats=stats,
        failures=failures,
        candidates=tuple(candidates),
        discovery=discovery,
    )
    if cancel is not None and cancel.is_set():
        return result
    return load_known(result, cache, fallbacks)


def load_known(
    result: SearchResult, cache: FlightStore, fallbacks: Fallbacks | None = None
) -> SearchResult:
    """Add each (city, day, direction) known without a fetch and confirm each
    pair both of whose directions are known then; sends no request.

    Only cities with a phase-1 candidate count. A key is known when all its
    airports have reusable options from discovery, or when its fetch
    is fresh in the cache, as an earlier search or deep search left it. A key
    known in one direction only is added as well, so a deep search no longer
    counts it as a request.
    """
    request = result.request
    cities: dict[str, CityGroup] = {c.city.key: c.city for c in result.candidates}
    depart_dates, return_dates = unique_dates(request.pairs)
    found: dict[OptionKey, tuple[FlightOption, ...]] = {}
    for city in cities.values():
        for days, direction, window in (
            (depart_dates, "out", request.depart_window),
            (return_dates, "ret", request.return_window),
        ):
            for day in days:
                key = (city.key, day, direction)
                if key in result.options:
                    continue
                reused, remaining = reuse_singles(key, city.codes, result.singles)
                cached = (
                    cached_options(
                        origins=request.origins,
                        airports=remaining,
                        day=day,
                        direction=direction,
                        restrictions=window.restrictions(),
                        settings=request.settings,
                        cache=cache,
                        fallbacks=fallbacks,
                    )
                    if remaining
                    else []
                )
                if cached is not None:
                    found[key] = (*reused, *cached)
    known = {**result.options, **found}
    by_depart: defaultdict[date, list[DatePair]] = defaultdict(list)
    for pair in request.pairs:
        by_depart[pair.depart].append(pair)
    ranked = {(c.city.key, c.pair): c for c in result.candidates}
    candidates = [
        ranked.get((city.key, pair)) or unpriced_candidate(city, pair)
        for city in cities.values()
        for day in depart_dates
        if (city.key, day, "out") in known
        for pair in by_depart[day]
        if (city.key, pair.ret, "ret") in known
    ]
    return add_confirmed(result, candidates, found)


def unpriced_candidate(city: CityGroup, pair: DatePair) -> Candidate:
    """A candidate of a pair that discovery gave no price."""
    return Candidate(city, pair, math.inf)


def next_candidates(result: SearchResult, city_key: str, count: int) -> list[Candidate]:
    """The next ``count`` unconfirmed candidates of one city, in rank order."""
    confirmed = {(c.city.key, c.pair) for c in result.shortlist}
    return [
        c
        for c in result.candidates
        if c.city.key == city_key and (city_key, c.pair) not in confirmed
    ][: max(0, count)]


def missing_fetches(
    result: SearchResult, candidates: Sequence[Candidate]
) -> list[tuple[Candidate, OptionKey]]:
    """Each (city, day, direction) the candidates need that costs a fetch.

    A key that is confirmed already, or whose airports all have reusable
    options from discovery (``reuse_singles``), needs none.
    """
    missing: dict[OptionKey, Candidate] = {}
    for candidate, key in _unconfirmed(result, candidates):
        _, remaining = reuse_singles(key, candidate.city.codes, result.singles)
        if remaining:
            missing.setdefault(key, candidate)
    return [(candidate, key) for key, candidate in missing.items()]


def _unconfirmed(
    result: SearchResult, candidates: Sequence[Candidate]
) -> list[tuple[Candidate, OptionKey]]:
    """Each (city, day, direction) the candidates need that is not confirmed yet."""
    unconfirmed: dict[OptionKey, Candidate] = {}
    for candidate in candidates:
        for key in (
            (candidate.city.key, candidate.pair.depart, "out"),
            (candidate.city.key, candidate.pair.ret, "ret"),
        ):
            if key not in result.options:
                unconfirmed.setdefault(key, candidate)
    return [(candidate, key) for key, candidate in unconfirmed.items()]


class FetchFailed[T](Exception):
    """A fetch of a deep search failed; ``options`` were fetched before it."""

    def __init__(self, options: T, message: str = "A fetch failed.") -> None:
        super().__init__(message)
        self.options = options


class CacheFailed[T](FetchFailed[T], StoreError):
    """The cache failed during a deep search: a ``StoreError`` with its cause
    that keeps what was fetched before it, as the browser keeps it (ADR 0009)."""


def fetch_unconfirmed(
    result: SearchResult,
    candidates: Sequence[Candidate],
    *,
    cache: FlightStore,
    budget: RequestBudget,
    fallbacks: Fallbacks | None = None,
    cancel: Event | None = None,
    progress: Callable[[int], None] | None = None,
) -> dict[OptionKey, tuple[FlightOption, ...]]:
    """Fetch each (city, day, direction) the candidates need, each once.

    Only the days and directions that are not confirmed yet are fetched, so
    the cost matches ``missing_fetches`` with or without the cache. The
    reusable options of discovery count as fetched, as in
    ``confirm_options``. Once ``cancel`` is set, no further fetch starts and
    the options fetched so far are returned. ``progress`` receives the number
    of fetches done. As in ``confirm_options``, only the fetch of a city with
    one airport may buy from ``fallbacks``, and a key whose fallback stays
    open is left out. A failing fetch stops at once and raises ``FetchFailed``
    with the options fetched before it.
    """
    request = result.request
    options: dict[OptionKey, tuple[FlightOption, ...]] = {}
    done = 0
    for candidate, key in _unconfirmed(result, candidates):
        _, day, direction = key
        reused, remaining = reuse_singles(key, candidate.city.codes, result.singles)
        if remaining:
            if cancel is not None and cancel.is_set():
                break
            try:
                fetched = fetch_options(
                    origins=request.origins,
                    airports=remaining,
                    day=day,
                    direction=direction,
                    restrictions=request.window(direction).restrictions(),
                    settings=request.settings,
                    cache=cache,
                    budget=budget,
                    fallbacks=(
                        fallbacks
                        if confirmation_may_buy(candidate.city.codes)
                        else read_only(fallbacks)
                    ),
                    cancel=cancel,
                )
            except SearchCancelled:
                break
            except StoreError as exc:
                # A failing cache ends the job with its cause (ADR 0017) and,
                # like a failed fetch, keeps what came before it.
                raise CacheFailed(options, str(exc)) from exc
            except Exception as exc:
                # Any failed fetch ends the job but keeps what came before it
                # (ADR 0009); the caller logs the cause, a programming
                # error included.
                raise FetchFailed(options) from exc
            done += 1
            if progress:
                progress(done)
        else:
            fetched = []
        if fetched is not None:
            options[key] = (*reused, *fetched)
    return options


def add_confirmed(
    result: SearchResult,
    candidates: Sequence[Candidate],
    options: Mapping[OptionKey, tuple[FlightOption, ...]],
) -> SearchResult:
    """Add fetched options and confirm each new candidate both of whose
    directions are known now."""
    merged = {**result.options, **options}
    confirmed = {(c.city.key, c.pair) for c in result.shortlist}
    following = [
        c
        for c in candidates
        if (c.city.key, c.pair) not in confirmed
        and (c.city.key, c.pair.depart, "out") in merged
        and (c.city.key, c.pair.ret, "ret") in merged
    ]
    return replace(result, shortlist=(*result.shortlist, *following), options=merged)
