"""The web job and endpoints of the market comparison."""

from __future__ import annotations

from datetime import UTC, datetime
from time import monotonic, sleep

import pytest
from fake_flights import fake_detail_results, use_provider
from test_web import start_search, wait_for_final_state
from test_web_deep_search import browser_client

from flight_search import market_compare, web
from flight_search.booking_browser import BookingPageObservation, BrowserBooking
from flight_search.fli_api import VendorOffer
from flight_search.markets import Market

MARKET_DE = Market("DE", "Germany")
MARKET_US = Market("US", "United States")


class FakeBookingBrowser:
    def __init__(self, settings, **kwargs):
        self.settings = settings

    def booking(self):
        """A full confirmation: one parsed page whose only offer was chosen."""
        page = BookingPageObservation(
            page_no=1,
            finished_at=datetime.now(UTC),
            outcome="parsed",
            offers=(VendorOffer("Test OTA", 80.0, "EUR", False),),
            error=None,
        )
        return BrowserBooking(
            "full",
            price=80.0,
            currency="EUR",
            vendor="Test OTA",
            airline_direct=False,
            pages=(page,),
            chosen=(1, 0),
        )

    def price_many(self, items, *, cancel, progress):
        bookings = []
        for item in items:
            booking = self.booking()
            bookings.append(booking)
            progress(item, booking)
        return bookings


def client_for(monkeypatch):
    client, _ = browser_client()
    use_provider(monkeypatch, fake_detail_results)
    monkeypatch.setattr(market_compare, "load_markets", lambda: (MARKET_DE, MARKET_US))
    monkeypatch.setattr(market_compare, "BookingBrowser", FakeBookingBrowser)
    return client


def wait_for_comparison(client, path, status):
    deadline = monotonic() + 5
    last = None
    while monotonic() < deadline:
        state = client.get(path).get_json()
        comparison = state.get("comparison")
        if comparison:
            last = comparison
            if comparison["status"] == status:
                return comparison
        sleep(0.01)
    raise AssertionError(f"comparison did not reach {status}; last state was {last!r}")


