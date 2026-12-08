"""Shared validation and resources for preparing searches."""

from collections.abc import Callable
from datetime import time
from pathlib import Path
from typing import Protocol

from flight_search.airports import AirportInfo
from flight_search.dates import DateError
from flight_search.fli_api import RequestBudget
from flight_search.store import (
    FlightStore,
    default_data_dir,
    open_store,
    parse_cache_ttl,
)
from flight_search.windows import TimeWindowError, parse_clock


class SearchInputError(ValueError):
    """Invalid search parameters.

    ``field`` names the query attribute the error concerns; ``None`` means it
    concerns several fields or none the form shows.
    """

    def __init__(
        self,
        message: str,
        *,
        warnings: tuple[str, ...] = (),
        field: str | None = None,
    ) -> None:
        super().__init__(message)
        self.warnings = warnings
        self.field = field


def checked[T](
    error: Callable[..., ValueError],
    field: str | None,
    parse: Callable[..., T],
    *args: object,
    **kwargs: object,
) -> T:
    """``parse(...)``, a date or time error raised as ``error`` of ``field``.

    The field the parser names itself wins, as for a date range.
    """
    try:
        return parse(*args, **kwargs)
    except (DateError, TimeWindowError) as exc:
        raise error(str(exc), field=exc.field or field) from exc


def checked_clock(
    error: Callable[..., ValueError], field: str, value: str | None
) -> time | None:
    """The optional clock time ``value`` of ``field``, checked like ``checked``."""
    if not value:
        return None
    return checked(error, field, parse_clock, value)


class AirlineError(SearchInputError):
    """An entry is not an IATA airline code."""


class AirportLoader(Protocol):
    def __call__(self, *, include_small: bool) -> tuple[AirportInfo, ...]: ...


def unknown_airline_message(code: str) -> str:
    """The warning for an airline ``code`` the provider's catalogue lacks
    (ADR 0012)."""
    return f"Unknown airline code: {code}"


def parse_airline_codes(
    values: tuple[str, ...], *, source: str, known: frozenset[str]
) -> tuple[frozenset[str], tuple[str, ...]]:
    """The ``known`` codes among ``values`` and a warning per unknown code.

    A malformed entry can be fixed where it was typed, so it fails; an unknown
    code warns in the order given (ADR 0016, decision 5).
    """
    codes: dict[str, None] = {}
    for part in values:
        entry = part.strip()
        if not entry:
            continue
        if not (len(entry) == 2 and entry.isascii() and entry.isalnum()):
            raise AirlineError(
                f"{source} entry {entry!r} is not an airline code "
                "(two letters or digits).",
                field="airline_codes",
            )
        codes[entry.upper()] = None
    unknown = [code for code in codes if code not in known]
    return (
        frozenset(codes).difference(unknown),
        tuple(unknown_airline_message(code) for code in unknown),
    )


def check_known_airline(
    error: Callable[..., ValueError],
    airlines: frozenset[str],
    airline_warnings: tuple[str, ...],
    warnings: tuple[str, ...],
) -> None:
    """Raise ``error`` with all ``warnings`` when every given airline is unknown.

    The filter would drop every itinerary, so the search stops before any
    request, as an empty destination choice does.
    """
    if airline_warnings and not airlines:
        raise error(
            "No known airline selected.", warnings=warnings, field="airline_codes"
        )


def create_search_resources(
    *,
    cache_dir: Path | None,
    cache_ttl: str,
    cache_enabled: bool,
    request_limit: int | None,
) -> tuple[FlightStore, RequestBudget]:
    """The store and the request budget of one job.

    Raises ValueError for an invalid TTL and StoreUnavailable when the enabled
    cache cannot be opened.
    """
    store = open_store(
        cache_dir or default_data_dir(),
        ttl=parse_cache_ttl(cache_ttl),
        enabled=cache_enabled,
    )
    return store, RequestBudget(request_limit)
