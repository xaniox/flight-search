"""Server jobs merge city-scoped deep search results into ordinary snapshots."""

from datetime import date, timedelta
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock
from urllib.parse import quote

from airport_factory import airport
from fake_flights import fake_detail_results
from test_web import start_search, wait_for_final_state

from flight_search import fli_api
from flight_search.config import KARLSRUHE, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.roundtrip import RoundtripQuery
from flight_search.web import create_app

LISBON = "city:PT:lisbon"
PALMA = "city:ES:palma"


def browser_client():
    start = date.today() + timedelta(days=14)
    start += timedelta(days=(4 - start.weekday()) % 7)
    airports = (
        airport("FRA", municipality="Frankfurt"),
        airport("BCN", "ES", municipality="Barcelona"),
        airport("LIS", "PT", municipality="Lisbon"),
        airport("PMI", "ES", municipality="Palma"),
    )
    defaults = RoundtripQuery(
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
        max_requests=1,
        per_city=1,
        concurrency=1,
    )
    app = create_app(
        defaults,
        configured_regions={},
        airport_loader=lambda *, include_small: airports,
        cache_enabled=False,
    )
    return app.test_client(), start


def deep_url(path, city):
    return f"{path}/cities/{quote(city, safe='')}/deep-search"


def launch_all(client, path, city):
    response = client.post(deep_url(path, city), json={"kind": "all"})
    assert response.status_code == 202, response.get_json()


