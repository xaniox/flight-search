"""The two main search modes share planning, progress and job cancellation."""

from datetime import date, timedelta
from threading import Event
from unittest.mock import Mock

import pytest
from fake_flights import fake_detail_results, fake_leg_transport
from test_web import AIRPORTS, app_for, start_search, wait_for_final_state

from flight_search import fli_api, web
from flight_search.config import KARLSRUHE, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.leg_options import SearchCancelled
from flight_search.oneway import run_oneway
from flight_search.roundtrip import RoundtripQuery
from flight_search.search import run_search
from flight_search.web import create_app


def test_oneway_estimate_and_job_use_the_same_days_and_warn_without_a_budget(
    monkeypatch,
    caplog,
):
    caplog.set_level("DEBUG", logger="flight_search.web")
    runner = Mock()
    client = app_for(runner, cache_enabled=False).test_client()
    start = date.fromisoformat(
        client.get("/api/catalogs").get_json()["defaults"]["start"]
    )
    days = 12
    fields = {
        "type": "oneway",
        "start": start.isoformat(),
        "end": (start + timedelta(days=days - 1)).isoformat(),
        "regions": [],
        "countries": ["PT"],
        "airline_codes": [],
    }
    fetch = Mock(side_effect=fake_detail_results)
    monkeypatch.setattr(fli_api, "detail_results", fetch)

    estimate = client.post("/api/estimate", json=fields)

    assert estimate.status_code == 200, estimate.get_json()
    assert estimate.get_json() == {"requests": days, "over_limit": True}
    fetch.assert_not_called()
    runner.assert_not_called()

    path = start_search(client, **fields)
    state = wait_for_final_state(client, path)

    assert state["status"] == "done", state
    assert state.get("type", state["result"].get("type")) == "oneway"
    assert fetch.call_count == days
    assert {call.args[2] for call in fetch.call_args_list} == {
        start + timedelta(days=i) for i in range(days)
    }
    runner.assert_not_called()
    assert any(
        "One-way plan:" in line and "estimated requests: 12" in line
        for line in caplog.messages
    )
    assert any(
        "One-way finished" in line and "requests: 12" in line and "cache:" in line
        for line in caplog.messages
    )
    response = client.post(f"{path}/cities/LIS/more")
    assert response.status_code == 409
    assert (
        response.get_json()["error"]
        == "One-way results do not support loading more flights."
    )


@pytest.mark.parametrize(
    ("fields", "invalid_field"),
    [
        ({"type": "oneway", "min_nights": 2}, "min_nights"),
        ({"type": "oneway", "return_days": ["sun"]}, "return_days"),
        ({"type": "oneway", "return_depart_after": "10:00"}, "return_depart_after"),
    ],
)
def test_start_and_estimate_reject_fields_not_supported_by_the_mode(
    fields, invalid_field
):
    runner = Mock()
    client = app_for(runner).test_client()

    start = client.post("/api/searches", json=fields)
    estimate = client.post("/api/estimate", json=fields)

    assert start.status_code == estimate.status_code == 400
    assert start.get_json() == estimate.get_json()
    assert invalid_field in start.get_json()["error"]
    runner.assert_not_called()


@pytest.mark.parametrize(
    ("mode", "phase"),
    [
        ("roundtrip", "Pricing destinations"),
        ("roundtrip", "Confirming candidates"),
        ("oneway", "One-way search"),
    ],
)
def test_cancel_stops_queued_fetches_and_discards_the_main_search_result(
    monkeypatch, mode, phase, caplog
):
    caplog.set_level("DEBUG", logger="flight_search.web")
    entered, release = Event(), Event()
    calls = []

    def blocking_transport(progress):
        def fetch(*args):
            if progress.snapshot()["phase"] == phase:
                calls.append(args)
                entered.set()
                assert release.wait(5)
            return fake_leg_transport(*args)

        return fetch

    def roundtrip_runner(request, *, cache, budget, progress, cancel=None):
        return run_search(
            request,
            cache=cache,
            budget=budget,
            progress=progress,
            cancel=cancel,
            transport=blocking_transport(progress),
        )

    if mode == "oneway":

        def oneway_runner(plan, *, progress, **kwargs):
            return run_oneway(
                plan,
                progress=progress,
                transport=blocking_transport(progress),
                **kwargs,
            )

        monkeypatch.setattr(web, "run_oneway", oneway_runner)
    start = date.today() + timedelta(days=7)
    start += timedelta(days=(4 - start.weekday()) % 7)
    client = create_app(
        RoundtripQuery(
            start=start.isoformat(),
            end=(start + timedelta(days=16)).isoformat(),
            depart_days=("fri",),
            return_days=("sun",),
            min_nights=2,
            max_nights=2,
            home=("FRA",),
            destination=DestinationChoice(region="europe"),
            center=KARLSRUHE,
            settings=SearchSettings(currency="EUR"),
            max_requests=10,
            concurrency=1,
        ),
        configured_regions={},
        search_runner=roundtrip_runner,
        airport_loader=lambda *, include_small: AIRPORTS,
        cache_enabled=False,
    ).test_client()
    # Keep exercising untyped legacy starts while covering the typed choice.
    path = start_search(client, **({"type": mode} if mode == "oneway" else {}))

    try:
        assert entered.wait(5), client.get(path).get_json()
        assert client.get(path).get_json()["phase"] == phase
        foreign = client.post(
            f"{path}/cancel", headers={"Origin": "https://example.org"}
        )
        assert foreign.status_code == 403
        assert client.get(path).get_json()["status"] == "running"

        cancelled = client.post(f"{path}/cancel")
        assert 200 <= cancelled.status_code < 300, cancelled.get_json()
    finally:
        release.set()

    state = wait_for_final_state(client, path)
    assert state["status"] == "cancelled", state
    assert state.get("result") is None
    assert len(calls) == 1
    assert caplog.messages.count(f"Search cancelled ({mode})") == 1
    response = client.post(f"{path}/cities/LIS/more")
    assert response.status_code == 409
    assert (
        response.get_json()["error"]
        == "The search was cancelled, so there is nothing to load."
    )


def test_roundtrip_runner_receives_cancel_signal():
    entered, release = Event(), Event()
    signals = []

    def runner(request, *, cache, budget, progress, cancel=None):
        signals.append(cancel)
        entered.set()
        assert release.wait(5)
        assert cancel is not None and cancel.is_set()
        raise SearchCancelled

    client = app_for(runner).test_client()
    path = start_search(client)
    try:
        assert entered.wait(5)
        assert client.post(f"{path}/cancel").status_code == 202
        assert signals[0] is not None
        assert signals[0].is_set()
    finally:
        release.set()
    assert wait_for_final_state(client, path)["status"] == "cancelled"
