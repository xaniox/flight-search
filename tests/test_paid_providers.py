"""The paid fallback clients for SerpApi and SearchApi (ADR 0019: the client
is the stable interface that sees request, mapping and failures).

Each client module makes a ``LegTransport`` from an API key and the stop
reading (``make_transport(api_key, fli_api.max_stop_count)``) and asks its
provider over ``urllib.request.urlopen``, which every test here replaces with
``fake_paid.FakeHttp``: no test reaches a provider. Per provider the tests
hold the request and the mapping of its legs; what both share
(``paid_api``: language, stops check, currency, empty against failure) is
held once, through SerpApi.
"""

from __future__ import annotations

import importlib
import io
import logging
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import date
from email.message import Message
from http.client import IncompleteRead
from typing import Any

import pytest
from fake_paid import HOST, KEY, PROVIDERS, FakeHttp, answer, assert_no_secret

from flight_search import fli_api
from flight_search.combine import FlightOption, LegInfo
from flight_search.config import SearchSettings
from flight_search.transport import ProviderError
from flight_search.windows import HourBounds


@pytest.fixture
def http(monkeypatch) -> FakeHttp:
    fake = FakeHttp()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return fake


def _ask(
    provider: str,
    http: FakeHttp,
    outcome: Any,
    settings: SearchSettings | None = None,
    restrictions: HourBounds | None = None,
) -> list[FlightOption]:
    http.outcomes[HOST[provider]] = outcome
    client = importlib.import_module(f"flight_search.{provider}_api")
    transport = client.make_transport(KEY, fli_api.max_stop_count)
    return transport(
        ("FRA", "STR"),
        ("LIS",),
        date(2027, 3, 5),
        restrictions,
        settings or SearchSettings(currency="USD"),
    )


# --- Request ------------------------------------------------------------------


@pytest.mark.parametrize("provider", PROVIDERS)
def test_the_request_asks_one_way_for_all_origins_one_destination_and_the_settings(
    provider, http, caplog
):
    caplog.set_level(logging.DEBUG)
    _ask(
        provider,
        http,
        answer(provider, currency="EUR"),
        SearchSettings(adults=2, currency="EUR", country="DE", language="de-DE"),
        HourBounds(earliest_departure=6, latest_departure=12),
    )

    params = http.params
    assert params["engine"] == "google_flights"
    if provider == "serpapi":
        assert params["type"] == "2"
    else:
        assert params["flight_type"] == "one_way"
    assert params["departure_id"] == "FRA,STR"
    assert params["arrival_id"] == "LIS"
    assert params["outbound_date"] == "2027-03-05"
    assert "return_date" not in params
    assert params["adults"] == "2"
    assert params["currency"] == "EUR"
    assert params["gl"] == "de"
    assert params["hl"] == "de"
    # The window is never sent: paid entries are stored without one.
    assert "outbound_times" not in params
    assert http.timeouts == [30]
    assert_no_secret(caplog.text, http)


def test_without_country_and_language_gl_and_hl_are_left_out(http):
    _ask(
        "serpapi",
        http,
        answer("serpapi"),
        SearchSettings(currency="USD", country=None, language=None),
    )
    assert "gl" not in http.params
    assert "hl" not in http.params


