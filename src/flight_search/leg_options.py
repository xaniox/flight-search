"""Cache-backed fetch of the unfiltered flight options of one leg."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from threading import Event
from typing import Literal

from flight_search import fli_api
from flight_search.cache import Cache
from flight_search.combine import OPTION_ADAPTER, FlightOption, options_from_cache
from flight_search.config import SearchSettings
from flight_search.fli_api import RequestBudget
from flight_search.windows import HourBounds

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


def cached_leg_options(key: dict, cache: Cache) -> list[FlightOption] | None:
    """The cached options under ``key``, or None; never sends a request."""
    return options_from_cache(cache.get(key))


def fetch_leg_options(
    key: dict,
    *,
    trip_origins: tuple[str, ...],
    trip_destinations: tuple[str, ...],
    day: date,
    direction: Direction,
    restrictions,
    settings: SearchSettings,
    cache: Cache,
    budget: RequestBudget,
    transport: LegTransport | None = None,
    cancel: Event | None = None,
    before_acquire: Callable[[], None] | None = None,
    before_request: Callable[[], None] | None = None,
) -> list[FlightOption]:
    """Return the cached options under ``key``, or fetch and cache them.

    ``direction`` says which way the flight goes between the trip's origins
    and destinations. On a cache miss, ``before_acquire`` runs before the
    budget is charged and ``before_request`` after it, right before the
    transport call.
    """
    check_cancelled(cancel)
    options = cached_leg_options(key, cache)
    if options is not None:
        return options
    if before_acquire:
        before_acquire()
    check_cancelled(cancel)
    budget.acquire()
    if before_request:
        before_request()
    fetch = transport if transport is not None else fli_api.fetch_leg
    options = fetch(
        *flight_airports(trip_origins, trip_destinations, direction),
        day,
        restrictions,
        settings,
    )
    cache.put(
        key, [OPTION_ADAPTER.dump_python(option, mode="json") for option in options]
    )
    return options
