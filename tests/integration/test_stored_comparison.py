"""The market comparison in the history (ADR 0017): what a run leaves there, also
when it fails, and what opens again. The tables are read with SQL of their own."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta
from threading import Event

import pytest
from cache_db import age, cache_file, count, execute, query
from cache_failures import (
    GARBAGE,
    WRITE_FAILURE,
    failing_close,
    failing_write,
    held_close,
    set_aside,
)
from fake_flights import fake_detail_results, flight_option, use_provider
from fake_markets import (
    MARKET_DE,
    NO_PRICE,
    FakeBookingBrowser,
    booked,
    chosen_oneway,
    comparison_url,
    dearer,
    google,
    heads,
    offer,
    opened_browsers,
    pair_card,
    searched_client,
)
from google_rows import CLICK_URL
from recorded_searches import Recorder
from web_client import start_comparison, wait_for_comparison, web_client

from flight_search import fli_api, market_compare
from flight_search.booking_browser import PagesUnanswered
from flight_search.config import SearchSettings
from flight_search.markets import Market

# --- The history of a run ----------------------------------------------------


def all_markets_answer(client, path, pair, monkeypatch):
    start_comparison(client, path, pair)


def all_markets_fail(client, path, pair, monkeypatch):
    def unreachable(*args, **kwargs):
        raise RuntimeError("market unavailable")

    use_provider(monkeypatch, unreachable)
    start_comparison(client, path, pair)


def cancelled_with_a_partial_market(client, path, pair, monkeypatch):
    # One worker: Germany finishes, the outbound of the US blocks; after the
    # cancel its return is never requested.
    blocked, release = Event(), Event()

    def transport(*args, **kwargs):
        if args[4].country == "US":
            blocked.set()
            assert release.wait(5)
        return fake_detail_results(*args, **kwargs)

    use_provider(monkeypatch, transport)
    start_comparison(client, path, pair)
    try:
        assert blocked.wait(5)
        assert client.post(f"{comparison_url(path)}/cancel").status_code == 202
    finally:
        release.set()


@pytest.mark.parametrize(
    ("run", "status", "rows", "winner", "pages", "not_requested"),
    [
        (all_markets_answer, "done", {"DE": "priced", "US": "priced"}, "DE", 5, []),
        (
            cancelled_with_a_partial_market,
            "cancelled",
            {"DE": "priced", "US": "failed"},
            "DE",
            0,
            [("US", "ret")],
        ),
        (all_markets_fail, "error", {"DE": "failed", "US": "failed"}, None, 0, []),
    ],
    ids=["done", "cancelled-partial", "error"],
)
def test_the_history_holds_the_end_the_browser_shows(
    run, status, rows, winner, pages, not_requested, monkeypatch, tmp_path
):
    """A cancel keeps the finished rows; without any price the comparison ends
    with an error text. The store closes before the browser shows the end
    (ADR 0009)."""
    client, path, result = searched_client(monkeypatch, cache_dir=tmp_path)

    with held_close(monkeypatch) as closing:
        run(client, path, result["pairs"][0], monkeypatch)
        assert closing.wait(5)
        assert client.get(path).get_json()["comparison"]["status"] == "running"

    comparison = wait_for_comparison(client, path, status)
    assert {row["code"]: row["status"] for row in comparison["markets"]} == rows
    assert comparison["winner"] == winner
    assert bool(comparison["error"]) is (status == "error")
    assert heads(tmp_path) == [status]
    assert count(tmp_path, "market_result") == len(rows)
    assert count(tmp_path, "market_vendor_page") == pages
    unsent = query(
        tmp_path,
        "SELECT market, direction FROM market_leg"
        " WHERE shopping_fetch_state = 'not_requested' ORDER BY market, direction",
    )
    assert unsent == not_requested


@pytest.mark.parametrize(
    ("broken", "saved"),
    [
        ("before-the-first-market", []),
        ("after-one-page", ["error"]),
        ("result", ["error"]),
    ],
)
def test_a_broken_comparison_ends_as_an_error_and_keeps_what_it_finished(
    broken, saved, monkeypatch, tmp_path
):
    """The browser would wait for ever for an end that does not come. A confirmed
    outbound of an unfinished market reaches the history."""
    client, path, result = searched_client(monkeypatch, cache_dir=tmp_path)
    real_run = market_compare.MarketComparisonJob.run

    class OneFlightOnly(FakeBookingBrowser):
        def price_many(self, items, *, cancel, progress):
            progress(items[0], self.booking())

    def run(self, **kwargs):
        if broken == "after-one-page":
            real_run(self, **kwargs)
        raise RuntimeError("comparison broke")

    def payload(*args, **kwargs):
        raise RuntimeError("comparison broke")

    monkeypatch.setattr(market_compare, "BookingBrowser", OneFlightOnly)
    if broken == "result":
        monkeypatch.setattr(market_compare, "comparison_payload", payload)
    else:
        monkeypatch.setattr(market_compare.MarketComparisonJob, "run", run)
    start_comparison(client, path, result["pairs"][0])
    comparison = wait_for_comparison(client, path, "error")

    assert comparison["error"] == "comparison broke"
    assert comparison["history_save_failed"] is False
    assert heads(tmp_path) == saved
    vendors = query(
        tmp_path,
        "SELECT market, direction, vendor_status FROM market_leg"
        " WHERE vendor_status IS NOT NULL",
    )
    assert vendors == ([("DE", "out", "full")] if saved else [])


def test_an_unusable_cache_refuses_the_start_without_a_request(monkeypatch, tmp_path):
    """The estimate still works, and once the cache is readable a start does too."""
    recorder = Recorder()
    client, path, result = searched_client(
        monkeypatch, provider=recorder, cache_dir=tmp_path
    )
    set_aside(tmp_path, "healthy")
    cache_file(tmp_path).write_bytes(GARBAGE)
    before = len(recorder.calls)
    card = pair_card(result)

    response = client.post(comparison_url(path), json=card)

    assert response.status_code == 500
    assert str(cache_file(tmp_path)) in response.get_json()["error"]
    assert len(recorder.calls) == before
    estimate = client.get(comparison_url(path), query_string=card)
    assert estimate.status_code == 200
    set_aside(tmp_path, "garbage")
    start_comparison(client, path, result["pairs"][0])
    wait_for_comparison(client, path, "done")


def test_a_failing_cache_at_the_end_keeps_the_result_and_flags_it(
    monkeypatch, tmp_path, caplog
):
    client, path, result = searched_client(monkeypatch, cache_dir=tmp_path)
    failing_write(monkeypatch, "put_market_comparison")
    failing_close(monkeypatch)

    with caplog.at_level(logging.ERROR):
        start_comparison(client, path, result["pairs"][0])
        comparison = wait_for_comparison(client, path, "done")

    assert len(comparison["markets"]) == 2
    assert comparison["history_save_failed"] is True
    assert WRITE_FAILURE in caplog.text
    assert heads(tmp_path) == []


# --- The stored comparison ---------------------------------------------------


def stored_comparison(client, path, card):
    """The earlier comparison the server offers beside the estimate, or None."""
    response = client.get(comparison_url(path), query_string=card)
    assert response.status_code == 200, response.get_json()
    return response.get_json().get("stored")


def compared(client, path, card, status="done"):
    """A comparison of the ``card`` that ended with ``status``."""
    response = client.post(comparison_url(path), json=card)
    assert response.status_code == 202, response.get_json()
    return wait_for_comparison(client, path, status)


def without_clicks(value):
    """``value`` with no vendor that can be opened."""
    if isinstance(value, dict):
        return {
            name: None if name == "click" else without_clicks(entry)
            for name, entry in value.items()
        }
    if isinstance(value, list):
        return [without_clicks(entry) for entry in value]
    return value


def oneway_card(result) -> dict[str, str]:
    return {"kind": "oneway", **chosen_oneway(result)[0]}


@pytest.mark.parametrize(
    ("mode", "choose"),
    [("roundtrip", pair_card), ("oneway", oneway_card)],
    ids=["pair", "oneway"],
)
def test_a_stored_comparison_shows_what_the_finished_one_did(
    mode, choose, monkeypatch, tmp_path
):
    """Also after a restart of the server: the prices, vendors and reasons of all
    markets in their order. Only the forms of the vendors are not kept.

    A link without travellers shows it too, whatever the server's config says
    (ADR 0007).
    """
    markets = tuple(
        Market(code, code) for code in ("CH", "DE", "ES", "FR", "GB", "PT", "US")
    )
    options = {"mode": mode, "markets": markets, "cache_dir": tmp_path}
    client, path, result = searched_client(monkeypatch, **options)
    card = {**choose(result), "thorough": True}
    estimate = client.get(comparison_url(path), query_string=card).get_json()
    home = estimate["target"]["outbound"]["flights"][0]["origin"]
    click = fli_api.VendorClick(url=CLICK_URL, fields=(("u", "token"),))
    pounds = fli_api.Money(amount=60.5, currency="GBP")
    vendors = {"CH": 90.0, "DE": 80.0, "ES": 85.0, "US": 70.0}

    def answer(market, found):
        if market == "FR":
            raise RuntimeError("market unavailable")
        if market == "PT":
            return []
        if market == "GB":
            return [replace(option, currency="GBP") for option in found]
        return found

    def book(item, booking):
        price = vendors.get(item.market.code)
        # Spain has a vendor for the outbound flight only.
        if price is None or (
            item.market.code == "ES" and item.options[0].origin != home
        ):
            return NO_PRICE
        return booked(
            offer("Kiwi", price, click=click),
            offer("Opodo", price, original=pounds, click=click),
            offer("Dearer", price + 5.0, click=click),
        )

    def round_trip(item):
        # Germany's ticket is priced, then Google answers no page any more.
        if item.market.code != "DE":
            raise PagesUnanswered("8 booking pages in a row got no vendor list")
        return booked(offer("TAP", 150.0, direct=True, original=pounds, click=click))

    use_provider(monkeypatch, google(answer))
    opened_browsers(monkeypatch, book, round_trip)
    finished = compared(client, path, card)
    assert finished["markets"] != without_clicks(finished["markets"])
    assert bool(finished["vendor_error"]) is (mode == "roundtrip")

    client, path, _ = searched_client(monkeypatch, **options)
    stored = stored_comparison(client, path, card)

    assert stored is not None
    assert stored["markets"] == without_clicks(finished["markets"])
    for name in (
        *("status", "target", "currency", "current", "winner", "passes"),
        *("error", "vendor_error", "shopping_error", "stopped"),
    ):
        assert stored[name] == finished[name], name
    [(ended,)] = query(tmp_path, "SELECT finished_at FROM market_comparison")
    assert datetime.fromisoformat(stored["stored_at"]).timestamp() == ended
    assert stored["checked_at"] == stored["stored_at"]

    configured = SearchSettings(adults=2, cabin="BUSINESS")
    other = web_client(query={"settings": configured}, cache_dir=tmp_path)
    linked = other.get("/api/market-comparison", query_string={"flight": card["row"]})
    assert linked.get_json() == stored


def another_return(result) -> dict[str, str]:
    """Combines the outbound flight of the first round trip with another return."""
    choices = result["outbound_choices"]
    outbound = choices["outbound_groups"][0]["options"][0]
    inbound = choices["returns_by_outbound"][outbound][0]
    return {"kind": "combination", "outbound": outbound, "return": inbound["id"]}


def only_germany_answers(market, options):
    if market != "DE":
        raise RuntimeError("throttled")
    return options


def rescheduled(options):
    def later(moment):
        return (datetime.fromisoformat(moment) + timedelta(minutes=10)).isoformat()

    return [
        flight_option(
            [
                replace(leg, departure=later(leg.departure), arrival=later(leg.arrival))
                for leg in option.legs
            ],
            price=option.price,
        )
        for option in options
    ]


@pytest.mark.parametrize(
    ("later", "shown"),
    [
        ({}, "Later"),
        ({"schedule": rescheduled}, "Later"),
        ({"choose": another_return}, "First"),
        ({"fields": {"adults": 2}}, "First"),
        ({"status": "cancelled"}, "First"),
        ({"answer": only_germany_answers}, "First"),
    ],
    ids=[
        "same",
        "rescheduled",
        "other-flights",
        "other-adults",
        "cancelled",
        "incomplete",
    ],
)
def test_the_last_complete_comparison_of_the_same_flights_and_travellers_is_stored(
    later, shown, monkeypatch, tmp_path
):
    """A later comparison takes the place of the first one only when its prices
    answer the same question and it checked all markets. What the card costs by
    then does not matter: here every flight has become dearer."""
    # As many failures in a row as end a comparison.
    failing = range(market_compare.MIN_CONSECUTIVE_FAILURES)
    markets = (MARKET_DE, *(Market(f"X{number}", "X") for number in failing))
    options = {"markets": markets, "cache_dir": tmp_path, "cache_ttl": "1d"}
    client, path, result = searched_client(monkeypatch, **options)
    card = pair_card(result)
    opened_browsers(monkeypatch, lambda item, booking: booked(offer("First", 80.0)))
    compared(client, path, card)

    # The search after this one asks Google again.
    age(tmp_path)
    schedule = later.get("schedule")

    def changed(market, found):
        if schedule is not None:
            found = schedule(found)
        return dearer(found, 5.0)

    other, other_path, found = searched_client(
        monkeypatch,
        provider=google(changed),
        **options,
    )
    status = later.get("status", "done")

    def book(item, booking):
        if status == "cancelled":
            other.application.test_client().post(f"{comparison_url(other_path)}/cancel")
        return booked(offer("Later", 80.0))

    if "answer" in later:
        use_provider(monkeypatch, google(later["answer"]))
    opened_browsers(monkeypatch, book)
    choose = later.get("choose", pair_card)
    compared(other, other_path, {**choose(found), **later.get("fields", {})}, status)

    stored = stored_comparison(client, path, card)

    assert stored is not None
    [own] = [row for row in stored["markets"] if row["code"] == "DE"]
    vendors = [entry["vendor"] for entry in own["outbound"]["confirmed"]["offers"]]
    assert vendors == [shown]
    # It belongs to the card it opens from, with the price that card shows.
    estimate = client.get(comparison_url(path), query_string=card).get_json()
    assert stored["target"] == estimate["target"]


def test_a_comparison_that_can_no_longer_be_read_counts_as_missing(
    monkeypatch, tmp_path
):
    """The one before it is shown (ADR 0017)."""
    client, path, result = searched_client(monkeypatch, cache_dir=tmp_path)
    card = pair_card(result)
    for vendor in ("First", "Later"):
        opened_browsers(
            monkeypatch,
            lambda item, booking, vendor=vendor: booked(offer(vendor, 80.0)),
        )
        compared(client, path, card)
    assert execute(
        tmp_path,
        """UPDATE market_comparison SET target_out = '{"price": 1}'"""
        " WHERE id = (SELECT max(id) FROM market_comparison)",
    )

    stored = stored_comparison(client, path, card)

    assert stored is not None
    offers = stored["markets"][0]["outbound"]["confirmed"]["offers"]
    assert [entry["vendor"] for entry in offers] == ["First"]


def test_without_a_usable_cache_the_estimate_comes_without_a_stored_comparison(
    monkeypatch, tmp_path
):
    """The dialog then opens with its options as before."""
    client, path, result = searched_client(monkeypatch, cache_dir=tmp_path)
    card = pair_card(result)
    compared(client, path, card)
    without_cache, its_path, _ = searched_client(
        monkeypatch, cache_dir=tmp_path, cache_enabled=False
    )

    assert stored_comparison(without_cache, its_path, card) is None
    healthy = set_aside(tmp_path, "healthy")
    cache_file(tmp_path).write_bytes(GARBAGE)
    assert stored_comparison(client, path, card) is None

    set_aside(tmp_path, "garbage")
    for file in healthy.iterdir():
        file.rename(tmp_path / file.name)
    assert stored_comparison(client, path, card) is not None
