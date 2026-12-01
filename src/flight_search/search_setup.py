"""Shared validation and resources for preparing searches."""

from pathlib import Path
from typing import Protocol

from flight_search.airports import AirportInfo
from flight_search.cache import Cache, default_cache_dir, parse_duration
from flight_search.fli_api import RequestBudget


class SearchInputError(ValueError):
    """Invalid search parameters."""

    def __init__(self, message: str, *, warnings: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.warnings = warnings


class AirlineError(SearchInputError):
    """An entry is not an IATA airline code."""


class AirportLoader(Protocol):
    def __call__(self, *, include_small: bool) -> tuple[AirportInfo, ...]: ...


def parse_airline_codes(values: tuple[str, ...], *, source: str) -> frozenset[str]:
    codes = set()
    for part in values:
        entry = part.strip()
        if not entry:
            continue
        if not (len(entry) == 2 and entry.isascii() and entry.isalnum()):
            raise AirlineError(
                f"{source} entry {entry!r} is not an airline code "
                "(two letters or digits)."
            )
        codes.add(entry.upper())
    return frozenset(codes)


def create_search_resources(
    *,
    cache_dir: Path | None,
    cache_ttl: str,
    cache_enabled: bool,
    request_limit: int | None,
) -> tuple[Cache, RequestBudget]:
    cache = Cache(
        directory=cache_dir or default_cache_dir(),
        ttl=parse_duration(cache_ttl),
        enabled=cache_enabled,
    )
    return cache, RequestBudget(request_limit)
