"""Cache-backed fetch of the unfiltered flight options of one leg."""

from __future__ import annotations

from collections.abc import Callable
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
    from flight_search.store import FlightStore, LegQuery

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


def _trip_destination(option: FlightOption, direction: Direction) -> str:
    return option.destination if direction == "out" else option.origin


def resolve(query: LegQuery, store: FlightStore) -> LegResolution:
    """The one rule for run, lookup and estimate (ADR 0017); reads payloads.

    A cached batch answers, its rows of a destination replaced by a non-empty
    own entry not older than the batch. Without the batch, each destination
    with an own entry, also an empty one, is taken from it; the rest is
    answered by a cached batch of exactly the rest, or stays open. Counts
    nothing in the statistics.
    """
    own = {
        code: entries["fli"] for code, entries in store.singles(query, ("fli",)).items()
    }
    batch = store.leg(query, counted=False)
    if batch is not None:
        newer = {
            code
            for code, single in own.items()
            if single.options and single.fetched_at >= batch.fetched_at
        }
        kept = [
            option
            for option in batch.options
            if _trip_destination(option, query.direction) not in newer
        ]
        replaced = [option for code in newer for option in own[code].options]
        return LegResolution((*kept, *replaced), ())
    singles = tuple(option for single in own.values() for option in single.options)
    rest = tuple(code for code in query.trip_destinations if code not in own)
    if rest and len(rest) < len(query.trip_destinations):
        rest_batch = store.leg(query.without_destinations(own), counted=False)
        if rest_batch is not None:
            return LegResolution((*singles, *rest_batch.options), ())
    return LegResolution(singles, rest)


def missing_destinations(query: LegQuery, store: FlightStore) -> tuple[str, ...]:
    """The rest of ``resolve`` by SQL alone, for the estimate (ADR 0005).

    It reads no payload, so an unreadable fresh fetch counts as answered.
    """
    if store.fresh(query):
        return ()
    own = store.fresh_destinations(query)
    rest = tuple(code for code in query.trip_destinations if code not in own)
    if (
        rest
        and len(rest) < len(query.trip_destinations)
        and store.fresh(query.without_destinations(own))
    ):
        return ()
    return rest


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

    The rest goes to the provider as one request with the whole home side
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