def current_revision(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return response.get_json()["result"]["revision"]


def wait_for_action(client, path, city, predicate, newer_than=None):
    """The first polled snapshot whose action for the city meets the predicate.

    With ``newer_than`` it skips snapshots up to that revision, so the finished
    action of an earlier job of the same city does not count.
    """
    deadline = monotonic() + 5
    action = None
    while monotonic() < deadline:
        response = client.get(path)
        assert response.status_code == 200
        result = response.get_json()["result"]
        action = result.get("actions", {}).get(city)
        newer = newer_than is None or result["revision"] > newer_than
        if action and newer and predicate(action):
            return result
        sleep(0.01)
    raise AssertionError(f"action for {city} did not reach expected state: {action}")


def wait_for_completion(client, path, city, status, newer_than=None):
    result = wait_for_action(
        client,
        path,
        city,
        lambda action: action["status"] in {"done", "cancelled", "error"},
        newer_than,
    )
    assert result["actions"][city]["status"] == status, result["actions"][city]
    return result


def test_parallel_oneway_jobs_keep_both_city_updates_when_one_is_cancelled(monkeypatch):
    blocked, release = Event(), Event()
    client, start = browser_client()

    def transport(origins, destinations, travel_date, *args, **kwargs):
        destinations = tuple(destinations)
        rows = fake_detail_results(origins, destinations, travel_date, *args, **kwargs)
        if destinations == ("LIS",) and travel_date > start:
            blocked.set()
            assert release.wait(8)
        if destinations in {("LIS",), ("PMI",)}:
            for row in rows:
                row.price -= 25
        return rows

    monkeypatch.setattr(fli_api, "_search_results", transport)
    path = start_search(
        client, type="oneway", end=(start + timedelta(days=3)).isoformat()
    )
    initial = wait_for_final_state(client, path)
    assert initial["status"] == "done"
    before = initial["result"]

    estimate = client.get(deep_url(path, LISBON))
    assert estimate.status_code == 200, estimate.get_json()
    assert [
        (item["kind"], item["requests"]) for item in estimate.get_json()["choices"]
    ] == [("all", 4)]

    launch_all(client, path, LISBON)
    try:
        assert blocked.wait(5)
        progress = wait_for_action(
            client, path, LISBON, lambda action: action["done"] >= 1
        )
        assert progress["actions"][LISBON]["status"] == "running"
        assert progress["actions"][LISBON]["total"] == 4
        assert progress["matrix"] == before["matrix"]

        duplicate = client.post(deep_url(path, LISBON), json={"kind": "all"})
        assert duplicate.status_code == 409

        launch_all(client, path, PALMA)
        with_palma = wait_for_completion(client, path, PALMA, "done")
        assert with_palma["revision"] > before["revision"]

        cancel_url = f"{deep_url(path, LISBON)}/cancel"
        foreign = client.post(cancel_url, headers={"Origin": "https://example.org"})
        assert foreign.status_code == 403
        cancelled = client.post(cancel_url)
        assert 200 <= cancelled.status_code < 300
    finally:
        release.set()

    after = wait_for_completion(client, path, LISBON, "cancelled")
    assert after["revision"] > with_palma["revision"]
    previous_cells = before["matrix"]["FRA"]
    cells = after["matrix"]["FRA"]
    assert cells[LISBON][0][:2] == ["found", previous_cells[LISBON][0][1] - 25]
    assert cells[PALMA][0][:2] == ["found", previous_cells[PALMA][0][1] - 25]
    for unrelated in cells.keys() - {LISBON, PALMA}:
        assert cells[unrelated] == previous_cells[unrelated]


def roundtrip_cell(snapshot, origin, city, out_index, ret_index):
    allowed = ret_index in snapshot["axis"]["return_columns"][out_index]
    row = snapshot["matrix"][origin]["pairs"][city][out_index]
    return row.get(str(ret_index), ["empty"] if allowed else ["excluded"])


def test_roundtrip_search_all_days_finds_a_pair_that_discovery_did_not_see(monkeypatch):
    client, start = browser_client()

    def transport(origins, destinations, travel_date, *args, **kwargs):
        if travel_date == start and "LIS" in destinations and len(destinations) > 1:
            destinations = tuple(code for code in destinations if code != "LIS")
        return fake_detail_results(origins, destinations, travel_date, *args, **kwargs)

    monkeypatch.setattr(fli_api, "_search_results", transport)
    path = start_search(client, type="roundtrip")
    initial = wait_for_final_state(client, path)
    assert initial["status"] == "done"
    before = initial["result"]

    out_index = before["axis"]["depart"].index(start.isoformat())
    ret = start + timedelta(days=2)
    ret_index = before["axis"]["ret"].index(ret.isoformat())
    prior_cell = roundtrip_cell(before, "FRA", LISBON, out_index, ret_index)
    assert prior_cell[0] == "empty"

    # Three admissible outbound plus three return days, minus the outbound and
    # the return day of the one pair the search already confirmed.
    estimate = client.get(deep_url(path, LISBON))
    assert estimate.status_code == 200, estimate.get_json()
    choices = {
        item["kind"]: item["requests"] for item in estimate.get_json()["choices"]
    }
    assert choices == {
        "next": 2,
        "all": 4,
    }

    launch_all(client, path, LISBON)
    after = wait_for_completion(client, path, LISBON, "done")

    cell = roundtrip_cell(after, "FRA", LISBON, out_index, ret_index)
    assert cell[0] == "found"
    assert after["revision"] > before["revision"]
    ids = [pair["id"] for pair in after["pairs"]]
    assert len(ids) == len(set(ids))
    assert {pair["id"] for pair in before["pairs"]}.issubset(ids)


def test_roundtrip_pair_check_estimates_two_requests_and_confirms_the_pair(
    monkeypatch,
):
    client, start = browser_client()
    monkeypatch.setattr(fli_api, "_search_results", fake_detail_results)
    path = start_search(client, type="roundtrip")
    initial = wait_for_final_state(client, path)
    assert initial["status"] == "done"
    before = initial["result"]

    # The search confirms one Lisbon pair on another roundtrip, so neither the
    # outbound nor the return day of this estimated pair was fetched alone.
    depart = start + timedelta(days=7)
    ret = depart + timedelta(days=2)
    out_index = before["axis"]["depart"].index(depart.isoformat())
    ret_index = before["axis"]["ret"].index(ret.isoformat())
    assert roundtrip_cell(before, "FRA", LISBON, out_index, ret_index)[0] == "estimate"
    pair = {"kind": "pair", "depart": depart.isoformat(), "ret": ret.isoformat()}

    estimate = client.get(deep_url(path, LISBON), query_string=pair)
    assert estimate.status_code == 200, estimate.get_json()
    choices = {
        item["kind"]: item["requests"] for item in estimate.get_json()["choices"]
    }
    assert choices == {"pair": 2}

    incomplete = {"kind": "pair", "depart": depart.isoformat()}
    assert (
        client.get(deep_url(path, LISBON), query_string=incomplete).status_code == 400
    )
    assert client.post(deep_url(path, LISBON), json=incomplete).status_code == 400

    revision = current_revision(client, path)
    response = client.post(deep_url(path, LISBON), json=pair)
    assert response.status_code == 202, response.get_json()
    after = wait_for_completion(client, path, LISBON, "done", newer_than=revision)

    assert roundtrip_cell(after, "FRA", LISBON, out_index, ret_index)[0] == "found"
    assert after["revision"] > before["revision"]


def test_roundtrip_pair_check_rejects_a_pair_the_date_rules_exclude(monkeypatch):
    from flight_search import web

    client, start = browser_client()
    fetches = []

    def transport(*args, **kwargs):
        fetches.append(args[:3])
        return fake_detail_results(*args, **kwargs)

    monkeypatch.setattr(fli_api, "_search_results", transport)
    path = start_search(client, type="roundtrip")
    initial = wait_for_final_state(client, path)
    assert initial["status"] == "done"
    before = initial["result"]
    out_index = before["axis"]["depart"].index(start.isoformat())
    late = start + timedelta(days=9)
    late_index = before["axis"]["ret"].index(late.isoformat())
    assert roundtrip_cell(before, "FRA", LISBON, out_index, late_index) == ["excluded"]
    fetched = len(fetches)
    worker = Mock()
    monkeypatch.setattr(web, "Thread", worker)

    for depart, ret in (
        (start + timedelta(days=2), start),  # return before departure
        (start, late),  # nine nights, outside the night limits
    ):
        pair = {"kind": "pair", "depart": depart.isoformat(), "ret": ret.isoformat()}
        estimate = client.get(deep_url(path, LISBON), query_string=pair)
        assert estimate.status_code == 400, (pair, estimate.get_data(as_text=True))
        assert estimate.get_json()["error"], pair
        started = client.post(deep_url(path, LISBON), json=pair)
        assert started.status_code == 400, (pair, started.get_data(as_text=True))
        assert started.get_json()["error"], pair

    worker.assert_not_called()
    assert len(fetches) == fetched
    assert LISBON not in client.get(path).get_json()["result"].get("actions", {})


# --- Review fixes of slice 8: error paths (LOG-DECISION-127), a failing job
# keeps what it fetched (LOG-DECISION-129), a late cancel (LOG-DECISION-130) ---


def finished_roundtrip(monkeypatch, transport=fake_detail_results):
    client, _ = browser_client()
    monkeypatch.setattr(fli_api, "_search_results", transport)
    path = start_search(client, type="roundtrip")
    initial = wait_for_final_state(client, path)
    assert initial["status"] == "done"
    return client, path, initial["result"]


def lisbon_pairs(snapshot):
    return [pair for pair in snapshot["pairs"] if pair["city_key"] == LISBON]


def lisbon_fetches(fail_at=None, block_at=None):
    """A transport that counts the Lisbon legs (out and return) once armed.

    Fetch number ``fail_at`` raises, fetch number ``block_at`` waits for
    ``release``.
    """
    state = {"armed": False, "count": 0}
    blocked, release = Event(), Event()

    def transport(origins, destinations, travel_date, *args, **kwargs):
        if state["armed"] and ("LIS",) in (tuple(origins), tuple(destinations)):
            state["count"] += 1
            if state["count"] == fail_at:
                raise RuntimeError("fake outage of a Lisbon fetch")
            if state["count"] == block_at:
                blocked.set()
                assert release.wait(8)
        return fake_detail_results(origins, destinations, travel_date, *args, **kwargs)

    return transport, state, blocked, release


def test_deep_search_start_answers_202_with_its_status_and_total(monkeypatch):
    # Guard (LOG-DECISION-127): the 202 body carries the server's total.
    client, path, _ = finished_roundtrip(monkeypatch)
    estimate = client.get(deep_url(path, LISBON)).get_json()["choices"]
    requests = {item["kind"]: item["requests"] for item in estimate}

    response = client.post(deep_url(path, LISBON), json={"kind": "all"})

    assert response.status_code == 202
    assert response.get_json() == {"status": "running", "total": requests["all"]}
    wait_for_completion(client, path, LISBON, "done")


def test_cancel_without_a_running_deep_search_answers_409(monkeypatch):
    # Guard (LOG-DECISION-127).
    client, path, _ = finished_roundtrip(monkeypatch)
    cancel_url = f"{deep_url(path, LISBON)}/cancel"

    idle = client.post(cancel_url)
    assert idle.status_code == 409
    assert idle.get_json()["error"]

    launch_all(client, path, LISBON)
    wait_for_completion(client, path, LISBON, "done")
    finished = client.post(cancel_url)
    assert finished.status_code == 409
    assert finished.get_json()["error"]


def test_deep_search_of_an_unknown_search_or_city_answers_404(monkeypatch):
    # Guard (LOG-DECISION-127).
    client, path, _ = finished_roundtrip(monkeypatch)
    unknown_search = "/api/searches/unknown"
    unknown_city = "city:XX:nowhere"

    for response in (
        client.get(deep_url(unknown_search, LISBON)),
        client.post(deep_url(unknown_search, LISBON), json={"kind": "all"}),
        client.post(f"{deep_url(unknown_search, LISBON)}/cancel"),
    ):
        assert response.status_code == 404
        assert response.get_json() == {"error": "Search not found."}
    for response in (
        client.get(deep_url(path, unknown_city)),
        client.post(deep_url(path, unknown_city), json={"kind": "all"}),
    ):
        assert response.status_code == 404
        assert response.get_json() == {"error": "City not found."}
    assert unknown_city not in client.get(path).get_json()["result"]["actions"]


def test_deep_search_with_a_missing_or_unknown_kind_answers_400(monkeypatch):
    # Guard (LOG-DECISION-127).
    client, path, _ = finished_roundtrip(monkeypatch)
    url = deep_url(path, LISBON)

    for response in (
        client.post(url, json={}),
        client.post(url, json={"kind": 3}),
        client.post(url, json={"kind": "everything"}),
        client.post(url, json=["all"]),
        client.post(url, data="kind=all", content_type="text/plain"),
        client.get(url, query_string={"kind": "all"}),
        client.get(url, query_string={"kind": "everything"}),
    ):
        assert response.status_code == 400, response.get_data(as_text=True)
        assert response.get_json()["error"]
    assert LISBON not in client.get(path).get_json()["result"]["actions"]


def test_roundtrip_cancel_keeps_the_pairs_fetched_so_far(monkeypatch):
    # Guard (LOG-DECISION-127): cancel of hin & zurück, not only of one-way.
    transport, state, blocked, release = lisbon_fetches(block_at=3)
    client, path, before = finished_roundtrip(monkeypatch, transport)
    state["armed"] = True

    launch_all(client, path, LISBON)
    try:
        assert blocked.wait(5)
        cancelled = client.post(f"{deep_url(path, LISBON)}/cancel")
        assert cancelled.status_code == 202
    finally:
        release.set()

    after = wait_for_completion(client, path, LISBON, "cancelled")
    assert after["revision"] > before["revision"]
    assert len(lisbon_pairs(after)) == len(lisbon_pairs(before)) + 1
    assert after["actions"][LISBON]["new"] >= 1


def test_failing_roundtrip_deep_search_keeps_what_it_fetched(monkeypatch):
    # LOG-DECISION-129: like a cancel, an error merges the fetches before it.
    transport, state, _, _ = lisbon_fetches(fail_at=4)
    client, path, before = finished_roundtrip(monkeypatch, transport)
    state["armed"] = True

    launch_all(client, path, LISBON)

    after = wait_for_completion(client, path, LISBON, "error")
    assert after["actions"][LISBON]["error"]
    # Fetches 1 and 2 are both days of one more pair; fetch 4 fails.
    assert after["revision"] > before["revision"]
    assert len(lisbon_pairs(after)) == len(lisbon_pairs(before)) + 1
    assert after["actions"][LISBON]["new"] >= 1


def test_cancel_after_the_last_fetch_reports_the_job_done(monkeypatch):
    # LOG-DECISION-130 (F7b): nothing was skipped, so the job is complete.
    from flight_search import web

    client, path, before = finished_roundtrip(monkeypatch)
    estimate = client.get(deep_url(path, LISBON)).get_json()["choices"]
    total = {item["kind"]: item["requests"] for item in estimate}["all"]
    cancel_url = f"{deep_url(path, LISBON)}/cancel"
    late = client.application.test_client()
    answers = []
    original = web._SearchRun.action_progress

    def progress_then_cancel(self, city_key, done):
        original(self, city_key, done)
        if done == total:
            answers.append(late.post(cancel_url).status_code)

    monkeypatch.setattr(web._SearchRun, "action_progress", progress_then_cancel)

    launch_all(client, path, LISBON)

    after = wait_for_completion(client, path, LISBON, "done")
    assert answers == [202]
    assert after["actions"][LISBON]["done"] == total
    assert len(lisbon_pairs(after)) > len(lisbon_pairs(before))


BARCELONA = "metro:barcelona"


def finished_oneway(monkeypatch, failing):
    """A one-way search over four days whose fetches fail where ``failing``
    names the destinations and the day: a batch, or one airport alone."""
    client, start = browser_client()
    days = [start + timedelta(days=offset) for offset in range(4)]

    def transport(origins, destinations, travel_date, *args, **kwargs):
        if (tuple(destinations), travel_date) in failing(days):
            raise RuntimeError("fake outage")
        return fake_detail_results(origins, destinations, travel_date, *args, **kwargs)

    monkeypatch.setattr(fli_api, "_search_results", transport)
    path = start_search(client, type="oneway", end=days[-1].isoformat())
    initial = wait_for_final_state(client, path)
    assert initial["status"] == "done"
    return client, path, initial


BATCH = ("BCN", "LIS", "PMI")


def test_failing_oneway_deep_search_goes_on_and_ends_done(monkeypatch):
    # Review fix F-c4715f1a (LOG-DECISION-127, -135): the search failed on
    # the first two days; the deep search repairs the first and fails again
    # on the second.
    client, path, initial = finished_oneway(
        monkeypatch,
        lambda days: {(BATCH, days[0]), (BATCH, days[1]), (("LIS",), days[1])},
    )
    before = initial["result"]["matrix"]["FRA"][LISBON]
    assert [cell[0] for cell in before[:4]] == ["failed", "failed", "found", "found"]

    launch_all(client, path, LISBON)
    after = wait_for_completion(client, path, LISBON, "done")

    action = after["actions"][LISBON]
    assert action["done"] == action["total"] == 4
    cells = after["matrix"]["FRA"][LISBON]
    assert [cell[0] for cell in cells[:4]] == ["found", "failed", "found", "found"]


def test_oneway_deep_searches_that_repair_every_failure_end_its_warning(
    monkeypatch,
):
    # Review fix F-0011e711: the warning follows the failures of the merged
    # result.
    client, path, initial = finished_oneway(
        monkeypatch, lambda days: {(BATCH, days[0])}
    )
    assert any("one-way requests failed" in w for w in initial["warnings"])

    for city in (BARCELONA, LISBON, PALMA):
        launch_all(client, path, city)
        wait_for_completion(client, path, city, "done")

    state = client.get(path).get_json()
    assert not any("one-way requests failed" in w for w in state["warnings"])