@pytest.mark.parametrize(
    ("provider", "cabin", "max_stops", "travel_class", "stops"),
    [
        ("serpapi", "ECONOMY", "ANY", "1", "0"),
        ("serpapi", "PREMIUM_ECONOMY", "NON_STOP", "2", "1"),
        ("serpapi", "BUSINESS", "ONE_STOP", "3", "2"),
        ("serpapi", "FIRST", "TWO_PLUS_STOPS", "4", "3"),
        ("serpapi", "ECONOMY", "3", "1", "3"),
        ("serpapi", "ECONOMY", "-1", "1", "0"),
        ("searchapi", "ECONOMY", "ANY", "economy", "any"),
        ("searchapi", "PREMIUM_ECONOMY", "0", "premium_economy", "nonstop"),
        ("searchapi", "BUSINESS", "1", "business", "one_stop_or_fewer"),
        ("searchapi", "FIRST", "2", "first_class", "two_stops_or_fewer"),
        ("searchapi", "ECONOMY", "3", "economy", "two_stops_or_fewer"),
        ("searchapi", "ECONOMY", "nonstop", "economy", "nonstop"),
    ],
)
def test_cabin_and_stops_become_the_providers_values(
    provider, cabin, max_stops, travel_class, stops, http
):
    _ask(
        provider,
        http,
        answer(provider),
        SearchSettings(cabin=cabin, max_stops=max_stops, currency="USD"),
    )
    assert http.params["travel_class"] == travel_class
    assert http.params["stops"] == stops


def test_a_stops_value_fli_rejects_is_a_provider_error_without_a_request(http):
    with pytest.raises(ProviderError, match="max_stops"):
        _ask(
            "serpapi",
            http,
            answer("serpapi"),
            SearchSettings(max_stops="2+", currency="USD"),
        )
    assert http.requests == []


@pytest.mark.parametrize("provider", PROVIDERS)
def test_the_key_goes_in_the_query_for_serpapi_and_in_a_bearer_header_for_searchapi(
    provider, http
):
    _ask(provider, http, answer(provider))
    (request,) = http.requests
    if provider == "serpapi":
        assert http.params["api_key"] == KEY
    else:
        assert request.get_header("Authorization") == f"Bearer {KEY}"
        assert KEY not in request.full_url


# --- Answer -------------------------------------------------------------------

EXPECTED = {
    "serpapi": FlightOption(
        price=2512.0,
        currency="USD",
        departure="2023-10-03T15:10:00",
        arrival="2023-10-03T15:10:00",
        stops=1,
        duration=900,
        legs=(
            LegInfo(
                airline="NH",
                airline_name="ANA",
                flight_number="962",
                origin="PEK",
                destination="HND",
                departure="2023-10-03T15:10:00",
                arrival="2023-10-03T19:35:00",
                duration=205,
                aircraft="Boeing 787",
            ),
            LegInfo(
                airline="NH",
                airline_name="ANA",
                flight_number="126",
                origin="HND",
                destination="LAX",
                departure="2023-10-03T21:05:00",
                arrival="2023-10-03T15:10:00",
                duration=605,
                aircraft="Boeing 787",
                overnight=True,
            ),
        ),
    ),
    "searchapi": FlightOption(
        price=290.0,
        currency="USD",
        departure="2024-12-09T22:00:00",
        arrival="2024-12-10T14:05:00",
        stops=1,
        duration=605,
        legs=(
            LegInfo(
                airline="TP",
                airline_name="Tap Air Portugal",
                flight_number="210",
                origin="JFK",
                destination="LIS",
                departure="2024-12-09T22:00:00",
                arrival="2024-12-10T09:55:00",
                duration=415,
                aircraft="Airbus A330-900neo",
                overnight=True,
            ),
            LegInfo(
                airline="TP",
                airline_name="Tap Air Portugal",
                flight_number="1014",
                origin="LIS",
                destination="MAD",
                departure="2024-12-10T11:50:00",
                arrival="2024-12-10T14:05:00",
                duration=75,
                aircraft="Airbus A321neo",
            ),
        ),
    ),
}


