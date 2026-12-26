"""A deep search looks at one city of a finished browser search more closely.

A round trip confirms the ``next`` date pairs, ``all`` of them or one ``pair``;
one-way asks for each airport alone on ``all`` days. It fetches only what is
missing, leaves the other cities alone and merges what it found into the
result (docs/behaviour.md, Deep search). The jobs of several cities run side
by side (ADR 0009). What a later search finds in the cache is in
test_cache.py.
"""

from dataclasses import replace
from datetime import date, time, timedelta
from threading import Event

import pytest
from airport_factory import airport
from fake_flights import fake_detail_results
from recorded_searches import BARCELONA, LISBON, PALMA
from search_inputs import AIRPORTS, next_friday
from web_client import (
    deep_url,
    finished_search,
    launch_all,
    start_search,
    wait_for_completion,
    wait_for_final_state,
    web_client,
)

from flight_search.windows import DepartureWindow

# The batch of a search over the airports of ``search_inputs.AIRPORTS``.
BATCH = ("BCN", "LIS", "PMI")


def estimates(client, path, city=LISBON, **pair) -> dict:
    """The requests of each deep search the dialog offers for the city."""
    answer = client.get(deep_url(path, city), query_string=pair)
    assert answer.status_code == 200, answer.get_json()
    return {item["kind"]: item["requests"] for item in answer.get_json()["choices"]}


def deep_search(client, path, city=LISBON, **body) -> dict:
    """The result after a deep search of the city that ended well."""
    response = client.post(deep_url(path, city), json=body)
    assert response.status_code == 202, response.get_json()
    return wait_for_completion(client, path, city, "done")


def pairs_of(result, city=LISBON) -> list[dict]:
    return [pair for pair in result["pairs"] if pair["city_key"] == city]


def cells_of(result, city=LISBON) -> dict:
    """The price cells from Frankfurt by departure and return day."""
    axis = result["axis"]
    rows = result["matrix"]["FRA"]["pairs"][city]
    return {
        (axis["depart"][out], axis["ret"][ret]): rows[out].get(str(ret), ["empty"])
        for out, columns in enumerate(axis["return_columns"])
        for ret in columns
    }


# --- The round trip ----------------------------------------------------------


def test_next_confirms_the_cheapest_open_pairs_of_that_city_only(transport):
    """As many as the search confirms per city, here two of five weekends."""
    end = next_friday() + timedelta(days=30)
    client = web_client(query={"end": end.isoformat(), "per_city": 2})
    path, before = finished_search(client)
    open_pairs = {
        days: cell[1] for days, cell in cells_of(before).items() if cell[0] != "found"
    }
    assert len(open_pairs) == 3
    assert before["pending"][LISBON]["low"] == min(open_pairs.values())
    [estimate] = [n for kind, n in estimates(client, path).items() if kind == "next"]
    sent = len(transport.calls)

    after = deep_search(client, path, kind="next")

    assert len(transport.calls) - sent == estimate == 4
    known_ids = {pair["id"] for pair in pairs_of(before)}
    new = {
        (pair["depart_date"], pair["return_date"]): pair["total"]
        for pair in pairs_of(after)
        if pair["id"] not in known_ids
    }
    assert new.keys() == set(sorted(open_pairs, key=lambda days: open_pairs[days])[:2])
    for days, total in new.items():
        assert cells_of(after)[days] == ["found", total]
    # A flight of a new pair can be booked like the others.
    choices = after["outbound_choices"]
    [group] = [
        group
        for group in choices["outbound_groups"]
        if (group["city_key"], group["date"]) == (LISBON, min(new)[0])
    ]
    for out in group["options"]:
        for back in choices["returns_by_outbound"][out]:
            link = client.get(f"{path}/booking?outbound={out}&return={back['id']}")
            assert link.status_code == 302

    # The rest of the result stays, down to the ids of an open selection.
    assert after["revision"] > before["revision"]
    for field in ("v", "mode", "query", "origins", "axis", "per_city"):
        assert after[field] == before[field], field
    for city in (BARCELONA, PALMA):
        assert pairs_of(after, city) != []
        assert [pair["id"] for pair in pairs_of(after, city)] == [
            pair["id"] for pair in pairs_of(before, city)
        ]
        assert cells_of(after, city) == cells_of(before, city)
        assert after["pending"][city] == before["pending"][city]
    known = before["outbound_choices"]["options"].keys()
    assert known < choices["options"].keys()

    last = deep_search(client, path, kind="next")
    assert LISBON not in last["pending"]
    assert len(pairs_of(last)) == 5


