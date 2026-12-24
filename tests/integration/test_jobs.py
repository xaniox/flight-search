"""A browser search is a job of the server: start, poll, cancel, end.

A finished job keeps its result, a failed one its reason (ADR 0009). How the
cache closes at the end of a job is in test_cache.py.
"""

from datetime import timedelta
from threading import Event
from unittest.mock import Mock

import pytest
from cache_db import age
from fake_flights import fake_detail_results, use_provider
from recorded_searches import LISBON
from web_client import (
    deep_url,
    finished_search,
    start_search,
    wait_for_final_state,
    web_client,
)


@pytest.mark.parametrize(
    ("mode", "airports", "request_no", "progress"),
    [
        # A batch asks for all three cities, a confirmation for one, first
        # its outbound, then its return.
        ("roundtrip", 3, 2, ("Pricing destinations", 1, 6)),
        ("roundtrip", 1, 3, ("Confirming candidates", 1, 3)),
        ("oneway", 3, 2, ("One-way search", 1, 17)),
    ],
    ids=["roundtrip-prices", "roundtrip-confirms", "oneway"],
)
def test_a_running_search_shows_its_progress_and_stops_at_a_cancel(
    monkeypatch, mode, airports, request_no, progress
):
    """The request on its way ends, no other follows and nothing is shown."""
    entered, release = Event(), Event()
    asked = []

    def held(origins, destinations, *args, **kwargs):
        asked.append(max(len(origins), len(destinations)))
        if asked.count(airports) == request_no and not entered.is_set():
            entered.set()
            assert release.wait(5)
        return fake_detail_results(origins, destinations, *args, **kwargs)

    use_provider(monkeypatch, held)
    client = web_client()
    path = start_search(client, mode=mode)

    try:
        assert entered.wait(5), client.get(path).get_json()
        sent = len(asked)
        state = client.get(path).get_json()
        assert state["status"] == "running"
        assert (state["phase"], state["done"], state["total"]) == progress
        early = client.post(deep_url(path, LISBON), json={"kind": "all"})
        assert early.status_code == 409
        assert "not finished" in early.get_json()["error"]
        cancelled = client.post(f"{path}/cancel")
        assert cancelled.status_code == 202, cancelled.get_json()
    finally:
        release.set()

    state = wait_for_final_state(client, path)
    assert state["status"] == "cancelled", state
    assert state.get("result") is None
    assert len(asked) == sent
    late = client.post(deep_url(path, LISBON), json={"kind": "all"})
    assert late.status_code == 409


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_a_failed_search_says_why_and_leaves_the_others_alone(monkeypatch, mode):
    use_provider(monkeypatch, fake_detail_results)
    client = web_client()
    first = start_search(client, mode=mode)
    first_state = wait_for_final_state(client, first)
    assert first_state["status"] == "done"
    use_provider(monkeypatch, Mock(side_effect=RuntimeError("fake outage")))

    failed = start_search(client, mode=mode)

    state = wait_for_final_state(client, failed)
    assert state["status"] == "error"
    assert "fake outage" in state["error"]
    assert client.get(first).get_json() == first_state
    deep = client.post(deep_url(failed, LISBON), json={"kind": "all"})
    assert deep.status_code == 409
    # The page would otherwise tell the user to wait.
    assert "not finished" not in deep.get_json()["error"]


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_a_search_with_a_failed_request_ends_with_a_warning(monkeypatch, mode):
    calls = []

    def first_fails(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise RuntimeError("fake outage")
        return fake_detail_results(*args, **kwargs)

    use_provider(monkeypatch, first_fails)
    client = web_client()

    state = wait_for_final_state(client, start_search(client, mode=mode))

    assert state["status"] == "done", state
    [warning] = state["warnings"]
    assert "incomplete" in warning
    assert state["result"]["cities"]


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_a_job_reuses_a_price_for_the_configured_cache_time_only(
    tmp_path, transport, mode
):
    """The estimate and the search see the same age."""
    client = web_client(cache_dir=tmp_path, cache_ttl="3h")

    def estimate():
        return client.post("/api/estimate", json={"mode": mode}).get_json()["requests"]

    def sent_by_a_search():
        before = len(transport.calls)
        finished_search(client, mode=mode)
        return len(transport.calls) - before

    cold_estimate, cold = estimate(), sent_by_a_search()
    assert cold > 0
    age(tmp_path, by=timedelta(hours=2))
    warm_estimate = estimate()
    assert warm_estimate < cold_estimate
    assert sent_by_a_search() == 0

    age(tmp_path, by=timedelta(hours=2))
    assert estimate() == cold_estimate
    assert sent_by_a_search() == cold
