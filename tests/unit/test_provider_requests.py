"""What Google, SerpApi and SearchApi answer, and what the paid ones are asked.

A unit test, because the answers have many forms that a whole search would show
one by one at high cost: the providers' rows, prices without a currency or a
flight, and failures. The Google side enters at ``fli_api`` with rows as fli
returns them, a paid provider at its ``make_transport`` over
``fake_paid.FakeHttp``, so no test reaches a provider (ADR 0018). What Google is
asked is guarded in ``test_google_requests``.
"""

from __future__ import annotations

import importlib
import logging
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import date, datetime, timedelta
from http.client import IncompleteRead
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from fake_paid import HOST, KEY, PROVIDERS, FakeHttp, answer, assert_no_secret
from google_rows import (
    CLICK_URL,
    booking_answer,
    booking_row,
    carrier,
    provider_leg,
    provider_result,
    provider_row,
)
from search_inputs import next_friday

from flight_search import fli_api
from flight_search.combine import FlightOption, LegInfo
from flight_search.config import SearchSettings
from flight_search.transport import ProviderError
from flight_search.windows import HourBounds

# --- Google --------------------------------------------------------------------

MORNING, NOON = datetime(2027, 11, 13, 8), datetime(2027, 11, 13, 12)
AEGEAN = ("A3", "Aegean")


@pytest.mark.parametrize(
    ("seller", "reported", "operator"),
    [
        (AEGEAN, {"operating_airline": carrier("GQ", "Sky Express")}, "GQ"),
        # fli puts an underscore before a code that starts with a digit.
        (("_3U", "Sichuan"), {"operating_airline": carrier("_3U", "Sichuan")}, "3U"),
        (AEGEAN, {"operating_airline": None}, None),
        (AEGEAN, {}, None),
    ],
    ids=["reported", "code-with-underscore", "none", "missing"],
)
def test_every_leg_records_its_own_operator_or_its_seller(seller, reported, operator):
    """The airline filter checks the operator of every leg (docs/behaviour.md,
    Airline filter)."""
    first = provider_leg(
        *("MUC", "ATH", MORNING, AEGEAN),
        operating_airline=carrier("OA", "Olympic Air"),
    )
    second = provider_leg("ATH", "LCA", NOON, seller, **reported)

    (option,) = fli_api.options_from_results([provider_result(first, second)], "EUR")

    assert option.legs[0].operating_airline == "OA"
    leg = option.legs[1]
    code = seller[0].removeprefix("_")
    assert leg.airline == code
    assert leg.operating_airline == (operator or code)
    assert leg.operating_airline_reported is (operator is not None)


def test_only_a_priced_flight_becomes_an_option_and_keeps_its_self_transfer():
    flight = provider_row("SXB", "BCN", MORNING, price=88.0)
    own_risk = provider_result(*flight.legs, price=60.0, self_transfer=True)
    unpriced = provider_row("SXB", "BCN", MORNING, price=None)

    options = fli_api.options_from_results(
        [unpriced, flight, own_risk, (flight, flight)], "EUR"
    )

    assert [
        (option.origin, option.destination, option.price, option.self_transfer)
        for option in options
    ] == [("SXB", "BCN", 88.0, False), ("SXB", "BCN", 60.0, True)]


@pytest.mark.parametrize(
    ("failure", "status_code"),
    [
        (fli_api.SearchHTTPError("Rate limited", status_code=429), 429),
        (fli_api.SearchClientError("no payload"), None),
    ],
    ids=["http", "other"],
)
def test_a_failure_of_fli_leaves_as_provider_error(monkeypatch, failure, status_code):
    """No error of fli leaves the adapter (ADR 0018)."""
    client = SimpleNamespace(search=Mock(side_effect=failure))
    monkeypatch.setattr(fli_api, "SearchFlights", lambda: client)
    # fli rejects a day in the past.
    out = next_friday()
    back = out + timedelta(days=2)

    for ask in (
        lambda: fli_api.fetch_leg(("FRA",), ("BCN",), out, None, SearchSettings()),
        lambda: fli_api.roundtrip_price(["FRA"], ["BCN"], out, back, SearchSettings()),
    ):
        with pytest.raises(ProviderError) as caught:
            ask()
        assert caught.value.status_code == status_code
        assert caught.value.kind == type(failure).__name__


def test_a_flight_without_a_currency_is_priced_in_the_requested_one(monkeypatch):
    """Google converts to the currency asked for; a price under another name
    would be shown and compared wrongly."""
    row = provider_row("FRA", "BCN", MORNING)
    row.currency = None
    client = SimpleNamespace(search=Mock(return_value=[row]))
    monkeypatch.setattr(fli_api, "SearchFlights", lambda: client)

    (option,) = fli_api.detail_results(
        ["FRA"], ["BCN"], next_friday(), None, SearchSettings(currency="CHF")
    )

    assert option.currency == "CHF"


