"""Who owns a store and what a store failure does to a run.

The command line, the browser server and the search core open the store per
job and end a run with the cause when the cache fails; every test is offline
behind ``fake_flights.use_provider``.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from threading import Event, Lock
from time import sleep

import pytest
from cache_db import cache_file, fetch_count
from fake_flights import fake_detail_results, use_provider
from test_cached_pairs import cached_client, recording
from test_confirm_more import LISBON
from test_oneway import FRI, _oneway, _prepare
from test_oneway import Transport as OnewayTransport
from test_oneway_cli import BASE, ROUNDTRIP_BASE, _run, cache_dir, transport  # noqa: F401
from test_search import _request
from test_web import start_search, wait_for_final_state
from test_web_deep_search import (
    deep_url,
    launch_all,
    wait_for_action,
    wait_for_completion,
)

from flight_search import store
from flight_search.config import SearchSettings
from flight_search.discover import run_discovery
from flight_search.fli_api import RequestBudget
from flight_search.search import fetch_unconfirmed, missing_fetches, run_search
from flight_search.store import open_store
from flight_search.windows import DepartureWindow, ReturnWindow

HOUR = timedelta(hours=1)
GARBAGE = b"not a database " * 100
WRITE_FAILURE = "disk I/O error while writing the cache"
CLOSE_FAILURE = "disk I/O error while closing the cache"


def set_aside(directory: Path, name: str) -> Path:
    """Rename the cache file and its sidecars into ``directory / name``."""
    target = directory / name
    target.mkdir()
    for path in list(directory.glob(f"{cache_file(directory).name}*")):
        os.replace(path, target / path.name)
    return target


def slow_close(monkeypatch) -> None:
    """Delay every store close, so a job that shows its end first is caught."""
    close = store.FlightStore.close

    def slow(self):
        sleep(0.2)
        close(self)

    monkeypatch.setattr(store.FlightStore, "close", slow)


def sidecars(directory: Path) -> list[Path]:
    """The cache file's sidecars; SQLite drops them when the last connection closes.

    A job closes its store before its end shows (docs/architecture.md, the
    browser jobs), so none is left once the end is visible.
    """
    return list(directory.glob(f"{cache_file(directory).name}-*"))


def failing_write(monkeypatch, method: str = "put_leg") -> None:
    def fail(self, *args, **kwargs):
        raise store.StoreError(WRITE_FAILURE)

    monkeypatch.setattr(store.FlightStore, method, fail)


def failing_close(monkeypatch) -> None:
    """Let every store close really close, then raise."""
    close = store.FlightStore.close

    def fail(self):
        close(self)
        raise store.StoreError(CLOSE_FAILURE)

    monkeypatch.setattr(store.FlightStore, "close", fail)


def failing_write_after(monkeypatch, writes: int) -> None:
    """Let the first ``writes`` calls of ``put_leg`` pass, then fail every one."""
    real = store.FlightStore.put_leg
    done = []

    def put_leg(self, *args, **kwargs):
        if len(done) >= writes:
            raise store.StoreError(WRITE_FAILURE)
        done.append(1)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(store.FlightStore, "put_leg", put_leg)


# --- The command line --------------------------------------------------------


@pytest.mark.parametrize("base", [BASE, ROUNDTRIP_BASE], ids=["oneway", "roundtrip"])
def test_an_unusable_cache_stops_the_cli_before_the_first_request(
    cache_dir,  # noqa: F811
    capsys,
    transport,  # noqa: F811
    base,
):
    cache_dir.mkdir(parents=True)
    cache_file(cache_dir).write_bytes(GARBAGE)

    code = _run(cache_dir, "--dest", "PMI", base=base)

    err = capsys.readouterr().err.replace("\n", "")
    assert code == 2
    assert str(cache_file(cache_dir)) in err
    assert "file is not a database" in err
    assert transport.calls == []
    assert cache_file(cache_dir).read_bytes() == GARBAGE


@pytest.mark.parametrize(
    "base, method, extra",
    [
        (BASE, "put_leg", ()),
        (ROUNDTRIP_BASE, "put_leg", ()),
        (ROUNDTRIP_BASE, "put_roundtrip", ("--compare-roundtrip",)),
    ],
    ids=["oneway", "roundtrip", "compare-roundtrip"],
)
def test_a_cache_write_failing_mid_run_ends_the_cli_with_its_cause(
    cache_dir,  # noqa: F811
    capsys,
    transport,  # noqa: F811
    monkeypatch,
    base,
    method,
    extra,
):
    failing_write(monkeypatch, method)

    # An escaping exception would fail the test with its traceback.
    code = _run(cache_dir, "--dest", "PMI", *extra, base=base)

    err = capsys.readouterr().err.replace("\n", "")
    assert code == 2
    assert WRITE_FAILURE in err
    assert "Traceback" not in err


# --- The search core ---------------------------------------------------------


def _discovery(monkeypatch, tmp_path):
    use_provider(monkeypatch, fake_detail_results)
    flight_store = open_store(tmp_path / "cache", ttl=HOUR)
    return lambda: run_discovery(
        destinations=("BCN",),
        origins=("FRA",),
        depart_dates=[date(2027, 3, 5)],
        return_dates=[],
        depart_window=DepartureWindow(),
        return_window=ReturnWindow(),
        settings=SearchSettings(),
        cache=flight_store,
        budget=RequestBudget(10),
        concurrency=1,
    )


def _oneway_fetch(monkeypatch, tmp_path):
    use_provider(monkeypatch, OnewayTransport())
    plan = _prepare()
    flight_store = open_store(tmp_path / "cache", ttl=HOUR)
    return lambda: _oneway().fetch_oneway(
        plan, FRI, ("ATH",), cache=flight_store, budget=RequestBudget(None)
    )


def _unconfirmed(monkeypatch, tmp_path):
    use_provider(monkeypatch, fake_detail_results)
    result = run_search(
        _request(per_city=1),
        cache=open_store(tmp_path / "off", ttl=timedelta(0)),
        budget=RequestBudget(None),
    )
    [(candidate, _), *_] = missing_fetches(result, result.candidates)
    flight_store = open_store(tmp_path / "cache", ttl=HOUR)
    return lambda: fetch_unconfirmed(
        result, [candidate], cache=flight_store, budget=RequestBudget(None)
    )


@pytest.mark.parametrize(
    "prepare",
    [_discovery, _oneway_fetch, _unconfirmed],
    ids=["discovery-worker", "fetch-oneway", "fetch-unconfirmed"],
)
def test_a_store_error_reaches_the_caller_instead_of_counting_as_a_failed_request(
    prepare, monkeypatch, tmp_path
):
    fetch = prepare(monkeypatch, tmp_path)
    failing_write(monkeypatch)

    with pytest.raises(store.StoreError, match=WRITE_FAILURE):
        fetch()


def test_a_store_error_in_a_oneway_run_drops_the_queued_fetches(monkeypatch, tmp_path):
    provider = OnewayTransport()
    use_provider(monkeypatch, provider)
    plan = _prepare(concurrency=1)
    assert len(plan.fetches) > 1
    failing_write(monkeypatch)

    with pytest.raises(store.StoreError, match=WRITE_FAILURE):
        _oneway().run_oneway(
            plan,
            cache=open_store(tmp_path / "cache", ttl=HOUR),
            budget=RequestBudget(None),
        )

    assert len(provider.calls) == 1


# --- The browser server ------------------------------------------------------


@pytest.mark.parametrize("endpoint", ["/api/searches", "/api/estimate"])
def test_the_browser_answers_an_unusable_cache_with_its_path_and_runs_nothing(
    endpoint, monkeypatch, tmp_path
):
    recorder = recording(monkeypatch)
    client, _ = cached_client(tmp_path)
    cache_file(tmp_path).write_bytes(GARBAGE)

    response = client.post(endpoint, json={"mode": "roundtrip"})

    body = response.get_json()
    if response.status_code == 202:
        # Let a wrongly started run end while the fake provider still answers.
        wait_for_final_state(client, f"/api/searches/{body['id']}")
    assert response.status_code == 500, body
    assert str(cache_file(tmp_path)) in body["error"]
    assert "id" not in body
    assert recorder.calls == []


def test_a_deep_search_answers_an_unusable_cache_and_starts_once_it_is_fixed(
    monkeypatch, tmp_path
):
    recording(monkeypatch)
    client, _ = cached_client(tmp_path)
    path = start_search(client, mode="roundtrip")
    assert wait_for_final_state(client, path)["status"] == "done"
    set_aside(tmp_path, "healthy")
    cache_file(tmp_path).write_bytes(GARBAGE)

    response = client.post(deep_url(path, LISBON), json={"kind": "all"})

    body = response.get_json()
    if response.status_code == 202:
        # Let a wrongly started job end while the fake provider still answers.
        wait_for_action(
            client, path, LISBON, lambda action: action["status"] != "running"
        )
    assert response.status_code == 500, body
    assert str(cache_file(tmp_path)) in body["error"]
    # No deep search was left running: once the file is gone, one starts.
    set_aside(tmp_path, "garbage")
    launch_all(client, path, LISBON)
    wait_for_completion(client, path, LISBON, "done")


def test_a_deep_search_of_a_kept_run_opens_its_own_store(monkeypatch, tmp_path):
    recording(monkeypatch)
    slow_close(monkeypatch)
    client, _ = cached_client(tmp_path)
    path = start_search(client, mode="roundtrip")
    assert wait_for_final_state(client, path)["status"] == "done"
    assert sidecars(tmp_path) == []
    set_aside(tmp_path, "first")

    launch_all(client, path, LISBON)
    wait_for_completion(client, path, LISBON, "done")

    assert sidecars(tmp_path) == []
    assert fetch_count(tmp_path) > 0


def test_a_cache_file_renamed_between_two_browser_runs_is_created_anew(
    monkeypatch, tmp_path
):
    recorder = recording(monkeypatch)
    client, _ = cached_client(tmp_path)
    path = start_search(client, mode="roundtrip")
    assert wait_for_final_state(client, path)["status"] == "done"
    first = set_aside(tmp_path, "first")
    fetched = len(recorder.calls)

    again = start_search(client, mode="roundtrip")
    assert wait_for_final_state(client, again)["status"] == "done"

    assert cache_file(tmp_path).is_file()
    assert len(recorder.calls) == 2 * fetched
    assert fetch_count(tmp_path) == fetch_count(first)


@pytest.mark.parametrize("kind", ["roundtrip", "oneway"])
def test_a_failing_close_after_a_browser_run_keeps_its_result(
    kind, monkeypatch, tmp_path, caplog
):
    recording(monkeypatch)
    failing_close(monkeypatch)
    client, start = cached_client(tmp_path)
    fields = {"mode": kind}
    if kind == "oneway":
        fields["end"] = (start + timedelta(days=3)).isoformat()

    state = wait_for_final_state(client, start_search(client, **fields))

    # The run spent its requests; a failing close after it is only logged.
    assert state["status"] == "done", state
    assert state["result"]
    assert "Closing the cache failed" in caplog.text


def test_two_parallel_browser_runs_log_their_own_cache_statistics(
    monkeypatch, tmp_path, caplog
):
    calls = []
    lock = Lock()
    blocked, release = Event(), Event()
    hold = {"first": True}

    def transport(origins, destinations, day, *args, **kwargs):  # noqa: F811
        with lock:
            calls.append((tuple(origins), tuple(destinations), day))
            wait = hold.pop("first", False)
        if wait:
            blocked.set()
            assert release.wait(8)
        return fake_detail_results(origins, destinations, day, *args, **kwargs)

    use_provider(monkeypatch, transport)
    caplog.set_level(logging.DEBUG, logger="flight_search.web")
    client, start = cached_client(tmp_path)

    first = start_search(
        client, mode="oneway", end=(start + timedelta(days=3)).isoformat()
    )
    try:
        assert blocked.wait(5)
        second = start_search(client, mode="roundtrip")
        assert wait_for_final_state(client, second)["status"] == "done"
    finally:
        release.set()
    assert wait_for_final_state(client, first)["status"] == "done"

    pattern = re.compile(r"cache: (\d+) hits, (\d+) misses, (\d+) writes")
    writes = [
        int(match.group(3))
        for record in caplog.records
        if (match := pattern.search(record.getMessage()))
    ]
    # Each run counts only its own fetches; a shared count would add up twice.
    assert len(writes) == 2
    assert sum(writes) == len(calls)


def lisbon_alone_cheaper(origins, destinations, travel_date, *args, **kwargs):
    """Rows of the fake provider; a fetch of Lisbon alone is 25 cheaper."""
    rows = fake_detail_results(origins, destinations, travel_date, *args, **kwargs)
    if tuple(destinations) == ("LIS",):
        rows = [replace(row, price=row.price - 25) for row in rows]
    return rows


@pytest.mark.parametrize("closing", ["closes", "close-fails"])
@pytest.mark.parametrize("kind", ["roundtrip", "oneway"])
def test_a_deep_search_ending_on_a_store_error_keeps_what_it_fetched(
    kind, closing, monkeypatch, tmp_path
):
    recording(monkeypatch, lisbon_alone_cheaper)
    client, start = cached_client(tmp_path)
    fields = {"mode": kind}
    if kind == "oneway":
        fields["end"] = (start + timedelta(days=3)).isoformat()
    path = start_search(client, **fields)
    before = wait_for_final_state(client, path)["result"]
    # Round trip: the outbound and return of the first pair are written, the
    # next fetch fails. One-way: the first day is written.
    failing_write_after(monkeypatch, 2 if kind == "roundtrip" else 1)
    if closing == "close-fails":
        failing_close(monkeypatch)

    launch_all(client, path, LISBON)
    after = wait_for_completion(client, path, LISBON, "error")

    # The first error is the answer; a failing close after it is only logged.
    assert WRITE_FAILURE in after["actions"][LISBON]["error"]
    if kind == "roundtrip":
        pairs = [p for p in after["pairs"] if p["city_key"] == LISBON]
        assert (
            len(pairs)
            == len([p for p in before["pairs"] if p["city_key"] == LISBON]) + 1
        )
    else:
        [first, *_] = after["matrix"]["FRA"][LISBON]
        assert first[1] == before["matrix"]["FRA"][LISBON][0][1] - 25
