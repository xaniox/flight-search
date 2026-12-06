"""The web job and endpoints of the market comparison."""

from __future__ import annotations

from time import monotonic, sleep

from fake_flights import fake_detail_results, use_provider
from test_web import start_search, wait_for_final_state
from test_web_deep_search import browser_client

from flight_search import market_compare
from flight_search.booking_browser import BrowserBooking
from flight_search.markets import Market

MARKET_DE = Market("DE", "Germany")
MARKET_US = Market("US", "United States")


class FakeBookingBrowser:
    def __init__(self, settings, **kwargs):
        self.settings = settings

    def price_many(self, items, *, cancel, progress):
        bookings = []
        for item in items:
            booking = BrowserBooking(
                "full",
                price=80.0,
                currency="EUR",
                vendor="Test OTA",
                airline_direct=False,
            )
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
    while monotonic() < deadline:
        state = client.get(path).get_json()
        comparison = state.get("comparison")
        if comparison and comparison["status"] == status:
            return comparison
        sleep(0.01)
    raise AssertionError(f"comparison did not reach {status}")


def test_estimate_and_start_rank_vendor_prices(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, type="roundtrip")
    pair = wait_for_final_state(client, path)["result"]["pairs"][0]

    estimate = client.get(
        f"{path}/market-comparison?kind=pair&row={pair['id']}"
    ).get_json()
    assert estimate["markets"] == 2
    assert estimate["vendor_requests"] == 4
    assert estimate["passes"] == 1

    response = client.post(
        f"{path}/market-comparison", json={"kind": "pair", "row": pair["id"]}
    )
    assert response.status_code == 202, response.get_json()
    comparison = wait_for_comparison(client, path, "done")

    assert comparison["winner"] in {"DE", "US"}
    assert comparison["phase"] == "done"
    assert all(market["confirmed_total"] == 160.0 for market in comparison["markets"])


def test_thorough_estimate_doubles_pages_and_passes(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, type="roundtrip")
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
    path = start_search(client, type="roundtrip")
    wait_for_final_state(client, path)
    response = client.get(f"{path}/market-comparison?kind=pair&row=missing")
    assert response.status_code == 404


def start_comparison(client, path, pair):
    response = client.post(
        f"{path}/market-comparison", json={"kind": "pair", "row": pair["id"]}
    )
    assert response.status_code == 202, response.get_json()
    return response.get_json()


def test_a_second_comparison_is_409(monkeypatch):
    from threading import Event

    from flight_search import fli_api

    client = client_for(monkeypatch)
    path = start_search(client, type="roundtrip")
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
        duplicate = client.post(
            f"{path}/market-comparison", json={"kind": "pair", "row": pair["id"]}
        )
        assert duplicate.status_code == 409
    finally:
        release.set()
    wait_for_comparison(client, path, "done")


def test_foreign_origin_is_403(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, type="roundtrip")
    wait_for_final_state(client, path)
    response = client.post(
        f"{path}/market-comparison",
        headers={"Origin": "https://example.org"},
        json={"kind": "oneway", "row": "missing"},
    )
    assert response.status_code == 403


def test_invalid_kind_and_body_are_400(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, type="roundtrip")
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
    path = start_search(client, type="roundtrip")
    wait_for_final_state(client, path)
    response = client.post(f"{path}/market-comparison/cancel")
    assert response.status_code == 409
    assert response.get_json()["error"]


def test_cancel_stops_a_running_comparison(monkeypatch):
    from threading import Event

    from flight_search import fli_api

    client = client_for(monkeypatch)
    path = start_search(client, type="roundtrip")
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


class FailingBookingBrowser(FakeBookingBrowser):
    def price_many(self, items, *, cancel, progress):
        raise RuntimeError("fake browser crashed")


def test_vendor_failure_ends_done_with_a_winner_and_a_warning(monkeypatch):
    client = client_for(monkeypatch)
    path = start_search(client, type="roundtrip")
    pair = wait_for_final_state(client, path)["result"]["pairs"][0]
    monkeypatch.setattr(market_compare, "BookingBrowser", FailingBookingBrowser)

    start_comparison(client, path, pair)
    comparison = wait_for_comparison(client, path, "done")

    assert comparison["winner"] in {"DE", "US"}
    assert comparison["vendor_error"] == "RuntimeError: fake browser crashed"
    assert all(market["confirmed_total"] is None for market in comparison["markets"])


def test_all_markets_failing_ends_as_error(monkeypatch):
    from flight_search import fli_api

    client = client_for(monkeypatch)
    path = start_search(client, type="roundtrip")
    pair = wait_for_final_state(client, path)["result"]["pairs"][0]

    def failing_transport(*args, **kwargs):
        raise RuntimeError("market unavailable")

    monkeypatch.setattr(fli_api, "detail_results", failing_transport)
    start_comparison(client, path, pair)
    comparison = wait_for_comparison(client, path, "error")

    assert {market["status"] for market in comparison["markets"]} == {"failed"}
    assert comparison["error"]