def test_a_booking_answer_gives_its_priced_vendor_offers():
    """The market comparison ranks these totals and sends the user to the vendor
    with these form fields (docs/behaviour.md, Market comparison). A row without
    a price or a vendor shifts nothing to the offers behind it."""
    nameless = booking_row("NONE", "None", 90.0, original=("USD", 99))
    nameless[1] = []
    body = booking_answer(
        booking_row(
            *("UNPRICED", "Unpriced", None),
            original=("GBP", 1),
            click=[CLICK_URL, [["u", "unpriced"]]],
        ),
        nameless,
        booking_row(
            *("OPODO", "Opodo", 134.0),
            fare="Basic",
            original=("GBP", 112),
            click=[CLICK_URL, [["u", "basic+/="], ["v", "1"]]],
        ),
        booking_row(
            *("OPODO", "Opodo", 180.0),
            fare="Flex",
            original=("GBP", 150.5),
            click=[CLICK_URL, [["u", "flex"], ["v", "1"]]],
        ),
        booking_row("LH", "Lufthansa", 150.5, direct=True),
    )

    offers = fli_api.parse_booking_offers([body])

    def opodo(price, fare, amount, u):
        return fli_api.VendorOffer(
            vendor="Opodo",
            price=price,
            currency="EUR",
            airline_direct=False,
            fare_name=fare,
            original=fli_api.Money(amount=amount, currency="GBP"),
            click=fli_api.VendorClick(url=CLICK_URL, fields=(("u", u), ("v", "1"))),
        )

    assert offers == [
        opodo(134.0, "Basic", 112.0, "basic+/="),
        opodo(180.0, "Flex", 150.5, "flex"),
        # Without an original amount the vendor charges the shown one.
        fli_api.VendorOffer(
            vendor="Lufthansa",
            price=150.5,
            currency="EUR",
            airline_direct=True,
            original=None,
            click=None,
        ),
    ]


@pytest.mark.parametrize(
    ("url", "accepted"),
    [
        (CLICK_URL, True),
        ("https://www.google.com.example.test/travel/clk/f", False),
    ],
    ids=["google", "foreign-host"],
)
def test_only_the_vendor_click_of_google_becomes_an_address_to_post_to(url, accepted):
    """The browser sends a form there on a click of the user. The offer itself
    stays, as its price is still right."""
    row = booking_row("OPODO", "Opodo", 134.0, click=[url, [["u", "token"]]])

    [offer] = fli_api.parse_booking_offers(booking_answer(row))

    assert (offer.vendor, offer.price) == ("Opodo", 134.0)
    assert (offer.click.url if offer.click else None) == (url if accepted else None)


# --- The paid providers: the request ----------------------------------------------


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
    (request,) = http.requests
    if provider == "serpapi":
        assert params["type"] == "2"
        assert params["api_key"] == KEY
    else:
        assert params["flight_type"] == "one_way"
        assert request.get_header("Authorization") == f"Bearer {KEY}"
        assert KEY not in request.full_url
    expected = {
        "engine": "google_flights",
        "departure_id": "FRA,STR",
        "arrival_id": "LIS",
        "outbound_date": "2027-03-05",
        "adults": "2",
        "currency": "EUR",
        "gl": "de",
        "hl": "de",
    }
    assert {name: params.get(name) for name in expected} == expected
    assert "return_date" not in params
    # The window is never sent: paid entries are stored without one.
    assert "outbound_times" not in params
    assert http.timeouts == [30]
    assert_no_secret(caplog.text, http)


@pytest.mark.parametrize(
    ("provider", "cabin", "max_stops", "travel_class", "stops"),
    [
        ("serpapi", "ECONOMY", "ANY", "1", "0"),
        ("serpapi", "PREMIUM_ECONOMY", "NON_STOP", "2", "1"),
        ("serpapi", "BUSINESS", "ONE_STOP", "3", "2"),
        ("serpapi", "FIRST", "TWO_PLUS_STOPS", "4", "3"),
        ("searchapi", "ECONOMY", "ANY", "economy", "any"),
        ("searchapi", "PREMIUM_ECONOMY", "0", "premium_economy", "nonstop"),
        ("searchapi", "BUSINESS", "1", "business", "one_stop_or_fewer"),
        ("searchapi", "FIRST", "2", "first_class", "two_stops_or_fewer"),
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


# --- The paid providers: the answer -----------------------------------------------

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
        # A flight number without a carrier code stays whole, carrier empty.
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
    ("lists", "error"),
    [
        ("absent", "Google Flights hasn't returned any results for this query."),
        ("empty", None),
    ],
)
def test_success_without_flights_is_an_empty_answer(lists, error, http):
    data = answer("serpapi", lists=lists, error=error)
    assert _ask("serpapi", http, data) == []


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
    "timeout": (TimeoutError("timed out"), "timeout"),
    "connect-timeout": (urllib.error.URLError(TimeoutError("timed out")), "timeout"),
    "cut-answer": (IncompleteRead(b'{"search'), "network"),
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
