"""What the paid fallback clients ``serpapi_api`` and ``searchapi_api`` share.

Both providers answer a Google Flights search with the same JSON envelope
(``search_metadata``, ``search_parameters``, ``best_flights``,
``other_flights``). This module sends one request with a fixed timeout, tells
an empty answer from a failure and turns the flights into ``FlightOption``s;
each client builds its request and reads its legs' times. It also reads the
searches a key has left from a provider's free account endpoint.

SerpApi takes the key only as a query parameter, so no failure here names the
request URL, and the provider's own error text is stripped of the key.
"""

from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from flight_search.combine import FlightOption, LegInfo
from flight_search.config import SearchSettings
from flight_search.transport import ProviderError

TIMEOUT_SECONDS = 30
"""Every paid request waits at most this long for its answer."""

ACCOUNT_TIMEOUT_SECONDS = 10
"""A balance request waits at most this long; the browser menu waits for it."""

StopCount = Callable[[SearchSettings], int | None]
"""Reads the most stops of the settings as the Google transport reads them
(``fli_api.max_stop_count``), ``None`` for any number; raises ``ValueError``
for a value it rejects. The caller passes it in, so a client imports no
``fli_api`` (ADR 0018)."""

# A carrier code is two letters or digits, at least one a letter: IATA
# assigns no all-digit code, so "534" is a number without a carrier.
_FLIGHT_NUMBER = re.compile(r"^\s*([A-Z][A-Z0-9]|[0-9][A-Z])\s*(\S+)\s*$")


def max_stops(stops: StopCount, settings: SearchSettings) -> int | None:
    """The most stops ``settings`` allow, read by ``stops``; ``None`` for any
    number. A value it rejects is a ``ProviderError``, raised before any
    request."""
    try:
        return stops(settings)
    except ValueError as exc:
        raise ProviderError(
            f"max_stops: {exc}", status_code=None, kind="settings"
        ) from None


def language(settings: SearchSettings) -> dict[str, str]:
    """``gl`` and ``hl`` from the country and the language, where set."""
    params = {}
    if settings.country:
        params["gl"] = settings.country.lower()
    if settings.language:
        params["hl"] = settings.language.split("-")[0].lower()
    return params


def search(
    provider: str,
    url: str,
    params: Mapping[str, str],
    settings: SearchSettings,
    read_leg: Callable[[Mapping[str, Any]], LegInfo],
    *,
    secret: str,
    headers: Mapping[str, str] | None = None,
) -> list[FlightOption]:
    """Ask ``provider`` once and return its flights in ``settings.currency``.

    An answer with status ``Success`` and no flights is an empty list, with
    or without an ``error`` text. Any other answer, a broken body, a network
    failure or a timeout, and an answer in another currency, raise
    ``ProviderError``.
    """
    request = urllib.request.Request(
        f"{url}?{urllib.parse.urlencode(params)}", headers=dict(headers or {})
    )
    data = _answer(provider, request, secret)
    metadata = data.get("search_metadata") or {}
    status = metadata.get("status")
    if status != "Success":
        raise _error(provider, f"search status {status!r}", data, secret, kind="status")
    echo = (data.get("search_parameters") or {}).get("currency")
    if echo is not None and str(echo).upper() != settings.currency.upper():
        raise ProviderError(
            f"{provider} answered in {echo}, not in {settings.currency}",
            status_code=None,
            kind="currency",
        )
    try:
        return [
            _option(flight, settings.currency, read_leg)
            for flight in [
                *(data.get("best_flights") or []),
                *(data.get("other_flights") or []),
            ]
            # A flight without a price cannot be compared.
            if flight.get("price") is not None
        ]
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise ProviderError(
            f"{provider} answered flights in an unknown form ({type(exc).__name__})",
            status_code=None,
            kind="answer",
        ) from None


