"""Cache-backed fetch of the unfiltered flight options of one leg."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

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
    before_acquire: Callable[[], None] | None = None,
    before_request: Callable[[], None] | None = None,
) -> list[FlightOption]:
    """Return the cached options under ``key``, or fetch and cache them.

    On a cache miss, ``before_acquire`` runs before the budget is charged and
    ``before_request`` after it, right before the transport call.
    """
    options = options_from_cache(cache.get(key))
    if options is not None:
        return options
    if before_acquire:
        before_acquire()
    budget.acquire()
    if before_request:
        before_request()
    fetch = transport if transport is not None else fli_api.fetch_leg
    results = fetch(home, codes, day, direction, restrictions, settings)
    options = options_from_results(results)
    cache.put(key, [option.to_dict() for option in options])
    return options