def test_estimate_and_start_rank_vendor_prices(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    state = wait_for_final_state(client, path)
    assert state["result"]["adults"] == 1
    pair = state["result"]["pairs"][0]

    estimate = client.get(
        f"{path}/market-comparison?kind=pair&row={pair['id']}"
    ).get_json()
    assert estimate["markets"] == 2
    assert estimate["target"]["adults"] == 1
    assert estimate["vendor_requests"] == 4
    assert estimate["vendor_requests_max"] == 8
    assert estimate["over_limit"] is True  # this client's max_requests is 1
    assert estimate["passes"] == 1

    response = client.post(
        f"{path}/market-comparison", json={"kind": "pair", "row": pair["id"]}
    )
    assert response.status_code == 202, response.get_json()
    comparison = wait_for_comparison(client, path, "done")

    assert comparison["winner"] in {"DE", "US"}
    assert comparison["phase"] == "done"
    assert all(market["confirmed_total"] == 160.0 for market in comparison["markets"])


def test_a_comparison_prices_the_chosen_adult_count(monkeypatch):
    seen = []

    class RecordingBookingBrowser(FakeBookingBrowser):
        def __init__(self, settings, **kwargs):
            super().__init__(settings, **kwargs)
            seen.append(settings.adults)

    client = client_for(monkeypatch)
    monkeypatch.setattr(market_compare, "BookingBrowser", RecordingBookingBrowser)
    path = start_search(client, mode="roundtrip")
    pair = wait_for_final_state(client, path)["result"]["pairs"][0]

    estimate = client.get(
        f"{path}/market-comparison?kind=pair&row={pair['id']}&adults=2"
    ).get_json()
    assert estimate["target"]["adults"] == 2

    response = client.post(
        f"{path}/market-comparison",
        json={"kind": "pair", "row": pair["id"], "adults": 2},
    )
    assert response.status_code == 202, response.get_json()
    assert response.get_json()["target"]["adults"] == 2

    comparison = wait_for_comparison(client, path, "done")
    assert comparison["target"]["adults"] == 2
    assert seen == [2]


@pytest.mark.parametrize(
    "value", ["0", "10", "1.5", "two", "", "²", True, False, 1.5, 10]
)
def test_adults_field_rejects_values_outside_whole_ascii_1_to_9(value):
    with pytest.raises(ValueError, match="adults must be a whole number from 1 to 9."):
        web._adults_field(value, 1)  # noqa: SLF001 - calls web._adults_field


@pytest.mark.parametrize(("value", "expected"), [("1", 1), ("9", 9), (2, 2), (None, 3)])
def test_adults_field_accepts_whole_ascii_1_to_9(value, expected):
    assert web._adults_field(value, 3) == expected  # noqa: SLF001 - calls web._adults_field


def test_invalid_adults_are_400(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    wait_for_final_state(client, path)

    response = client.get(
        f"{path}/market-comparison",
        query_string={"kind": "pair", "row": "missing", "adults": "0"},
    )

    assert response.status_code == 400
    assert response.get_json() == {
        "error": "adults must be a whole number from 1 to 9."
    }


def test_thorough_estimate_doubles_pages_and_passes(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    pair = wait_for_final_state(client, path)["result"]["pairs"][0]

    normal = client.get(
        f"{path}/market-comparison?kind=pair&row={pair['id']}"
    ).get_json()
    thorough = client.get(
        f"{path}/market-comparison?kind=pair&row={pair['id']}&thorough=1"
    ).get_json()

    assert thorough["vendor_requests"] == normal["vendor_requests"] * 2
    assert thorough["passes"] == 2
    assert thorough["estimated_seconds"] > normal["estimated_seconds"]


def test_unknown_market_row_is_404(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    wait_for_final_state(client, path)
    response = client.get(f"{path}/market-comparison?kind=pair&row=missing")
    assert response.status_code == 404


def start_comparison(client, path, pair):
    response = client.post(
        f"{path}/market-comparison", json={"kind": "pair", "row": pair["id"]}
    )
    assert response.status_code == 202, response.get_json()
    return response.get_json()


def test_a_second_comparison_is_409_across_search_runs(monkeypatch):
    from threading import Event

    from flight_search import fli_api

    client = client_for(monkeypatch)
    first_path = start_search(client, mode="roundtrip")
    first_pair = wait_for_final_state(client, first_path)["result"]["pairs"][0]
    second_path = start_search(client, mode="roundtrip")
    second_pair = wait_for_final_state(client, second_path)["result"]["pairs"][0]
    blocked, release = Event(), Event()

    def blocking_transport(*args, **kwargs):
        blocked.set()
        assert release.wait(5)
        return fake_detail_results(*args, **kwargs)

    monkeypatch.setattr(fli_api, "detail_results", blocking_transport)
    start_comparison(client, first_path, first_pair)
    try:
        assert blocked.wait(5)
        duplicate = client.post(
            f"{second_path}/market-comparison",
            json={"kind": "pair", "row": second_pair["id"]},
        )
        assert duplicate.status_code == 409
    finally:
        release.set()
    wait_for_comparison(client, first_path, "done")


@pytest.mark.parametrize("route", ["market-comparison", "market-comparison/cancel"])
def test_foreign_origin_is_403(monkeypatch, route):
    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    wait_for_final_state(client, path)
    response = client.post(
        f"{path}/{route}",
        headers={"Origin": "https://example.org"},
        json={"kind": "oneway", "row": "missing"},
    )
    assert response.status_code == 403


def test_invalid_kind_and_body_are_400(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    wait_for_final_state(client, path)

    assert client.get(f"{path}/market-comparison?kind=bogus&row=x").status_code == 400
    assert client.post(f"{path}/market-comparison", json={}).status_code == 400
    assert (
        client.post(
            f"{path}/market-comparison", json={"kind": "bogus", "row": "x"}
        ).status_code
        == 400
    )


def test_cancel_without_a_running_comparison_is_409(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    wait_for_final_state(client, path)
    response = client.post(f"{path}/market-comparison/cancel")
    assert response.status_code == 409
    assert response.get_json()["error"]


def test_cancel_stops_a_running_comparison(monkeypatch):
    from threading import Event

    from flight_search import fli_api

    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    pair = wait_for_final_state(client, path)["result"]["pairs"][0]
    blocked, release = Event(), Event()

    def blocking_transport(*args, **kwargs):
        blocked.set()
        assert release.wait(5)
        return fake_detail_results(*args, **kwargs)

    monkeypatch.setattr(fli_api, "detail_results", blocking_transport)
    start_comparison(client, path, pair)
    try:
        assert blocked.wait(5)
        cancelled = client.post(f"{path}/market-comparison/cancel")
        assert cancelled.status_code == 202
    finally:
        release.set()

    comparison = wait_for_comparison(client, path, "cancelled")
    assert comparison["status"] == "cancelled"


def test_cancel_stops_the_vendor_phase(monkeypatch):
    from threading import Event

    started, release = Event(), Event()
    priced = []

    class CancellingBookingBrowser(FakeBookingBrowser):
        def price_many(self, items, *, cancel, progress):
            started.set()
            assert release.wait(5)
            for item in items:
                if cancel.is_set():
                    break
                priced.append(item)
            return []

    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    pair = wait_for_final_state(client, path)["result"]["pairs"][0]
    monkeypatch.setattr(market_compare, "BookingBrowser", CancellingBookingBrowser)

    start_comparison(client, path, pair)
    try:
        assert started.wait(5)
        assert client.post(f"{path}/market-comparison/cancel").status_code == 202
    finally:
        release.set()

    assert wait_for_comparison(client, path, "cancelled")["status"] == "cancelled"
    assert priced == []


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "pair", "row": ["x"]},
        {"kind": "combination", "outbound": ["x"], "return": "y"},
        {"kind": "combination", "outbound": "x", "return": {"y": 1}},
    ],
    ids=["row-list", "outbound-list", "return-object"],
)
def test_non_string_target_fields_are_400(monkeypatch, fields):
    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    wait_for_final_state(client, path)

    response = client.post(f"{path}/market-comparison", json=fields)

    assert response.status_code == 400


class FailingBookingBrowser(FakeBookingBrowser):
    def price_many(self, items, *, cancel, progress):
        raise RuntimeError("fake browser crashed")


def test_vendor_failure_ends_done_with_a_winner_and_a_warning(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    pair = wait_for_final_state(client, path)["result"]["pairs"][0]
    monkeypatch.setattr(market_compare, "BookingBrowser", FailingBookingBrowser)

    start_comparison(client, path, pair)
    comparison = wait_for_comparison(client, path, "done")

    assert comparison["winner"] in {"DE", "US"}
    assert comparison["vendor_error"] == "RuntimeError: fake browser crashed"
    assert all(market["confirmed_total"] is None for market in comparison["markets"])


def test_one_failed_market_still_finishes_done(monkeypatch):
    from flight_search import fli_api

    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    pair = wait_for_final_state(client, path)["result"]["pairs"][0]

    def one_market_fails(*args, **kwargs):
        if args[4].country == "US":
            raise RuntimeError("market unavailable")
        return fake_detail_results(*args, **kwargs)

    monkeypatch.setattr(fli_api, "detail_results", one_market_fails)
    start_comparison(client, path, pair)
    comparison = wait_for_comparison(client, path, "done")

    assert comparison["error"] is None
    assert {market["status"] for market in comparison["markets"]} == {
        "priced",
        "failed",
    }


def test_all_markets_failing_ends_as_error(monkeypatch):
    from flight_search import fli_api

    client = client_for(monkeypatch)
    path = start_search(client, mode="roundtrip")
    pair = wait_for_final_state(client, path)["result"]["pairs"][0]

    def failing_transport(*args, **kwargs):
        raise RuntimeError("market unavailable")

    monkeypatch.setattr(fli_api, "detail_results", failing_transport)
    start_comparison(client, path, pair)
    comparison = wait_for_comparison(client, path, "error")

    assert {market["status"] for market in comparison["markets"]} == {"failed"}
    assert comparison["error"]
