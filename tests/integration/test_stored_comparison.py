"""The market comparison in the history (ADR 0017): what a run leaves there, also
when it fails, and what opens again. The tables are read with SQL of their own."""

from __future__ import annotations

import logging
from threading import Event

import pytest
from cache_db import cache_file, count, query
from cache_failures import (
    GARBAGE,
    WRITE_FAILURE,
    failing_close,
    failing_write,
    held_close,
    set_aside,
)
from fake_flights import fake_detail_results, use_provider
from fake_markets import (
    FakeBookingBrowser,
    comparison_url,
    heads,
    pair_card,
    searched_client,
)
from recorded_searches import Recorder
from web_client import start_comparison, wait_for_comparison

from flight_search import market_compare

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
        (all_markets_answer, "done", {"DE": "priced", "US": "priced"}, "DE", 4, []),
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