@pytest.mark.parametrize(
    ("provider", "lists", "number", "split"),
    [
        ("serpapi", "best", None, None),
        ("searchapi", "best", None, None),
        ("serpapi", "other", None, None),
        # A carrier code is split off with or without a space.
        ("serpapi", "best", "LH12", ("LH", "12")),
        ("serpapi", "best", "4U 1234", ("4U", "1234")),
        # A flight number without a carrier code stays whole, carrier empty.
        ("serpapi", "best", "lh 12", ("", "lh 12")),
        ("serpapi", "best", "534", ("", "534")),
    ],
)
def test_best_and_other_flights_become_flight_options(
    provider, lists, number, split, http
):
    data = answer(provider, lists=lists)
    expected = EXPECTED[provider]
    if number is not None:
        data[f"{lists}_flights"][0]["flights"][0]["flight_number"] = number
        airline, flight_number = split
        first = replace(
            expected.legs[0],
            airline=airline,
            operating_airline=airline,
            flight_number=flight_number,
        )
        expected = replace(expected, legs=(first, *expected.legs[1:]))
    options = _ask(provider, http, data)
    assert options == [expected]
    # The providers report no operating carrier.
    assert not any(leg.operating_airline_reported for leg in options[0].legs)


# --- The envelope both providers share -----------------------------------------


def test_an_answer_in_another_currency_is_a_provider_error(http, caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ProviderError) as raised:
        _ask(
            "serpapi",
            http,
            answer("serpapi", currency="USD"),
            SearchSettings(currency="EUR"),
        )
    assert raised.value.kind == "currency"
    assert_no_secret(str(raised.value) + caplog.text, http)


def test_without_a_currency_echo_the_prices_are_in_the_requested_currency(http):
    options = _ask(
        "serpapi",
        http,
        answer("serpapi", currency=None),
        SearchSettings(currency="EUR"),
    )
    assert http.params["currency"] == "EUR"
    assert [(option.price, option.currency) for option in options] == [
        (EXPECTED["serpapi"].price, "EUR")
    ]


@pytest.mark.parametrize(
    "error", [None, "Google Flights hasn't returned any results for this query."]
)
@pytest.mark.parametrize("lists", ["absent", "empty"])
def test_success_without_flights_is_an_empty_answer(error, lists, http):
    data = answer("serpapi", lists=lists, error=error)
    assert _ask("serpapi", http, data) == []


class _CutBody(io.RawIOBase):
    """A body whose connection drops while it is read."""

    def readable(self) -> bool:
        return True

    def readinto(self, _buffer) -> int:
        raise IncompleteRead(b"")


# Each failure of the shared envelope (``paid_api``) and the kind of its
# ``ProviderError``.
FAILURES = {
    "http-401": ((401, {"error": f"Invalid API key {KEY}."}), "HTTPError"),
    "status-error": (
        answer(
            "serpapi",
            status="Error",
            lists="absent",
            error="We couldn't get valid results for this search.",
        ),
        "status",
    ),
    "broken-json": (b"<html>Bad gateway</html>", "json"),
    "json-array": (b"[]", "json"),
    "timeout": (TimeoutError("timed out"), "timeout"),
    "connect-timeout": (urllib.error.URLError(TimeoutError("timed out")), "timeout"),
    "network": (
        urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")),
        "network",
    ),
    "cut-answer": (IncompleteRead(b'{"search'), "network"),
    "cut-error-answer": (
        urllib.error.HTTPError(
            "https://provider.invalid/",
            502,
            "Error",
            Message(),
            io.BufferedReader(_CutBody()),
        ),
        "HTTPError",
    ),
}


# Every failure once through SerpApi, whose key is in the URL; SearchApi
# shows that its key is struck from the provider's error text too.
@pytest.mark.parametrize(
    ("provider", "failure"),
    [*(("serpapi", failure) for failure in FAILURES), ("searchapi", "http-401")],
)
def test_a_failure_is_a_provider_error_naming_neither_key_nor_url(
    provider, failure, http, caplog
):
    caplog.set_level(logging.DEBUG)
    outcome, kind = FAILURES[failure]
    with pytest.raises(ProviderError) as raised:
        _ask(provider, http, outcome)
    assert http.requests
    assert raised.value.kind == kind
    assert_no_secret(str(raised.value) + caplog.text, http)
