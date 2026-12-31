"""Shared validation and resources for preparing searches."""

import logging
from collections.abc import Callable, Mapping
from datetime import time, timedelta
from pathlib import Path
from typing import Literal, Protocol

from flight_search import fli_api
from flight_search.airports import AirportInfo
from flight_search.config import SearchSettings
from flight_search.dates import DateError
from flight_search.fallbacks import (
    PAID_CLIENTS,
    FallbackProvider,
    Fallbacks,
    Warn,
    label,
    log_warning,
)
from flight_search.fli_api import RequestBudget
from flight_search.settings_file import PAID_PROVIDERS, ProviderSettings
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


def checked_settings(
    error: Callable[..., ValueError], settings: SearchSettings
) -> SearchSettings:
    """The request settings, checked as the transport will check them.

    The transport names the invalid setting for the browser form.
    """
    try:
        fli_api.validate_settings(settings)
    except ValueError as exc:
        field, _, _ = str(exc).partition(":")
        raise error(str(exc), field=field) from exc
    return settings


class AirlineError(SearchInputError):
    """An entry is not an IATA airline code."""


class AirportLoader(Protocol):
    def __call__(self) -> tuple[AirportInfo, ...]: ...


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
    max_age: timedelta | None = None,
    read_only: bool = False,
) -> tuple[FlightStore, RequestBudget]:
    """The store and the request budget of one job.

    With ``max_age`` the store also leaves out what is older than that, though
    still within the TTL: a refresh fetches it again.
    Raises ValueError for an invalid TTL and StoreUnavailable when the enabled
    cache cannot be opened.
    """
    ttl = parse_cache_ttl(cache_ttl)
    store = open_store(
        cache_dir or default_data_dir(),
        ttl=ttl if max_age is None else min(ttl, max_age),
        enabled=cache_enabled,
        read_only=read_only,
    )
    return store, RequestBudget(request_limit)


OffReason = Literal["no_key", "switched_off", "no_requests", "no_cache"]


def off_reason(settings: ProviderSettings) -> OffReason | None:
    """Why a provider's settings give no paid fallback; None when they do.

    They do with an API key, the switch on and a limit above 0. A paid answer must be kept, so
    the cache must be on as well (ADR 0018); the caller adds ``no_cache``.
    """
    if not settings.api_key:
        return "no_key"
    if not settings.fallback:
        return "switched_off"
    if settings.max_requests == 0:
        return "no_requests"
    return None


def build_fallbacks(
    providers: Mapping[str, ProviderSettings],
    store: FlightStore,
    *,
    show: Warn = log_warning,
) -> Fallbacks | None:
    """The paid fallbacks of one run or deep search, each job its own (ADR 0018).

    A provider is active with an API key, its switch on and a limit above 0
    (``off_reason``), in the order of ``PAID_PROVIDERS``. None without an active provider, and without an
    active store, as a paid answer must be kept; then with one warning. An
    estimate builds none (ADR 0018). ``show`` shows the warnings of the setup and of the limit; by default
    they are logged.
    """
    active = [
        (name, providers[name])
        for name in PAID_PROVIDERS
        if name in providers and off_reason(providers[name]) is None
    ]
    if not active:
        return None
    if not store.active:
        names = ", ".join(label(name) for name, _ in active)
        show(f"Paid fallbacks ({names}) are off without the cache")
        return None
    return Fallbacks(
        providers=tuple(
            FallbackProvider(
                name=name,
                # The clients import no fli_api; the stop reading is fli's
                # (ADR 0018).
                transport=PAID_CLIENTS[name].make_transport(
                    settings.api_key or "", fli_api.max_stop_count
                ),
                max_requests=settings.max_requests,
            )
            for name, settings in active
        ),
        warn=show,
    )


def log_fallback_summary(fallbacks: Fallbacks | None, log: logging.Logger) -> None:
    """The paid requests of a finished job per provider, sent and skipped."""
    if fallbacks is not None:
        log.info("Paid fallbacks · %s", fallbacks.summary())
