"""Offline stand-ins for the paid fallback providers SerpApi and SearchApi.

``FakeHttp`` replaces ``urllib.request.urlopen`` and answers each request by
the host it goes to, so one fake serves both providers;
``assert_no_secret`` checks a text for the key and the request URLs. The
recorded answers are cut down from the providers' documentation: SerpApi's
first best flight of https://serpapi.com/google-flights-api (its first two
legs), SearchApi's of https://www.searchapi.io/docs/google-flights-api, each
in the envelope ``search_metadata``, ``search_parameters``,
``best_flights``.
"""

from __future__ import annotations

import copy
import io
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from email.message import Message
from typing import Any, Self
from urllib.parse import parse_qs, urlsplit

KEY = "sk-test-secret"
PROVIDERS = ("serpapi", "searchapi")
SERPAPI_HOST = "serpapi.com"
SEARCHAPI_HOST = "www.searchapi.io"
HOST = {"serpapi": SERPAPI_HOST, "searchapi": SEARCHAPI_HOST}


class _Reply:
    """What ``urlopen`` returns for HTTP 200."""

    def __init__(self, body: bytes) -> None:
        self._body = body
        self.status = 200

    def read(self, *_args: Any) -> bytes:
        return self._body

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


@dataclass
class FakeHttp:
    """Answers ``urlopen`` per host and records every request.

    An outcome is a dict (HTTP 200 with that JSON), bytes (HTTP 200 with
    that body), an ``(int, dict)`` pair (that HTTP status with that JSON) or
    an exception to raise. A request to a host without an outcome fails the
    test.
    """

    outcomes: dict[str, Any] = field(default_factory=dict)
    requests: list[urllib.request.Request] = field(default_factory=list)
    timeouts: list[object] = field(default_factory=list)

    def __call__(self, request, data=None, timeout=None, **_kwargs):
        assert isinstance(request, urllib.request.Request)
        self.requests.append(request)
        self.timeouts.append(timeout)
        host = urlsplit(request.full_url).hostname or ""
        if host not in self.outcomes:
            raise AssertionError(f"unexpected request to {host}")
        outcome = self.outcomes[host]
        if isinstance(outcome, BaseException):
            raise outcome
        if isinstance(outcome, tuple):
            status, payload = outcome
            raise urllib.error.HTTPError(
                request.full_url,
                status,
                "Error",
                Message(),
                io.BytesIO(json.dumps(payload).encode()),
            )
        if isinstance(outcome, bytes):
            return _Reply(outcome)
        return _Reply(json.dumps(outcome).encode())

    @property
    def params(self) -> dict[str, str]:
        """The query parameters of the one request."""
        (request,) = self.requests
        return {
            name: values[-1]
            for name, values in parse_qs(urlsplit(request.full_url).query).items()
        }


def assert_no_secret(text: str, http: FakeHttp) -> None:
    """``text`` names no key and no request URL."""
    assert KEY not in text
    for request in http.requests:
        assert request.full_url not in text
        query = urlsplit(request.full_url).query
        assert not query or query not in text


SERPAPI_FLIGHTS: dict[str, Any] = {
    "search_metadata": {"id": "651a585815afff2d53eb9a5e", "status": "Success"},
    "search_parameters": {"engine": "google_flights", "currency": "USD"},
    "best_flights": [
        {
            "flights": [
                {
                    "departure_airport": {"id": "PEK", "time": "2023-10-03 15:10"},
                    "arrival_airport": {"id": "HND", "time": "2023-10-03 19:35"},
                    "duration": 205,
                    "airplane": "Boeing 787",
                    "airline": "ANA",
                    "flight_number": "NH 962",
                },
                {
                    "departure_airport": {"id": "HND", "time": "2023-10-03 21:05"},
                    "arrival_airport": {"id": "LAX", "time": "2023-10-03 15:10"},
                    "duration": 605,
                    "airplane": "Boeing 787",
                    "airline": "ANA",
                    "flight_number": "NH 126",
                    "overnight": True,
                },
            ],
            "total_duration": 900,
            "price": 2512,
        }
    ],
}

SEARCHAPI_FLIGHTS: dict[str, Any] = {
    "search_metadata": {"id": "search_example", "status": "Success"},
    "search_parameters": {"engine": "google_flights", "currency": "USD"},
    "best_flights": [
        {
            "flights": [
                {
                    "departure_airport": {
                        "id": "JFK",
                        "date": "2024-12-09",
                        "time": "22:00",
                    },
                    "arrival_airport": {
                        "id": "LIS",
                        "date": "2024-12-10",
                        "time": "09:55",
                    },
                    "duration": 415,
                    "airplane": "Airbus A330-900neo",
                    "airline": "Tap Air Portugal",
                    "flight_number": "TP 210",
                    "is_overnight": True,
                },
                {
                    "departure_airport": {
                        "id": "LIS",
                        "date": "2024-12-10",
                        "time": "11:50",
                    },
                    "arrival_airport": {
                        "id": "MAD",
                        "date": "2024-12-10",
                        "time": "14:05",
                    },
                    "duration": 75,
                    "airplane": "Airbus A321neo",
                    "airline": "Tap Air Portugal",
                    "flight_number": "TP 1014",
                },
            ],
            "total_duration": 605,
            "price": 290,
        }
    ],
}

FLIGHTS = {"serpapi": SERPAPI_FLIGHTS, "searchapi": SEARCHAPI_FLIGHTS}


def answer(
    provider: str,
    *,
    status: str = "Success",
    currency: str | None = "keep",
    lists: str = "best",
    error: str | None = None,
) -> dict[str, Any]:
    """A copy of ``provider``'s recorded answer, changed.

    ``currency=None`` drops the echo. ``lists``: the flight in ``best`` or in
    ``other`` flights, both lists ``absent`` or both ``empty``.
    """
    data = copy.deepcopy(FLIGHTS[provider])
    flights = data.pop("best_flights")
    data["search_metadata"]["status"] = status
    if currency is None:
        del data["search_parameters"]["currency"]
    elif currency != "keep":
        data["search_parameters"]["currency"] = currency
    if lists in ("best", "other"):
        data[f"{lists}_flights"] = flights
    elif lists == "empty":
        data["best_flights"] = data["other_flights"] = []
    if error is not None:
        data["error"] = error
    return data
