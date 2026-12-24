"""Offline stand-ins for the paid fallback providers SerpApi and SearchApi.

``FakeHttp`` replaces ``urllib.request.urlopen`` and answers each request by
the host it goes to, so one fake serves both providers' searches and
account endpoints; ``assert_no_secret`` checks a text for the key and the
request URLs. The recorded answers are cut down from the providers'
documentation: SerpApi's first best flight of
https://serpapi.com/google-flights-api (its first two legs), SearchApi's of
https://www.searchapi.io/docs/google-flights-api, each in the envelope
``search_metadata``, ``search_parameters``, ``best_flights``.

``Paid`` stands in for a provider's whole transport; ``paid_config`` is the part
of the config file that switches the providers on.
"""

from __future__ import annotations

import copy
import io
import json
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from email.message import Message
from pathlib import Path
from typing import Any, Self
from urllib.parse import parse_qs, urlsplit

from airport_factory import airport
from fake_flights import flight_leg, flight_option
from search_inputs import KARLSRUHE

from flight_search.config import BUILT_IN_REGIONS, EUROPE, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.fallbacks import FallbackProvider, Fallbacks
from flight_search.roundtrip import RoundtripQuery
from flight_search.settings_file import ProviderSettings
from flight_search.store import Provider
from flight_search.web import create_app

KEY = "sk-test-secret"
OTHER_KEY = "sa-test-secret"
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

    def hosts(self) -> list[str]:
        """The host of each request, in order."""
        return [urlsplit(r.full_url).hostname or "" for r in self.requests]

    @property
    def params(self) -> dict[str, str]:
        """The query parameters of the one request."""
        (request,) = self.requests
        return {
            name: values[-1]
            for name, values in parse_qs(urlsplit(request.full_url).query).items()
        }


def assert_no_secret(text: str, http: FakeHttp, *, hosts: bool = False) -> None:
    """``text`` names no key and no request URL; with ``hosts`` no provider
    host either."""
    assert KEY not in text
    assert OTHER_KEY not in text
    for request in http.requests:
        assert request.full_url not in text
        query = urlsplit(request.full_url).query
        assert not query or query not in text
    if hosts:
        assert SERPAPI_HOST not in text
        assert "searchapi.io" not in text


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


# --- The paid transports ------------------------------------------------------

# The price tells which provider a row came from.
PAID_PRICE = {"serpapi": 70.0, "searchapi": 75.0}


class Paid:
    """A paid provider's transport; records each call and answers ``answer``.

    ``answer`` is ``"rows"`` (per destination two flights from the first
    origin, at 08:00 for the provider's price and at 19:00 for one more),
    ``"empty"``, or an exception to raise. ``on_call`` runs inside the call,
    before the answer. ``make_transport`` stands in for the client's: it
    records the key and returns this transport.
    """

    def __init__(self, name: Provider = "serpapi", answer="rows", on_call=None):
        self.name = name
        self.answer = answer
        self.on_call = on_call
        self.keys: list[str] = []
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...], date, object]] = []
        self._lock = threading.Lock()

    def make_transport(self, api_key, _stops) -> Paid:
        self.keys.append(api_key)
        return self

    def __call__(self, origins, destinations, day, restrictions, settings):
        with self._lock:
            self.calls.append((tuple(origins), tuple(destinations), day, restrictions))
        if self.on_call:
            self.on_call()
        if isinstance(self.answer, BaseException):
            raise self.answer
        if self.answer == "empty":
            return []
        price = PAID_PRICE[self.name]
        return [
            flight_option(
                [flight_leg(origins[0], code, datetime.combine(day, time(hour)))],
                price + more,
            )
            for code in destinations
            for hour, more in ((8, 0), (19, 1))
        ]

    @property
    def airports(self) -> list[str]:
        """The trip side of each call (the side that is not FRA or STR)."""
        home = {"FRA", "STR"}
        return sorted(
            next(code for code in (*destinations, *origins) if code not in home)
            for origins, destinations, _day, _restrictions in self.calls
        )


# --- The free account endpoints ---------------------------------------------
# SerpApi's ``account.json`` echoes the API key in plain text; SearchApi's
# ``/api/v1/me`` keeps the balance under ``account``.


def serpapi_account(api_key: str, left: int) -> dict[str, Any]:
    """SerpApi's ``account.json`` with ``left`` searches left in total.

    ``plan_searches_left`` and ``extra_credits`` add up to ``left`` without
    either being ``left``, so a client reading the wrong field shows it.
    """
    return {
        "api_key": api_key,
        "plan_searches_left": left - 3,
        "extra_credits": 3,
        "total_searches_left": left,
    }


def searchapi_me(remaining: int) -> dict[str, Any]:
    """SearchApi's ``/api/v1/me`` with ``remaining`` searches left in total."""
    return {
        "account": {
            "monthly_allowance": 100,
            "remaining_credits": 5,
            "remaining_searches": remaining,
        }
    }


# --- The config file of the paid providers -------------------------------------


def paid_config(**tables: str) -> str:
    """The provider tables of ``config.toml``, each with its key.

    ``tables`` maps a provider to the further lines of its table; a provider
    left out has no table and so no key.
    """
    keys = {"serpapi": KEY, "searchapi": OTHER_KEY}
    return "".join(
        f'[{name}]\napi_key = "{keys[name]}"\n{lines}\n'
        for name, lines in tables.items()
    )


def chain(*transports: Paid, max_requests: int = 10) -> Fallbacks:
    """The fallbacks of ``transports`` in their order, each with ``max_requests``."""
    return Fallbacks(
        providers=tuple(
            FallbackProvider(name=paid.name, transport=paid, max_requests=max_requests)
            for paid in transports
        )
    )


def paid_client(cache_dir: Path, providers: dict[str, ProviderSettings], **options):
    """A Flask test client of the browser server with ``providers``.

    It knows FRA, LIS (Lisbon) and PMI (Palma) and searches from FRA on the
    Friday two weeks ahead; ``options`` go to ``create_app``.
    """
    start = date.today() + timedelta(days=14)
    start += timedelta(days=(4 - start.weekday()) % 7)
    airports = (
        airport("FRA", municipality="Frankfurt"),
        airport("LIS", "PT", municipality="Lisbon"),
        airport("PMI", "ES", municipality="Palma"),
    )
    defaults = RoundtripQuery(
        start=start.isoformat(),
        end=start.isoformat(),
        depart_days=("fri",),
        return_days=("sun",),
        min_nights=2,
        max_nights=2,
        origins=("FRA",),
        destination=DestinationChoice(regions={"europe": EUROPE}),
        center=KARLSRUHE,
        settings=SearchSettings(currency="EUR"),
        max_requests=10,
        per_city=1,
        concurrency=1,
    )
    return create_app(
        defaults,
        known_regions=BUILT_IN_REGIONS,
        airport_loader=lambda *, include_small: airports,
        cache_dir=cache_dir,
        providers=providers,
        **options,
    ).test_client()