def test_all_days_confirms_every_pair_and_fetches_no_day_twice(transport):
    """Also a pair without an estimate, since discovery saw no flight that day."""
    start = next_friday()

    def discovery_misses_lisbon(origins, destinations, day, *args, **kwargs):
        if day == start and tuple(destinations) == BATCH:
            destinations = [code for code in destinations if code != "LIS"]
        return fake_detail_results(origins, destinations, day, *args, **kwargs)

    transport.answer = discovery_misses_lisbon
    # Each Friday goes with two return days, so pairs share their outbound.
    client = web_client(query={"return_days": ("sat", "sun"), "min_nights": 1})
    path, before = finished_search(client)
    missed = (start.isoformat(), (start + timedelta(days=2)).isoformat())
    assert cells_of(before)[missed] == ["empty"]
    estimate = estimates(client, path)["all"]
    sent = len(transport.calls)

    after = deep_search(client, path, kind="all")

    assert {cell[0] for cell in cells_of(after).values()} == {"found"}
    assert len(pairs_of(after)) == len(cells_of(after)) == 6
    # Three outbound and six return days, less those of the confirmed pair.
    assert len(transport.calls) - sent == estimate == 7
    alone = [call for call in transport.calls if ("LIS",) in call[:2]]
    assert len(alone) == len(set(alone)) == 9
    for city in (BARCELONA, PALMA):
        assert cells_of(after, city) == cells_of(before, city)

    assert estimates(client, path) == {"all": 0}
    again = deep_search(client, path, kind="all")
    assert again["pairs"] == after["pairs"]
    assert len(transport.calls) - sent == estimate


def test_a_pair_check_confirms_one_estimated_cell(transport):
    client = web_client()
    path, before = finished_search(client)
    days = next(d for d, cell in cells_of(before).items() if cell[0] == "estimate")
    pair = {"kind": "pair", "depart": days[0], "ret": days[1]}
    assert estimates(client, path, **pair) == {"pair": 2}

    response = client.post(deep_url(path, LISBON), json=pair)

    assert response.status_code == 202, response.get_json()
    # The browser counts the progress against this total.
    assert response.get_json() == {"status": "running", "total": 2}
    after = wait_for_completion(client, path, LISBON, "done")
    assert cells_of(after)[days][0] == "found"
    assert cells_of(after) == cells_of(before) | {days: cells_of(after)[days]}


def test_a_pair_check_refuses_a_pair_outside_the_date_rules(transport):
    client = web_client()
    path, before = finished_search(client)
    sent = len(transport.calls)
    start = next_friday()

    def day(offset):
        return (start + timedelta(days=offset)).isoformat()

    assert (day(0), day(9)) not in cells_of(before)
    for pair in (
        {"depart": day(0)},  # no return
        {"depart": day(2), "ret": day(0)},  # return before departure
        {"depart": day(0), "ret": day(9)},  # nine nights, outside the limits
    ):
        body = {"kind": "pair", **pair}
        for answer in (
            client.get(deep_url(path, LISBON), query_string=body),
            client.post(deep_url(path, LISBON), json=body),
        ):
            assert answer.status_code == 400, pair
            assert answer.get_json()["error"], pair

    assert len(transport.calls) == sent
    assert LISBON not in client.get(path).get_json()["result"]["actions"]


def test_the_next_deep_search_sends_nothing_for_cached_flights(tmp_path, transport):
    """The estimate is the most a deep search sends to Google (ADR 0005)."""
    client = web_client(cache_dir=tmp_path)
    first, second = (finished_search(client)[0] for _ in range(2))

    def sent_by_next(path):
        sent = len(transport.calls)
        assert len(pairs_of(deep_search(client, path, kind="next"))) == 2
        return len(transport.calls) - sent

    assert sent_by_next(first) == 2
    # The other search offers the same pair, which is in the cache by now.
    assert sent_by_next(second) == 0


