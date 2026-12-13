"""Cache-backed fetch of the unfiltered flight options of one leg."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import date
from threading import Event
from typing import TYPE_CHECKING, Literal

from flight_search import fli_api
from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.fli_api import RequestBudget
from flight_search.windows import HourBounds

if TYPE_CHECKING:
    # store imports this module for Direction and flight_airports.
    from flight_search.store import FlightStore, LegQuery, StoredFetch

Direction = Literal["out", "ret"]
"""Whether a leg goes away from the trip's origins (``out``) or back to them
(``ret``)."""

LegTransport = Callable[
    [
        tuple[str, ...],
        tuple[str, ...],
        date,
        HourBounds | None,
        SearchSettings,
    ],
    list[FlightOption],
]
"""Fetches the one-way options of one flight: (origins, destinations, day,
restrictions, settings), the airports named as the flight goes."""


class SearchCancelled(RuntimeError):
    """A cancelled search cannot start another fetch."""


class OnewayCancelled(SearchCancelled):
    """The one-way search was cancelled; no partial result is published."""


def check_cancelled(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise SearchCancelled


def flight_airports(
    trip_origins: tuple[str, ...],
    trip_destinations: tuple[str, ...],
    direction: Direction,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The (origins, destinations) of the flight of one leg of a trip.

    The flight goes away from the trip's origins for ``out`` and back to them
    for ``ret``.
    """
    if direction == "out":
        return trip_origins, trip_destinations
    return trip_destinations, trip_origins


@dataclass(frozen=True, slots=True)
class LegResolution:
    """What the cache answers for a leg query and what still needs a request.

    ``rest`` names the trip destinations a request would still have to ask;
    after ``fetch_leg_options`` it is empty.
    """

    options: tuple[FlightOption, ...]
    rest: tuple[str, ...]


def trip_destination(option: FlightOption, direction: Direction) -> str:
    """The trip destination of an option: where it lands outbound, where a
    return flight starts."""
    return option.destination if direction == "out" else option.origin


@dataclass(frozen=True, slots=True)
class LegPlan:
    """What the cache answers for a leg query, decided on fetch metadata alone.

    ``parts`` are the stored fetches that answer, each with the trip
    destinations whose rows it leaves out; ``rest`` names the trip
    destinations a request would still have to ask.
    """

    parts: tuple[tuple[StoredFetch, frozenset[str]], ...]
    rest: tuple[str, ...]


def plan_leg(
    query: LegQuery, store: FlightStore, unreadable: Collection[int] = ()
) -> LegPlan:
    """The one rule for run, lookup and estimate (ADR 0017), on metadata only.

    A destination with an own entry keeps its rule: with the cached batch,
    a non-empty own entry not older than the batch replaces its rows; without
    the batch, the own entry answers, also an empty one. Each other
    destination is answered by the newest cached batch of a part of the
    query that holds it, when that is newer than the batch or there is no
    batch; else by the batch, or it stays open. A part's rows of the
    destinations it does not answer are left out; of two parts of one second
    the later stored wins. A fetch named in ``unreadable`` counts as absent.
    Reads no payload, so the estimate can ask it on every form change;
    counts nothing.
    """
    own = {
        code: entries["fli"]
        for code, entries in store.single_fetches(query, ("fli",)).items()
        if entries["fli"].fetch_id not in unreadable
    }
    batch = store.latest_fetch(query)
    if batch is not None and batch.fetch_id in unreadable:
        batch = None
    parts = {
        codes: fetch
        for codes, fetch in store.batch_parts(query).items()
        if fetch.fetch_id not in unreadable
        and (batch is None or fetch.fetched_at > batch.fetched_at)
    }
    # Each destination without an own entry goes to the newest part holding it.
    assigned: dict[tuple[str, ...], set[str]] = {}
    for code in query.trip_destinations:
        holding = [codes for codes in parts if code in codes]
        if code not in own and holding:
            newest = max(
                holding,
                key=lambda codes: (parts[codes].fetched_at, parts[codes].fetch_id),
            )
            assigned.setdefault(newest, set()).add(code)
    answered = frozenset().union(*assigned.values())
    from_parts = tuple(
        (parts[codes], frozenset(codes) - mine) for codes, mine in assigned.items()
    )
    if batch is not None:
        newer = {
            code: single
            for code, single in own.items()
            if single.option_count and single.fetched_at >= batch.fetched_at
        }
        replaced = tuple((single, frozenset()) for single in newer.values())
        left_out = frozenset(newer) | answered
        return LegPlan(((batch, left_out), *replaced, *from_parts), ())
    singles = tuple((single, frozenset()) for single in own.values())
    rest = tuple(
        code
        for code in query.trip_destinations
        if code not in own and code not in answered
    )
    return LegPlan((*singles, *from_parts), rest)


def resolve(query: LegQuery, store: FlightStore) -> LegResolution:
    """The options of the fetches ``plan_leg`` chooses; reads their payloads.

    A fetch whose payload cannot be read counts as absent and the plan is made
    again, so a run fetches it again (ADR 0017). Counts nothing.
    """
    unreadable: set[int] = set()
    while True:
        plan = plan_leg(query, store, unreadable)
        flights = store.flights([fetch for fetch, _ in plan.parts])
        failed = {fetch.fetch_id for fetch, _ in plan.parts} - flights.keys()
        if not failed:
            options = (
                option
                for fetch, left_out in plan.parts
                for option in flights[fetch.fetch_id]
                if trip_destination(option, query.direction) not in left_out
            )
            return LegResolution(tuple(options), plan.rest)
        unreadable |= failed


def cached_leg_options(
    query: LegQuery, store: FlightStore
) -> list[FlightOption] | None:
    """The cached options of ``query``, or None while a destination is open.

    Never sends a request. A missing or expired entry is not counted as a
    cache miss, as nothing was fetched instead.
    """
    resolution = resolve(query, store)
    return None if resolution.rest else list(resolution.options)


def fetch_leg_options(
    query: LegQuery,
    *,
    store: FlightStore,
    budget: RequestBudget,
    transport: LegTransport | None = None,
    cancel: Event | None = None,
    before_acquire: Callable[[], None] | None = None,
    before_request: Callable[[], None] | None = None,
) -> LegResolution:
    """Return what the cache answers for ``query`` and fetch only the rest.

    The rest goes to the provider as one request with all the trip's origins
    (AGENTS.md: origins are never split) and is cached under its own query. A
    call counts once: a hit when the cache answers all, else a miss. Before a
    request ``before_acquire`` runs before the budget is charged and
    ``before_request`` after it, right before the transport call.
    """
    check_cancelled(cancel)
    resolution = resolve(query, store)
    store.count(hit=not resolution.rest)
    if not resolution.rest:
        return resolution
    asked = query.without_destinations(
        set(query.trip_destinations) - set(resolution.rest)
    )
    if before_acquire:
        before_acquire()
    check_cancelled(cancel)
    budget.acquire()
    if before_request:
        before_request()
    fetch = transport if transport is not None else fli_api.fetch_leg
    fetched = fetch(
        asked.origins, asked.destinations, asked.day, asked.restrictions, asked.settings
    )
    # Dated by the store's clock also with the cache off, like a read.
    fetched_at = store.now()
    options = [replace(option, fetched_at=fetched_at) for option in fetched]
    store.put_leg(asked, options, fetched_at=fetched_at)
    return LegResolution((*resolution.options, *options), ())
