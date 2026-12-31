"""Coverage and provider isolation of the search a shared link opens."""

from datetime import timedelta

import pytest
from cache_db import age, cache_file, fetch_count, query
from fake_flights import empty_detail_results, fake_detail_results
from fake_paid import KEY, Paid
from recorded_searches import LISBON, PALMA, recording
from search_inputs import next_friday
from web_client import (
    ALL,
    deep_url,
    finished_search,
    refresh_estimate,
    wait_for_completion,
    wait_for_final_state,
    web_client,
)

from flight_search import serpapi_api, store
from flight_search.settings_file import ProviderSettings


@pytest.mark.parametrize(
    ("cached", "coverage", "has_rows"),
    [
        ("stale", "complete", True),
        ("older schema", "complete", True),
        ("one destination", "partial", True),
        ("no flights", "complete", False),
        ("expired", "empty", False),
        ("no file", "empty", False),
    ],
)
def test_a_search_link_reads_only_the_cache_and_reports_what_it_answers(
    monkeypatch, tmp_path, cached, coverage, has_rows
):
    """A missing answer leaves the city open, while a counted empty answer is final."""
    day = next_friday()
    fields = {
        "mode": "oneway",
        "start": day.isoformat(),
        "end": day.isoformat(),
        "origin": ["FRA"],
        "region": [],
        "dest": ["LIS"],
    }
    google = recording(
        monkeypatch,
        empty_detail_results if cached == "no flights" else fake_detail_results,
    )
    cache = tmp_path / "cache"
    seed = web_client(cache_dir=cache, cache_ttl="3d")
    expected = None
    if cached == "older schema":
        with monkeypatch.context() as version_1:
            version_1.setattr(store, "MIGRATIONS", store.MIGRATIONS[:1])
            _, expected = finished_search(seed, **fields)
        assert query(cache, "PRAGMA user_version") == [(1,)]
    elif cached != "no file":
        _, expected = finished_search(seed, **fields)
    if cached in ("stale", "expired"):
        age(cache, by=timedelta(days=2 if cached == "stale" else 4))
    if cached == "one destination":
        fields["dest"] = ["LIS", "PMI"]
    paid = Paid()
    monkeypatch.setattr(serpapi_api, "make_transport", paid.make_transport)
    providers = (
        {} if cached == "no flights" else {"serpapi": ProviderSettings(api_key=KEY)}
    )
    client = web_client(cache_dir=cache, cache_ttl="3d", providers=providers)
    google.calls.clear()
    rows_before = fetch_count(cache)
    file_before = cache_file(cache).exists()

    response = client.post("/api/searches/from-cache", json=fields)

    assert response.status_code == 202, response.get_json()
    path = f"/api/searches/{response.get_json()['id']}"
    state = wait_for_final_state(client, path)
    assert state["status"] == "done", state
    result = state["result"]
    assert result["cache_coverage"] == coverage
    assert bool(result["count"]) is has_rows
    if has_rows:
        assert expected is not None
        shown = next(city for city in result["cities"] if city["key"] == LISBON)
        before = next(city for city in expected["cities"] if city["key"] == LISBON)
        assert [row["id"] for row in shown["rows"]] == [
            row["id"] for row in before["rows"]
        ]
    if coverage == "partial":
        (cell,) = result["matrix"]["FRA"][PALMA]
        assert cell[0] not in {"found", "empty", "failed", "impossible"}
    if cached == "stale":
        assert any(option["stale"] for option in result["options"].values())
        assert refresh_estimate(client, path, ALL)["requests"] > 0
    assert google.calls == []
    assert paid.calls == []
    assert fetch_count(cache) == rows_before
    assert cache_file(cache).exists() is file_before


def test_a_deep_search_closes_the_gaps_of_a_restored_search(monkeypatch, tmp_path):
    """A day it asked without finding a flight is no longer missing."""
    day = next_friday()
    fields = {"mode": "oneway", "origin": ["FRA"], "region": [], "dest": ["LIS"]}
    recording(
        monkeypatch,
        lambda origins, destinations, travel_date, *args, **kwargs: (
            fake_detail_results(origins, destinations, travel_date, *args, **kwargs)
            if travel_date == day
            else []
        ),
    )
    client = web_client(cache_dir=tmp_path)
    fields["start"] = fields["end"] = day.isoformat()
    finished_search(client, **fields)
    fields["end"] = (day + timedelta(days=1)).isoformat()
    started = client.post("/api/searches/from-cache", json=fields).get_json()
    path = f"/api/searches/{started['id']}"
    before = wait_for_final_state(client, path)["result"]
    assert before["cache_coverage"] == "partial"

    assert client.post(deep_url(path, LISBON), json={"kind": "all"}).status_code == 202
    after = wait_for_completion(client, path, LISBON, "done")

    assert after["cache_coverage"] == "complete"
    assert [cell[0] for cell in after["matrix"]["FRA"][LISBON]] == ["found", "empty"]