def balance(
    provider: str,
    url: str,
    read: Callable[[Mapping[str, Any]], object],
    *,
    secret: str,
    headers: Mapping[str, str] | None = None,
) -> int:
    """The searches left that ``read`` finds in ``provider``'s account answer.

    A failed request and an answer without a whole number raise
    ``ProviderError``. Its message quotes no text of the provider: the account
    answers name the key and the provider's pages.
    """
    request = urllib.request.Request(url, headers=dict(headers or {}))
    data = _answer(
        provider, request, secret, timeout=ACCOUNT_TIMEOUT_SECONDS, quote=False
    )
    try:
        left = read(data)
    except (AttributeError, KeyError, TypeError):
        left = None
    if not isinstance(left, int) or isinstance(left, bool):
        raise ProviderError(
            f"{provider} reported no balance", status_code=None, kind="answer"
        )
    return left


def leg(
    segment: Mapping[str, Any],
    departure: datetime,
    arrival: datetime,
    *,
    overnight: bool,
) -> LegInfo:
    """One leg of a paid answer; the providers report no operating carrier."""
    flight_number = str(segment["flight_number"])
    match = _FLIGHT_NUMBER.match(flight_number)
    airline, number = match.groups() if match else ("", flight_number)
    return LegInfo(
        airline=airline,
        airline_name=str(segment.get("airline") or airline),
        flight_number=number,
        origin=segment["departure_airport"]["id"],
        destination=segment["arrival_airport"]["id"],
        departure=departure.isoformat(),
        arrival=arrival.isoformat(),
        duration=int(segment["duration"]),
        aircraft=segment.get("airplane"),
        operating_airline_reported=False,
        overnight=overnight,
    )


def _answer(
    provider: str,
    request: urllib.request.Request,
    secret: str,
    *,
    timeout: int = TIMEOUT_SECONDS,
    quote: bool = True,
) -> dict:
    """The JSON object of the answer; ``quote`` adds the provider's error text."""
    # ``from None`` everywhere: the chained urllib exception carries the URL.
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            body = reply.read()
    except urllib.error.HTTPError as exc:
        with exc:
            data = _json(_error_body(exc))
        raise _error(
            provider,
            f"HTTP {exc.code}",
            (data or {}) if quote else {},
            secret,
            kind="HTTPError",
            status_code=exc.code,
        ) from None
    except TimeoutError:
        raise _timed_out(provider, timeout) from None
    # A connection cut while the answer is read raises an HTTPException, no
    # OSError.
    except (OSError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, TimeoutError):
            # A connect timeout comes wrapped in a URLError.
            raise _timed_out(provider, timeout) from None
        raise ProviderError(
            f"{provider} could not be reached ({type(reason).__name__})",
            status_code=None,
            kind="network",
        ) from None
    data = _json(body)
    if data is None:
        raise ProviderError(
            f"{provider} answered no JSON object", status_code=None, kind="json"
        )
    return data


def _timed_out(provider: str, timeout: int) -> ProviderError:
    return ProviderError(
        f"{provider} did not answer within {timeout} s",
        status_code=None,
        kind="timeout",
    )


def _error_body(exc: urllib.error.HTTPError) -> bytes:
    """The body of an error answer; empty when the connection drops."""
    try:
        return exc.read()
    except (OSError, http.client.HTTPException):
        return b""


def _json(body: bytes) -> dict | None:
    try:
        data = json.loads(body)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _error(
    provider: str,
    what: str,
    data: Mapping[str, Any],
    secret: str,
    *,
    kind: object,
    status_code: int | None = None,
) -> ProviderError:
    message = f"{provider} failed: {what}"
    if isinstance(text := data.get("error"), str) and text:
        message += f": {text.replace(secret, '***') if secret else text}"
    return ProviderError(message, status_code=status_code, kind=str(kind))


def _option(
    flight: Mapping[str, Any],
    currency: str,
    read_leg: Callable[[Mapping[str, Any]], LegInfo],
) -> FlightOption:
    legs = tuple(read_leg(segment) for segment in flight["flights"])
    return FlightOption(
        price=float(flight["price"]),
        currency=currency,
        departure=legs[0].departure,
        arrival=legs[-1].arrival,
        stops=len(legs) - 1,
        duration=int(flight["total_duration"]),
        legs=legs,
    )