def test_a_deep_search_keeps_a_time_window_to_its_direction(transport):
    """Google filters by the window, so the wrong direction would lose flights."""
    client = web_client()
    path, _ = finished_search(client, depart_after="17")
    bounds = {"out": set(), "ret": set()}

    def recorded(origins, destinations, day, restrictions, *args, **kwargs):
        direction = "out" if tuple(destinations) == ("LIS",) else "ret"
        bounds[direction].add(restrictions)
        return fake_detail_results(
            origins, destinations, day, restrictions, *args, **kwargs
        )

    transport.answer = recorded

    deep_search(client, path, kind="all")

    assert bounds == {
        "out": {DepartureWindow(after=time(17)).restrictions()},
        "ret": {None},
    }


def test_a_deep_search_works_for_a_city_with_a_slash_in_its_name(transport):
    montpellier = airport("MPL", "FR", municipality="Montpellier/Méditerranée")
    client = web_client(airports=(*AIRPORTS, montpellier))
    path, before = finished_search(client)
    [city] = [key for key in before["pending"] if "/" in key]

    after = deep_search(client, path, city, kind="next")

    assert len(pairs_of(after, city)) == len(pairs_of(before, city)) + 1


# --- One-way, and two cities at the same time --------------------------------


def oneway_days(count=4) -> list[date]:
    return [next_friday() + timedelta(days=offset) for offset in range(count)]


def finished_oneway(client):
    """The path and the last state of a one-way search over four days."""
    path = start_search(client, mode="oneway", end=oneway_days()[-1].isoformat())
    state = wait_for_final_state(client, path)
    assert state["status"] == "done", state
    return path, state


def test_parallel_jobs_keep_both_city_updates_when_one_is_cancelled(transport):
    blocked, release = Event(), Event()
    client, start = web_client(), next_friday()

    def cheaper_alone(origins, destinations, day, *args, **kwargs):
        rows = fake_detail_results(origins, destinations, day, *args, **kwargs)
        if tuple(destinations) == ("LIS",) and day > start:
            blocked.set()
            assert release.wait(8)
        if len(destinations) == 1:
            rows = [replace(row, price=row.price - 25) for row in rows]
        return rows

    transport.answer = cheaper_alone
    path, state = finished_oneway(client)
    before = state["result"]
    assert estimates(client, path) == {"all": 4}

    launch_all(client, path, LISBON)
    try:
        assert blocked.wait(5)
        running = client.get(path).get_json()["result"]
        action = running["actions"][LISBON]
        assert (action["status"], action["done"], action["total"]) == ("running", 1, 4)
        assert running["matrix"] == before["matrix"]
        twice = client.post(deep_url(path, LISBON), json={"kind": "all"})
        assert twice.status_code == 409

        with_palma = deep_search(client, path, PALMA, kind="all")
        assert with_palma["revision"] > before["revision"]

        cancelled = client.post(f"{deep_url(path, LISBON)}/cancel")
        assert cancelled.status_code == 202
    finally:
        release.set()

    after = wait_for_completion(client, path, LISBON, "cancelled")
    assert after["revision"] > with_palma["revision"]
    cells, previous = after["matrix"]["FRA"], before["matrix"]["FRA"]
    for city in (LISBON, PALMA):
        assert cells[city][0] == ["found", previous[city][0][1] - 25]
    assert cells[BARCELONA] == previous[BARCELONA]


def fail_oneway(transport, *failing):
    """Fail the requests for exactly these (destinations, day)."""

    def answer(origins, destinations, day, *args, **kwargs):
        if (tuple(destinations), day) in failing:
            raise RuntimeError("fake outage")
        return fake_detail_results(origins, destinations, day, *args, **kwargs)

    transport.answer = answer


def test_a_oneway_deep_search_goes_on_after_a_failed_day(transport):
    first, second, *_ = oneway_days()
    fail_oneway(transport, (BATCH, first), (BATCH, second), (("LIS",), second))
    client = web_client()
    path, state = finished_oneway(client)

    def lisbon(result):
        return [cell[0] for cell in result["matrix"]["FRA"][LISBON]]

    assert lisbon(state["result"]) == ["failed", "failed", "found", "found"]

    after = deep_search(client, path, kind="all")

    action = after["actions"][LISBON]
    assert action["done"] == action["total"] == 4
    assert lisbon(after) == ["found", "failed", "found", "found"]
    assert estimates(client, path) == {"all": 1}


