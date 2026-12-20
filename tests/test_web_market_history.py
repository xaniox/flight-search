"""The browser server writes each market comparison into the history once.

Offline behind ``use_provider`` (through ``test_cached_pairs.recording``) and
``FakeBookingBrowser``; the cache lives in ``tmp_path`` and is read with SQL of
its own (``cache_db``).
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from threading import Event, Thread
from time import monotonic, sleep

import pytest
from cache_db import cache_file, count, query
from fake_flights import fake_detail_results
from test_cached_pairs import AIRPORTS, recording, roundtrip_query
from test_store_runs import (
    CLOSE_FAILURE,
    GARBAGE,
    WRITE_FAILURE,
    failing_close,
    set_aside,
    sidecars,
    slow_close,
)
from test_web import start_search, wait_for_final_state
from test_web_market_compare import (
    MARKET_DE,
    MARKET_US,
    FakeBookingBrowser,
    start_comparison,
    wait_for_comparison,
)

from flight_search import fli_api, market_compare, store, web
from flight_search.config import BUILT_IN_REGIONS
from flight_search.web import create_app


def history_client(monkeypatch, tmp_path, *, cache_enabled=True):
    """A finished search with a cache in ``tmp_path``, ready for a comparison."""
    recorder = recording(monkeypatch)
    start = date.today() + timedelta(days=14)
    start += timedelta(days=(4 - start.weekday()) % 7)
    app = create_app(
        roundtrip_query(start),
        known_regions=BUILT_IN_REGIONS,
        airport_loader=lambda *, include_small: AIRPORTS,
        cache_dir=tmp_path,
        cache_enabled=cache_enabled,
    )
    monkeypatch.setattr(market_compare, "load_markets", lambda: (MARKET_DE, MARKET_US))
    monkeypatch.setattr(market_compare, "BookingBrowser", FakeBookingBrowser)
    client = app.test_client()
    path = start_search(client, mode="roundtrip")
    state = wait_for_final_state(client, path)
    assert state["status"] == "done", state
    return client, path, state["result"]["pairs"][0], recorder


def heads(directory) -> list[str]:
    return [
        row[0]
        for row in query(directory, "SELECT status FROM market_comparison ORDER BY id")
    ]


def wait_until_settled(client, path):
    """Let a comparison that should not have started end before the test does."""
    deadline = monotonic() + 5
    while monotonic() < deadline:
        comparison = client.get(path).get_json().get("comparison") or {}
        if comparison.get("status") != "running":
            return
        sleep(0.01)


# --- Terminal states -----------------------------------------------------------


def finish_done(client, path, pair, monkeypatch):
    start_comparison(client, path, pair)
    return wait_for_comparison(client, path, "done")


def finish_error(client, path, pair, monkeypatch):
    def unreachable(*args, **kwargs):
        raise RuntimeError("market unavailable")

    monkeypatch.setattr(fli_api, "detail_results", unreachable)
    start_comparison(client, path, pair)
    return wait_for_comparison(client, path, "error")


def finish_cancelled_with_a_partial_market(client, path, pair, monkeypatch):
    # One worker: Germany finishes, the outbound of the US blocks; after the
    # cancel its return is never requested.
    blocked, release = Event(), Event()

    def transport(*args, **kwargs):
        if args[4].country == "US":
            blocked.set()
            assert release.wait(5)
        return fake_detail_results(*args, **kwargs)

    monkeypatch.setattr(fli_api, "detail_results", transport)
    start_comparison(client, path, pair)
    try:
        assert blocked.wait(5)
        assert client.post(f"{path}/market-comparison/cancel").status_code == 202
    finally:
        release.set()
    return wait_for_comparison(client, path, "cancelled")


def finish_cancelled_before_a_market(client, path, pair, monkeypatch):
    blocked, release = Event(), Event()
    real_phase = web._SearchRun.comparison_phase  # noqa: SLF001 - patches web._SearchRun

    def phase(self, name, done, total):
        if name == "searching" and done == 0:
            blocked.set()
            assert release.wait(5)
        real_phase(self, name, done, total)

    monkeypatch.setattr(web._SearchRun, "comparison_phase", phase)  # noqa: SLF001 - patches web._SearchRun
    start_comparison(client, path, pair)
    try:
        assert blocked.wait(5)
        assert client.post(f"{path}/market-comparison/cancel").status_code == 202
    finally:
        release.set()
    return wait_for_comparison(client, path, "cancelled")


@pytest.mark.parametrize(
    ("finish", "status", "markets", "pages", "not_requested"),
    [
        (finish_done, "done", 2, 4, []),
        (finish_cancelled_with_a_partial_market, "cancelled", 2, 0, [("US", "ret")]),
        (finish_error, "error", 2, 0, []),
        (finish_cancelled_before_a_market, "cancelled", 0, 0, []),
    ],
    ids=["done", "cancelled-partial", "error", "cancelled-without-market"],
)
def test_each_end_state_with_a_market_writes_one_head_with_its_status(
    finish, status, markets, pages, not_requested, monkeypatch, tmp_path
):
    slow_close(monkeypatch)
    client, path, pair, _ = history_client(monkeypatch, tmp_path)

    comparison = finish(client, path, pair, monkeypatch)

    assert comparison["status"] == status
    assert sidecars(tmp_path) == []
    assert heads(tmp_path) == ([status] if markets else [])
    assert count(tmp_path, "market_result") == markets
    assert count(tmp_path, "market_vendor_page") == pages
    assert (
        query(
            tmp_path,
            "SELECT market, direction FROM market_leg"
            " WHERE shopping_fetch_state = 'not_requested' ORDER BY market, direction",
        )
        == not_requested
    )


def test_two_comparisons_in_a_row_ask_google_twice_and_write_two_heads(
    monkeypatch, tmp_path
):
    client, path, pair, recorder = history_client(monkeypatch, tmp_path)

    sent = []
    for _ in range(2):
        before = len(recorder.calls)
        finish_done(client, path, pair, monkeypatch)
        sent.append(len(recorder.calls) - before)

    # The comparison never reads the history or the cache (ADR 0015).
    assert sent[0] > 0
    assert sent[1] == sent[0]
    assert heads(tmp_path) == ["done", "done"]
    assert count(tmp_path, "market_result") == 4
    [(attempts,)] = query(
        tmp_path, "SELECT count(DISTINCT attempt_id) FROM market_comparison"
    )
    assert attempts == 2


def test_a_job_raising_after_a_confirmed_outbound_stores_an_error_head_with_it(
    monkeypatch, tmp_path
):
    client, path, pair, _ = history_client(monkeypatch, tmp_path)

    class OutboundOnly(FakeBookingBrowser):
        def price_many(self, items, *, cancel, progress):
            booking = self.booking()
            progress(items[0], booking)
            return [booking]

    real_run = market_compare.MarketComparisonJob.run

    def run(self, **kwargs):
        real_run(self, **kwargs)
        raise RuntimeError("job broke")

    monkeypatch.setattr(market_compare, "BookingBrowser", OutboundOnly)
    monkeypatch.setattr(market_compare.MarketComparisonJob, "run", run)
    start_comparison(client, path, pair)
    comparison = wait_for_comparison(client, path, "error")

    assert comparison["error"] == "job broke"
    assert heads(tmp_path) == ["error"]
    assert query(
        tmp_path,
        "SELECT market, direction, vendor_status FROM market_leg"
        " WHERE vendor_status IS NOT NULL",
    ) == [("DE", "out", "full")]


def test_a_failing_comparison_payload_ends_browser_and_head_as_error(
    monkeypatch, tmp_path
):
    client, path, pair, _ = history_client(monkeypatch, tmp_path)

    def broken(*args, **kwargs):
        raise RuntimeError("payload broke")

    monkeypatch.setattr(market_compare, "comparison_payload", broken)
    start_comparison(client, path, pair)
    comparison = wait_for_comparison(client, path, "error")

    assert comparison["status"] == "error"
    assert heads(tmp_path) == ["error"]
    assert count(tmp_path, "market_result") == 2


# --- Store at the start and at the end -----------------------------------------


def test_an_unusable_cache_refuses_the_start_without_a_request_but_not_the_estimate(
    monkeypatch, tmp_path
):
    client, path, pair, recorder = history_client(monkeypatch, tmp_path)
    set_aside(tmp_path, "healthy")
    cache_file(tmp_path).write_bytes(GARBAGE)
    before = len(recorder.calls)

    response = client.post(
        f"{path}/market-comparison", json={"kind": "pair", "row": pair["id"]}
    )

    body = response.get_json()
    if response.status_code == 202:
        wait_until_settled(client, path)
    assert response.status_code == 500, body
    assert str(cache_file(tmp_path)) in body["error"]
    assert len(recorder.calls) == before
    estimate = client.get(f"{path}/market-comparison?kind=pair&row={pair['id']}")
    assert estimate.status_code == 200
    # The refused start left no comparison slot taken.
    set_aside(tmp_path, "garbage")
    assert finish_done(client, path, pair, monkeypatch)["status"] == "done"


def test_without_a_cache_the_comparison_writes_no_file_and_no_history_field(
    monkeypatch, tmp_path
):
    client, path, pair, _ = history_client(monkeypatch, tmp_path, cache_enabled=False)

    comparison = finish_done(client, path, pair, monkeypatch)

    assert not cache_file(tmp_path).exists()
    assert "history_save_failed" not in comparison


def test_a_write_failure_at_the_end_keeps_the_result_and_flags_it(
    monkeypatch, tmp_path, caplog
):
    client, path, pair, _ = history_client(monkeypatch, tmp_path)

    def fail(self, record):
        raise store.StoreError(WRITE_FAILURE)

    monkeypatch.setattr(store.FlightStore, "put_market_comparison", fail)
    with caplog.at_level(logging.ERROR):
        comparison = finish_done(client, path, pair, monkeypatch)

    assert comparison["status"] == "done"
    assert len(comparison["markets"]) == 2
    assert comparison["history_save_failed"] is True
    assert WRITE_FAILURE in caplog.text
    assert heads(tmp_path) == []


def test_a_failing_close_at_the_end_keeps_the_markets_and_the_status_of_the_head(
    monkeypatch, tmp_path, caplog
):
    client, path, pair, _ = history_client(monkeypatch, tmp_path)
    failing_close(monkeypatch)

    with caplog.at_level(logging.ERROR):
        start_comparison(client, path, pair)
        wait_until_settled(client, path)

    comparison = client.get(path).get_json()["comparison"]
    # Browser and history show the same status; the close failure is logged.
    assert [comparison["status"]] == heads(tmp_path) == ["done"]
    assert len(comparison["markets"]) == 2
    assert CLOSE_FAILURE in caplog.text


def test_a_cancel_after_the_snapshot_is_409_and_the_comparison_stays_done(
    monkeypatch, tmp_path
):
    client, path, pair, _ = history_client(monkeypatch, tmp_path)
    writing, release = Event(), Event()
    real_put = store.FlightStore.put_market_comparison

    def blocking(self, record):
        writing.set()
        assert release.wait(5)
        return real_put(self, record)

    monkeypatch.setattr(store.FlightStore, "put_market_comparison", blocking)
    start_comparison(client, path, pair)
    try:
        assert writing.wait(5)
        cancelled = client.post(f"{path}/market-comparison/cancel")
    finally:
        release.set()

    assert cancelled.status_code == 409
    assert wait_for_comparison(client, path, "done")["status"] == "done"
    assert heads(tmp_path) == ["done"]


def begin_returns_none(monkeypatch):
    monkeypatch.setattr(
        web._SearchRun,  # noqa: SLF001 - patches web._SearchRun
        "begin_comparison",
        lambda self, *args, **kwargs: None,
    )
    return 409


def thread_start_fails(monkeypatch):
    class FailingThread(Thread):
        def start(self):
            if self.name.startswith("market-compare"):
                raise RuntimeError("can't start new thread")
            super().start()

    monkeypatch.setattr(web, "Thread", FailingThread)
    return 500


@pytest.mark.parametrize(
    "fail", [begin_returns_none, thread_start_fails], ids=["begin-none", "thread"]
)
def test_a_start_failing_after_the_store_opened_closes_it_and_frees_the_slot(
    fail, monkeypatch, tmp_path
):
    client, path, pair, _ = history_client(monkeypatch, tmp_path)
    closed = []
    real_close = store.FlightStore.close

    def close(self):
        closed.append(self)
        real_close(self)

    monkeypatch.setattr(store.FlightStore, "close", close)
    with monkeypatch.context() as failing:
        status = fail(failing)
        before = len(closed)

        response = client.post(
            f"{path}/market-comparison", json={"kind": "pair", "row": pair["id"]}
        )

        assert response.status_code == status, response.get_json()
        assert len(closed) == before + 1
    comparison = client.get(path).get_json().get("comparison")
    assert comparison is None or comparison["status"] == "error"
    assert finish_done(client, path, pair, monkeypatch)["status"] == "done"
