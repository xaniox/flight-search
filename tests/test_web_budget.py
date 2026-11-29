from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_web import app_for, start_search, wait_for_final_state

from flight_search import fli_api, web


@pytest.mark.parametrize(("extra_weeks", "requests"), [(0, 10), (2, 14)])
def test_estimate_plans_without_starting_a_search(monkeypatch, extra_weeks, requests):
    runner = Mock()
    client = app_for(runner).test_client()
    defaults = client.get("/api/catalogs").get_json()["defaults"]
    end = web.date.fromisoformat(defaults["end"]) + timedelta(weeks=extra_weeks)
    fetch = Mock(side_effect=AssertionError("An estimate must not fetch flights"))
    thread = Mock(side_effect=AssertionError("An estimate must not start a job"))
    monkeypatch.setattr(fli_api, "detail_results", fetch)
    monkeypatch.setattr(web, "Thread", thread)

    response = client.post("/api/estimate", json={"end": end.isoformat()})

    assert response.status_code == 200
    assert response.get_json() == {"requests": requests, "over_limit": extra_weeks > 0}
    runner.assert_not_called()
    fetch.assert_not_called()
    thread.assert_not_called()


@pytest.mark.parametrize("fields", [[], {"home": "FRA"}, {"home": []}])
def test_invalid_estimate_returns_the_search_validation_message(fields):
    runner = Mock()
    client = app_for(runner).test_client()

    start = client.post("/api/searches", json=fields)
    estimate = client.post("/api/estimate", json=fields)

    assert estimate.status_code == start.status_code == 400
    assert estimate.get_json() == start.get_json()
    runner.assert_not_called()


@pytest.mark.parametrize(
    "legacy_fields", [{}, {"max_requests": 100}], ids=["current-tab", "old-tab"]
)
def test_browser_starts_a_search_above_the_configured_request_limit(legacy_fields):
    runner = Mock(return_value=SimpleNamespace(itineraries=list))
    client = app_for(runner).test_client()
    defaults = client.get("/api/catalogs").get_json()["defaults"]
    end = web.date.fromisoformat(defaults["end"]) + timedelta(weeks=2)

    fields = {"end": end.isoformat(), **legacy_fields}
    estimate = client.post("/api/estimate", json=fields)
    assert estimate.status_code == 200
    assert estimate.get_json() == {"requests": 14, "over_limit": True}

    path = start_search(client, **fields)
    state = wait_for_final_state(client, path)

    assert state["status"] == "done", state
    runner.assert_called_once()
    assert len(runner.call_args.args[0].pairs) == 3
    budget = runner.call_args.kwargs["budget"]
    assert budget.limit is None
    budget.acquire(11)


def test_catalog_defaults_leave_out_the_request_limit():
    """LOG-DECISION-105: the browser has no field for the request limit, so the
    defaults of the form do not carry it; the warning uses the server config."""
    client = app_for(Mock()).test_client()

    defaults = client.get("/api/catalogs").get_json()["defaults"]

    assert "max_requests" not in defaults
    assert {"min_nights", "max_nights"} <= defaults.keys()