def test_deep_searches_that_repair_every_failure_end_the_warning(transport):
    fail_oneway(transport, (BATCH, oneway_days()[0]))
    client = web_client()
    path, state = finished_oneway(client)
    assert len(state["warnings"]) == 1

    for city in (BARCELONA, LISBON, PALMA):
        deep_search(client, path, city, kind="all")

    assert client.get(path).get_json()["warnings"] == []


# --- Cancel, failure and wrong requests --------------------------------------


@pytest.mark.parametrize("end", ["cancelled", "error"])
def test_a_deep_search_that_ends_early_keeps_the_pairs_it_fetched(transport, end):
    """Its requests are spent (ADR 0009). The first two are both days of one
    pair, the third is under way at the cancel or fails."""
    client = web_client()
    path, before = finished_search(client)
    blocked, release = Event(), Event()
    asked = []

    def third_request(origins, destinations, *args, **kwargs):
        asked.append(destinations)
        if len(asked) == 3:
            if end == "error":
                raise RuntimeError("fake outage")
            blocked.set()
            assert release.wait(8)
        return fake_detail_results(origins, destinations, *args, **kwargs)

    transport.answer = third_request

    launch_all(client, path, LISBON)
    if end == "cancelled":
        try:
            assert blocked.wait(5)
            answer = client.post(f"{deep_url(path, LISBON)}/cancel")
            assert answer.status_code == 202
        finally:
            release.set()

    after = wait_for_completion(client, path, LISBON, end)
    assert len(asked) == 3
    assert after["revision"] > before["revision"]
    assert len(pairs_of(after)) == len(pairs_of(before)) + 1
    action = after["actions"][LISBON]
    assert action["new"] >= 1
    if end == "error":
        assert "fake outage" in action["error"]


def test_a_cancel_during_the_last_request_reports_the_job_done(transport):
    """Nothing was skipped, so the job is complete."""
    client = web_client()
    path, _ = finished_search(client)
    total = estimates(client, path)["all"]
    late = client.application.test_client()
    asked, answers = [], []

    def cancel_in_the_last_request(origins, destinations, *args, **kwargs):
        asked.append(destinations)
        if len(asked) == total:
            cancelled = late.post(f"{deep_url(path, LISBON)}/cancel")
            answers.append(cancelled.status_code)
        return fake_detail_results(origins, destinations, *args, **kwargs)

    transport.answer = cancel_in_the_last_request

    after = deep_search(client, path, kind="all")

    assert answers == [202]
    assert after["actions"][LISBON]["done"] == total
    assert len(pairs_of(after)) == 3


def test_wrong_requests_are_refused_and_start_nothing(transport):
    client = web_client()
    path, _ = finished_search(client)
    sent = len(transport.calls)
    url, cancel = deep_url(path, LISBON), f"{deep_url(path, LISBON)}/cancel"
    nowhere, no_search = deep_url(path, "city:XX:nowhere"), "/api/searches/unknown"

    for answer in (
        client.post(url, json={}),
        client.post(url, json={"kind": 3}),
        client.post(url, json={"kind": "everything"}),
        client.post(url, json=["all"]),
        client.post(url, data="kind=all", content_type="text/plain"),
        client.get(url, query_string={"kind": "all"}),
    ):
        assert answer.status_code == 400, answer.get_data(as_text=True)
        assert answer.get_json()["error"]
    for answer in (
        client.get(nowhere),
        client.post(nowhere, json={"kind": "all"}),
        client.get(deep_url(no_search, LISBON)),
        client.post(deep_url(no_search, LISBON), json={"kind": "all"}),
        client.post(f"{deep_url(no_search, LISBON)}/cancel"),
    ):
        assert answer.status_code == 404
        assert answer.get_json()["error"]
    assert client.post(cancel).status_code == 409

    assert client.get(path).get_json()["result"]["actions"] == {}
    assert len(transport.calls) == sent
    deep_search(client, path, kind="next")
    assert client.post(cancel).status_code == 409
