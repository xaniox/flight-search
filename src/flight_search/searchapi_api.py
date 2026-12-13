"""SearchApi's Google Flights search as a paid fallback transport.

https://www.searchapi.io/docs/google-flights-api, the balance from
``/api/v1/me``; the shared request and
answer handling is in ``paid_api``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from flight_search import paid_api
from flight_search.combine import FlightOption, LegInfo
from flight_search.config import SearchSettings
from flight_search.transport import LegTransport
from flight_search.windows import HourBounds

LABEL = "SearchApi"
"""The provider's name in user-visible text."""

URL = "https://www.searchapi.io/api/v1/search"
ACCOUNT_URL = "https://www.searchapi.io/api/v1/me"

_TRAVEL_CLASS = {
    "ECONOMY": "economy",
    "PREMIUM_ECONOMY": "premium_economy",
    "BUSINESS": "business",
    "FIRST": "first_class",
}
_STOPS = {
    None: "any",
    0: "nonstop",
    1: "one_stop_or_fewer",
    2: "two_stops_or_fewer",
}


def make_transport(api_key: str, stops: paid_api.StopCount) -> LegTransport:
    """A ``LegTransport`` that asks SearchApi with ``api_key``; ``stops`` reads the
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
            "flight_type": "one_way",
            "departure_id": ",".join(origins),
            "arrival_id": ",".join(destinations),
            "outbound_date": day.isoformat(),
            "adults": str(settings.adults),
            "travel_class": _TRAVEL_CLASS[settings.cabin.upper()],
            "stops": _STOPS[paid_api.max_stops(stops, settings)],
            "currency": settings.currency,
            **paid_api.language(settings),
        }
        return paid_api.search(
            LABEL,
            URL,
            params,
            settings,
            _leg,
            secret=api_key,
            headers={"Authorization": f"Bearer {api_key}"},
        )

    return transport


def balance(api_key: str) -> int:
    """The searches ``api_key`` has left; the ``/me`` endpoint is free."""
    return paid_api.balance(
        LABEL,
        ACCOUNT_URL,
        lambda data: data["account"]["remaining_searches"],
        secret=api_key,
        headers={"Authorization": f"Bearer {api_key}"},
    )


def _leg(segment: Mapping[str, Any]) -> LegInfo:
    return paid_api.leg(
        segment,
        _time(segment["departure_airport"]),
        _time(segment["arrival_airport"]),
        overnight=bool(segment.get("is_overnight")),
    )


def _time(airport: Mapping[str, Any]) -> datetime:
    return datetime.strptime(f"{airport['date']} {airport['time']}", "%Y-%m-%d %H:%M")
