"""Cache-backed fetch of the unfiltered flight options of one leg."""

from __future__ import annotations

from collections.abc import Callable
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


def cached_leg_options(
    query: LegQuery, store: FlightStore
) -> list[FlightOption] | None:
    """The cached options of ``query``, or None; never sends a request.

    A missing or expired entry is not counted as a cache miss, as nothing was
    fetched instead.
    """
    if not store.fresh(query):
        return None
    cached = store.leg(query)
    return list(cached.options) if cached is not None else None


def fetch_leg_options(
    query: LegQuery,
    *,
    store: FlightStore,
    budget: RequestBudget,
    transport: LegTransport | None = None,
    cancel: Event | None = None,
    before_acquire: Callable[[], None] | None = None,
    before_request: Callable[[], None] | None = None,
) -> list[FlightOption]:
    """Return the cached options of ``query``, or fetch and cache them.

    On a cache miss, ``before_acquire`` runs before the budget is charged and
    ``before_request`` after it, right before the transport call.
    """
    check_cancelled(cancel)
    cached = store.leg(query)
    if cached is not None:
        return list(cached.options)
    if before_acquire:
        before_acquire()
    check_cancelled(cancel)
    budget.acquire()
    if before_request:
        before_request()
    fetch = transport if transport is not None else fli_api.fetch_leg
    options = fetch(
        query.origins, query.destinations, query.day, query.restrictions, query.settings
    )
    store.put_leg(query, options)
    return options
