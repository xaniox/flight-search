"""Cache-backed fetch of the unfiltered flight options of one leg."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from threading import Event

from fli.models import TimeRestrictions

from flight_search import fli_api
from flight_search.cache import Cache
from flight_search.combine import FlightOption, options_from_cache, options_from_results
from flight_search.config import SearchSettings
from flight_search.fli_api import RequestBudget

LegTransport = Callable[
    [
        tuple[str, ...],
        tuple[str, ...],
        date,
        str,
        TimeRestrictions | None,
        SearchSettings,
    ],
    list,
]


class SearchCancelled(RuntimeError):
    """A cancelled search cannot start another fetch."""


class OnewayCancelled(SearchCancelled):
    """The one-way search was cancelled; no partial result is published."""


def check_cancelled(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise SearchCancelled


def cached_leg_options(key: dict, cache: Cache) -> list[FlightOption] | None:
    """The cached options under ``key``, or None; never sends a request."""
    return options_from_cache(cache.get(key))


def fetch_leg_options(
    key: dict,
    *,
    home: tuple[str, ...],
    codes: tuple[str, ...],
    day: date,
    direction: str,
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

    On a cache miss, ``before_acquire`` runs before the budget is charged and
    ``before_request`` after it, right before the transport call.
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
    results = fetch(home, codes, day, direction, restrictions, settings)
    options = options_from_results(results)
    cache.put(key, [option.to_dict() for option in options])
    return options
