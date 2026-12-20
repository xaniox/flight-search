"""The paid fallbacks in the browser (ADR 0018).

The browser has no field for them: ``create_app`` gets the provider settings
at server start. A run and each deep search build their own fallbacks with
their own limit; without an active cache none, with one warning. No answer
and no log line shows the key. Every test is offline: Google is
``fake_flights.use_provider``, SerpApi a ``fake_paid.Paid`` in place of
``serpapi_api.make_transport``.
"""

from __future__ import annotations

import logging
import threading
from datetime import date, timedelta
from pathlib import Path

import pytest
from fake_flights import empty_detail_results, use_provider
from fake_paid import KEY, Paid, paid_client
from test_settings_file import _run, _write_config
from test_web import start_search, wait_for_final_state
from test_web_deep_search import deep_url, wait_for_completion

from flight_search import serpapi_api, web
from flight_search.fallbacks import Fallbacks
from flight_search.search import run_search
from flight_search.settings_file import ProviderSettings

LISBON = "city:PT:lisbon"
SUMMARY = "Paid fallbacks · SerpApi: 1 requested, 0 skipped"


@pytest.mark.parametrize("with_file", [True, False])
def test_the_server_gets_the_provider_settings_and_the_config_file_at_start(
    monkeypatch, xdg_config_home, with_file
):
    path = (
        _write_config(
            xdg_config_home,
            f'[serpapi]\napi_key = "{KEY}"\nmax_requests = 3\n'
            "[searchapi]\nfallback = false\n",
        )
        if with_file
        else None
    )
    created = {}

    def fake_create_app(*args, **kwargs):
        created.update(kwargs)
        return object()

    monkeypatch.setattr(web, "create_app", fake_create_app)
    monkeypatch.setattr("waitress.serve", lambda *a, **k: None)

    assert _run(["web"]) == 0
    if path is None:
        assert created["config_file"] is None
        assert created["providers"] == {
            "serpapi": ProviderSettings(),
            "searchapi": ProviderSettings(),
        }
    else:
        assert Path(created["config_file"]) == path
        assert created["providers"] == {
            "serpapi": ProviderSettings(api_key=KEY, max_requests=3, fallback=True),
            "searchapi": ProviderSettings(fallback=False),
        }


@pytest.fixture
def serpapi(monkeypatch):
    fake = Paid("serpapi")
    monkeypatch.setattr(serpapi_api, "make_transport", fake.make_transport)
    use_provider(monkeypatch, empty_detail_results)
    return fake


def _client(tmp_path, *, max_requests=1, **options):
    providers = {
        "serpapi": ProviderSettings(api_key=KEY, max_requests=max_requests),
        "searchapi": ProviderSettings(),
    }
    return paid_client(tmp_path, providers, **options)


def _oneway_then_deep_search(client, **fields):
    path = start_search(client, mode="oneway", **fields)
    state = wait_for_final_state(client, path)
    assert state["status"] == "done", state
    response = client.post(deep_url(path, LISBON), json={"kind": "all"})
    assert response.status_code == 202, response.get_json()
    action = wait_for_completion(client, path, LISBON, "done")["actions"][LISBON]
    return state, action


def test_a_run_and_its_deep_search_each_have_their_own_limit(tmp_path, serpapi, caplog):
    client = _client(tmp_path, max_requests=1)

    with caplog.at_level(logging.DEBUG, logger="flight_search"):
        state, _ = _oneway_then_deep_search(client, dest=["PMI"])

    # The run spends its one request on PMI; the deep search has its own.
    assert serpapi.airports == ["LIS", "PMI"]
    assert _summaries(caplog) == [SUMMARY, SUMMARY]
    texts = [str(state), caplog.text]
    assert all(KEY not in text and "serpapi.com" not in text for text in texts)


def _summaries(caplog) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.getMessage().startswith("Paid fallbacks · ")
    ]


def _failing_view(*args, **kwargs):
    raise RuntimeError("view failed")


@pytest.mark.parametrize("ending", ["run-cancelled", "run-error", "deep-search-error"])
def test_a_job_that_ends_early_still_logs_its_paid_requests(
    tmp_path, serpapi, monkeypatch, caplog, ending
):
    client = _client(tmp_path, max_requests=1)
    entered, release = threading.Event(), threading.Event()
    if ending == "run-cancelled":
        make_transport = serpapi.make_transport

        def held_transport(api_key, stops):
            transport = make_transport(api_key, stops)

            def paid(*args):
                entered.set()
                release.wait(5)
                return transport(*args)

            return paid

        monkeypatch.setattr(serpapi_api, "make_transport", held_transport)
    elif ending == "run-error":
        monkeypatch.setattr(web, "_oneway_warnings", _failing_view)

    with caplog.at_level(logging.DEBUG, logger="flight_search"):
        # After PMI's paid request a cancelled run has LIS still to fetch.
        dest = ["PMI", "LIS"] if ending == "run-cancelled" else ["PMI"]
        path = start_search(client, mode="oneway", dest=dest)
        if ending == "run-cancelled":
            assert entered.wait(5)
            assert client.post(f"{path}/cancel").status_code == 202
            release.set()
        state = wait_for_final_state(client, path)
        if ending == "deep-search-error":
            assert state["status"] == "done", state
            caplog.clear()
            monkeypatch.setattr(web, "build_oneway_view", _failing_view)
            response = client.post(deep_url(path, LISBON), json={"kind": "all"})
            assert response.status_code == 202, response.get_json()
            state = wait_for_completion(client, path, LISBON, "error")["actions"][
                LISBON
            ]
        else:
            assert state["status"] == ending.removeprefix("run-"), state

    assert _summaries(caplog) == [SUMMARY]


def test_without_a_cache_the_deep_search_asks_no_provider_and_warns_once(
    tmp_path, serpapi, caplog
):
    client = _client(tmp_path, cache_enabled=False)
    path = start_search(client, mode="oneway")
    assert wait_for_final_state(client, path)["status"] == "done"
    caplog.clear()

    with caplog.at_level(logging.DEBUG, logger="flight_search"):
        response = client.post(deep_url(path, LISBON), json={"kind": "all"})
        assert response.status_code == 202, response.get_json()
        wait_for_completion(client, path, LISBON, "done")

    assert serpapi.calls == []
    # The deep search's own fallbacks warn once, as the run's did.
    assert len([r for r in caplog.records if r.levelno >= logging.WARNING]) == 1
    assert KEY not in caplog.text


@pytest.mark.parametrize("cache_enabled", [True, False])
def test_a_browser_roundtrip_run_hands_its_fallbacks_to_the_search(
    tmp_path, serpapi, cache_enabled
):
    handed = []

    def runner(request, **kwargs):
        handed.append(kwargs["fallbacks"])
        return run_search(request, **kwargs)

    client = _client(tmp_path, cache_enabled=cache_enabled, search_runner=runner)

    friday = date.today() + timedelta(days=14)
    friday += timedelta(days=(4 - friday.weekday()) % 7)
    path = start_search(
        client,
        mode="roundtrip",
        dest=["LIS"],
        start=friday.isoformat(),
        end=(friday + timedelta(days=2)).isoformat(),
    )
    state = wait_for_final_state(client, path)

    assert state["status"] == "done", state
    (fallbacks,) = handed
    if cache_enabled:
        assert isinstance(fallbacks, Fallbacks)
        assert fallbacks.names == ("serpapi",)
    else:
        # Without the cache there are no fallbacks (ADR 0018).
        assert fallbacks is None
