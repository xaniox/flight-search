"""SerpApi's Google Flights search as a paid fallback transport.

https://serpapi.com/google-flights-api, the balance from
https://serpapi.com/account-api; the shared request and answer
handling is in ``paid_api``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any
from urllib.parse import urlencode

from flight_search import paid_api
from flight_search.combine import FlightOption, LegInfo
from flight_search.config import SearchSettings
from flight_search.transport import LegTransport
from flight_search.windows import HourBounds

LABEL = "SerpApi"
"""The provider's name in user-visible text."""

URL = "https://serpapi.com/search.json"
ACCOUNT_URL = "https://serpapi.com/account.json"

_TRAVEL_CLASS = {"ECONOMY": "1", "PREMIUM_ECONOMY": "2", "BUSINESS": "3", "FIRST": "4"}
# SerpApi counts stops one up: 0 is any number, 1 nonstop.
_STOPS = {None: "0", 0: "1", 1: "2", 2: "3"}


def make_transport(api_key: str, stops: paid_api.StopCount) -> LegTransport:
    """A ``LegTransport`` that asks SerpApi with ``api_key``; ``stops`` reads the
    settings' most stops."""

    def transport(
        origins: tuple[str, ...],
        destinations: tuple[str, ...],
        day: date,
        _restrictions: HourBounds | None,
        settings: SearchSettings,
    ) -> list[FlightOption]:
        # The window is not sent: a paid answer is stored without one.
        params = {
            "engine": "google_flights",
            "type": "2",  # one way
            "departure_id": ",".join(origins),
            "arrival_id": ",".join(destinations),
            "outbound_date": day.isoformat(),
            "adults": str(settings.adults),
            "travel_class": _TRAVEL_CLASS[settings.cabin.upper()],
            "stops": _STOPS[paid_api.max_stops(stops, settings)],
            "currency": settings.currency,
            **paid_api.language(settings),
            # SerpApi takes the key only in the query.
            "api_key": api_key,
        }
        return paid_api.search(LABEL, URL, params, settings, _leg, secret=api_key)

    return transport


def balance(api_key: str) -> int:
    """The searches ``api_key`` has left; the account endpoint is free."""
    return paid_api.balance(
        LABEL,
        f"{ACCOUNT_URL}?{urlencode({'api_key': api_key})}",
        lambda data: data["total_searches_left"],
        secret=api_key,
    )


def _leg(segment: Mapping[str, Any]) -> LegInfo:
    return paid_api.leg(
        segment,
        _time(segment["departure_airport"]),
        _time(segment["arrival_airport"]),
        overnight=bool(segment.get("overnight")),
    )


def _time(airport: Mapping[str, Any]) -> datetime:
    return datetime.strptime(airport["time"], "%Y-%m-%d %H:%M")
