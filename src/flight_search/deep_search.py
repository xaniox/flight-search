"""City-scoped deep searches of a finished browser search (ADR 0009).

A job is planned against the current result, fetches without holding any lock
and is merged into whatever result is current when it ends, so deep searches
of several cities can run side by side.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from threading import Event
from typing import overload

from flight_search.airports import CityGroup, build_city_groups
from flight_search.candidates import Candidate
from flight_search.dates import DatePair
from flight_search.fallbacks import Fallbacks
from flight_search.fli_api import RequestBudget
from flight_search.oneway import (
    OnewayOutcome,
    OnewayPlan,
    OnewayResult,
    add_city_flights,
    fetch_oneway,
)
from flight_search.search import (
    CacheFailed,
    SearchResult,
    add_confirmed,
    fetch_unconfirmed,
    missing_fetches,
    next_candidates,
    unpriced_candidate,
)
from flight_search.store import FlightStore, StoreError

ROUNDTRIP_KINDS = ("next", "all", "pair")
ONEWAY_KINDS = ("all",)

Progress = Callable[[int], None]


class DeepSearchError(ValueError):
    """A deep search the search or its date rules do not allow."""


class UnknownCity(LookupError):
    """The city is not among the destinations of the search."""


def find_city(destinations, city_key: str) -> CityGroup:
    for city in build_city_groups(destinations):
        if city.key == city_key:
            return city
    raise UnknownCity(city_key)


@dataclass(frozen=True, slots=True)
class RoundtripDeepSearch:
    """Confirm candidates of one city; pairs outside the shortlist are made up."""

    candidates: tuple[Candidate, ...]
    requests: int

    def run(
        self,
        result: SearchResult,
        *,
        cache: FlightStore,
        budget: RequestBudget,
        cancel: Event,
        progress: Progress,
        fallbacks: Fallbacks | None = None,
    ):
        return fetch_unconfirmed(
            result,
            self.candidates,
            cache=cache,
            budget=budget,
            fallbacks=fallbacks,
            cancel=cancel,
            progress=progress,
        )

    def merge(self, current: SearchResult, fetched) -> SearchResult:
        return add_confirmed(current, self.candidates, fetched)


@dataclass(frozen=True, slots=True)
class OnewayDeepSearch:
    """Fetch every airport of one city alone on every admissible day; each
    fetch may buy from the paid fallbacks (ADR 0018)."""

    plan: OnewayPlan
    city: CityGroup
    fetches: tuple[tuple[date, str], ...]

    @property
    def requests(self) -> int:
        return len(self.fetches)

    def run(
        self,
        result: OnewayResult,
        *,
        cache: FlightStore,
        budget: RequestBudget,
        cancel: Event,
        progress: Progress,
        fallbacks: Fallbacks | None = None,
    ) -> list[tuple[date, str, OnewayOutcome]]:
        outcomes = []
        for done, (day, code) in enumerate(self.fetches, start=1):
            try:
                outcome = fetch_oneway(
                    self.plan,
                    day,
                    (code,),
                    cache=cache,
                    budget=budget,
                    fallbacks=fallbacks,
                    cancel=cancel,
                )
            except StoreError as exc:
                # A failing cache ends the job and keeps what it fetched.
                raise CacheFailed(outcomes, str(exc)) from exc
            if outcome.skipped:
                break
            # A failed fetch does not end the job, unlike a round trip, whose
            # pairs need both legs. The city's cell for that day shows the
            # failure unless another of its airports found a flight, and
            # nothing fetched is dropped.
            outcomes.append((day, code, outcome))
            progress(done)
        return outcomes

    def merge(self, current: OnewayResult, fetched) -> OnewayResult:
        return add_city_flights(current, self.city, fetched)


def _pair(result: SearchResult, depart: str | None, ret: str | None) -> DatePair:
    try:
        pair = DatePair(date.fromisoformat(depart or ""), date.fromisoformat(ret or ""))
    except (TypeError, ValueError) as exc:
        raise DeepSearchError("depart and ret must be ISO dates.") from exc
    if pair.ret < pair.depart:
        raise DeepSearchError("The return date is before the departure date.")
    if pair not in result.request.pairs:
        raise DeepSearchError("The date rules of the search exclude this date pair.")
    return pair


def _candidate(result: SearchResult, city: CityGroup, pair: DatePair) -> Candidate:
    """The ranked candidate of the pair, or one without a discovery price."""
    for candidate in result.candidates:
        if candidate.city.key == city.key and candidate.pair == pair:
            return candidate
    return unpriced_candidate(city, pair)


@overload
def plan_deep_search(
    result: OnewayResult,
    plan,
    city_key: str,
    kind: str,
    *,
    depart: str | None = None,
    ret: str | None = None,
) -> OnewayDeepSearch: ...


@overload
def plan_deep_search(
    result: SearchResult,
    plan,
    city_key: str,
    kind: str,
    *,
    depart: str | None = None,
    ret: str | None = None,
) -> RoundtripDeepSearch: ...


@overload
def plan_deep_search(
    result: SearchResult | OnewayResult,
    plan,
    city_key: str,
    kind: str,
    *,
    depart: str | None = None,
    ret: str | None = None,
) -> RoundtripDeepSearch | OnewayDeepSearch: ...


def plan_deep_search(
    result: SearchResult | OnewayResult,
    plan,
    city_key: str,
    kind: str,
    *,
    depart: str | None = None,
    ret: str | None = None,
) -> RoundtripDeepSearch | OnewayDeepSearch:
    """Plan one deep search of a city without sending a request."""
    if isinstance(result, OnewayResult):
        if kind not in ONEWAY_KINDS:
            raise DeepSearchError(f"Unknown deep search: {kind}.")
        city = find_city(plan.destinations, city_key)
        fetches = tuple(
            (day, code)
            for day in plan.days
            for code in city.codes
            if (day, code) not in result.alone
        )
        return OnewayDeepSearch(plan, city, fetches)

    if kind not in ROUNDTRIP_KINDS:
        raise DeepSearchError(f"Unknown deep search: {kind}.")
    city = find_city(result.request.destinations, city_key)
    confirmed = {c.pair for c in result.shortlist if c.city.key == city.key}
    if kind == "next":
        candidates = next_candidates(result, city.key, result.request.per_city)
    elif kind == "all":
        candidates = [
            _candidate(result, city, pair)
            for pair in result.request.pairs
            if pair not in confirmed
        ]
    else:
        pair = _pair(result, depart, ret)
        candidates = [] if pair in confirmed else [_candidate(result, city, pair)]
    return RoundtripDeepSearch(
        tuple(candidates), len(missing_fetches(result, candidates))
    )


def deep_search_choices(
    result: SearchResult | OnewayResult,
    plan,
    city_key: str,
    *,
    depart: str | None = None,
    ret: str | None = None,
    pair: bool = False,
) -> list[dict]:
    """The ways the dialog offers for a city, each with its estimated requests."""
    if pair:
        kinds = ("pair",)
    elif isinstance(result, OnewayResult):
        kinds = ONEWAY_KINDS
    else:
        per_city = result.request.per_city
        left = next_candidates(result, city_key, per_city)
        kinds = ("next", "all") if left else ("all",)
    choices = []
    for kind in kinds:
        job = plan_deep_search(result, plan, city_key, kind, depart=depart, ret=ret)
        choice = {"kind": kind, "requests": job.requests}
        if isinstance(job, RoundtripDeepSearch):
            choice["pairs"] = len(job.candidates)
        choices.append(choice)
    return choices
