"""Individual destination airports in the start request of both browser modes.

Both web modes offer individual destination airports. They join the regions
and countries, each IATA code once, and are fetched alone, per date (and
direction), not in the batches (ADR 0004). ``add_dest`` of the config reaches
the browser form.
"""

from collections import Counter
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from airport_factory import airport
from fake_flights import fake_detail_results, use_provider
from search_inputs import KARLSRUHE
from test_web import start_search, wait_for_final_state

from flight_search.config import BUILT_IN_REGIONS, EUROPE, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.roundtrip import RoundtripQuery
from flight_search.search import run_search
from flight_search.web import create_app

AIRPORTS = (
    airport("FRA", "DE", municipality="Frankfurt"),
    airport("BCN", "ES", municipality="Barcelona"),
    airport("PMI", "ES", municipality="Palma"),
    airport("CIA", "IT", municipality="Rome"),
    airport("FCO", "IT", municipality="Rome"),
    airport("LIS", "PT", municipality="Lisbon"),
)


def client_for(runner, destination=None):
    start = date.today() + timedelta(days=7)
    start += timedelta(days=(4 - start.weekday()) % 7)
    return create_app(
        RoundtripQuery(
            start=start.isoformat(),
            end=(start + timedelta(days=2)).isoformat(),
            depart_days=("fri",),
            return_days=("sun",),
            min_nights=2,
            max_nights=2,
            origins=("FRA",),
            destination=destination or DestinationChoice(regions={"europe": EUROPE}),
            center=KARLSRUHE,
            settings=SearchSettings(),
            max_requests=200,
            max_candidates=4,
        ),
        known_regions=BUILT_IN_REGIONS,
        search_runner=runner,
        airport_loader=lambda *, include_small: AIRPORTS,
        cache_enabled=False,
    ).test_client()


def finished_request(client, runner, **fields):
    path = start_search(client, **fields)
    state = wait_for_final_state(client, path)
    assert state["status"] == "done", state
    runner.assert_called_once()
    [request] = runner.call_args.args
    return request


def test_oneway_estimate_and_search_fetch_chosen_airports_alone_beside_countries(
    monkeypatch,
):
    client = client_for(Mock())
    start = date.fromisoformat(
        client.get("/api/catalogs").get_json()["defaults"]["start"]
    )
    days = [start + timedelta(days=offset) for offset in range(3)]
    fields = {
        "type": "oneway",
        "start": days[0].isoformat(),
        "end": days[-1].isoformat(),
        "region": [],
        "countries": ["ES", "IT"],
        # BCN also belongs to Spain; LIS comes from an unselected country.
        "dest": ["BCN", "LIS"],
    }
    fetch = Mock(side_effect=fake_detail_results)
    use_provider(monkeypatch, fetch)

    estimate = client.post("/api/estimate", json=fields)

    assert estimate.status_code == 200, estimate.get_json()
    assert estimate.get_json()["requests"] == 3 * len(days)
    fetch.assert_not_called()

    state = wait_for_final_state(client, start_search(client, **fields))

    assert state["status"] == "done", state
    assert Counter(
        (call.args[2], tuple(call.args[0]), tuple(sorted(call.args[1])))
        for call in fetch.call_args_list
    ) == Counter(
        (day, ("FRA",), codes)
        for day in days
        for codes in (("BCN",), ("LIS",), ("CIA", "FCO", "PMI"))
    )


def test_roundtrip_fetches_chosen_airports_alone_beside_countries(monkeypatch):
    client = client_for(run_search)
    outbound = date.fromisoformat(
        client.get("/api/catalogs").get_json()["defaults"]["start"]
    )
    inbound = outbound + timedelta(days=2)
    fetch = Mock(side_effect=fake_detail_results)
    use_provider(monkeypatch, fetch)

    path = start_search(
        client,
        type="roundtrip",
        start=outbound.isoformat(),
        end=inbound.isoformat(),
        region=[],
        countries=["ES", "IT"],
        dest=["BCN", "LIS"],
    )
    state = wait_for_final_state(client, path)

    assert state["status"] == "done", state
    legs = [
        (call.args[2], tuple(sorted(call.args[0])), tuple(sorted(call.args[1])))
        for call in fetch.call_args_list
        if call.kwargs.get("return_date") is None
    ]
    assert Counter(
        (day, origins, destinations)
        for day, origins, destinations in legs
        if {"BCN", "LIS"}.intersection(origins + destinations)
    ) == Counter(
        [
            (outbound, ("FRA",), ("BCN",)),
            (outbound, ("FRA",), ("LIS",)),
            (inbound, ("BCN",), ("FRA",)),
            (inbound, ("LIS",), ("FRA",)),
        ]
    )
    remaining_batch = ("CIA", "FCO", "PMI")
    assert (outbound, ("FRA",), remaining_batch) in legs
    assert (inbound, remaining_batch, ("FRA",)) in legs


def test_roundtrip_start_marks_chosen_airports_explicit_and_unites_them_once():
    runner = Mock(return_value=SimpleNamespace(itineraries=list))
    client = client_for(runner)

    request = finished_request(
        client, runner, region=[], countries=["ES"], dest=["bcn", "LIS"]
    )

    assert sorted(a.iata for a in request.destinations) == ["BCN", "LIS", "PMI"]
    assert request.explicit == frozenset({"BCN", "LIS"})


def test_default_airports_stay_explicit_when_sent_or_left_out_and_go_when_empty():
    default = DestinationChoice(countries=frozenset({"ES"}), codes=("LIS",))
    runner = Mock(return_value=SimpleNamespace(itineraries=list))
    client = client_for(runner, default)
    catalog = client.get("/api/catalogs").get_json()
    defaults = catalog["defaults"]

    assert defaults["countries"] == ["ES"]
    assert defaults["dest"] == ["LIS"]
    assert "LIS" in {item["code"] for item in catalog["airports"]}

    kept = finished_request(
        client,
        runner,
        region=defaults["region"],
        countries=defaults["countries"],
        dest=defaults["dest"],
    )
    assert sorted(a.iata for a in kept.destinations) == ["BCN", "LIS", "PMI"]
    assert kept.explicit == frozenset({"LIS"})

    runner.reset_mock()
    left_out = finished_request(client, runner, region=[], countries=["ES"])
    assert left_out.destinations == kept.destinations
    assert left_out.explicit == kept.explicit

    runner.reset_mock()
    removed = finished_request(client, runner, region=[], countries=["ES"], dest=[])
    assert sorted(a.iata for a in removed.destinations) == ["BCN", "PMI"]
    assert not removed.explicit


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
@pytest.mark.parametrize("dest", ["LIS", ["LIS", ""], [7]])
def test_start_and_estimate_reject_dest_that_is_no_list_of_codes(mode, dest):
    runner = Mock()
    client = client_for(runner)
    fields = {"type": mode, "countries": ["ES"], "dest": dest}

    start = client.post("/api/searches", json=fields)
    estimate = client.post("/api/estimate", json=fields)

    assert start.status_code == estimate.status_code == 400
    assert start.get_json() == estimate.get_json()
    error = start.get_json()["error"]
    # The field is known; the value is what is wrong.
    assert "dest" in error and "Unknown search field" not in error
    runner.assert_not_called()


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_the_warnings_of_the_plan_go_with_the_estimate_not_the_search(
    monkeypatch, mode
):
    # The browser shows them at the destination field before the search
    # (ADR 0016, decision 5); the rest of the choice is estimated and
    # searched, and the finished search does not repeat them.
    use_provider(monkeypatch, Mock(side_effect=fake_detail_results))
    client = client_for(lambda *args, **kwargs: SimpleNamespace(itineraries=list))
    fields = {"type": mode, "region": [], "countries": ["UK", "PT"], "dest": []}

    estimate = client.post("/api/estimate", json=fields)
    state = wait_for_final_state(client, start_search(client, **fields))

    assert estimate.status_code == 200, estimate.get_json()
    assert estimate.get_json()["warnings"] == ["Unknown country code: UK"]
    assert estimate.get_json()["requests"] > 0
    assert state["status"] == "done", state
    assert state["warnings"] == []


def test_the_catalogs_carry_the_words_of_the_core_for_an_unknown_code(monkeypatch):
    # The browser fills in the code and shows the core's text at the field
    # (ADR 0012), so its text and the warning of the plan are one.
    use_provider(monkeypatch, Mock(side_effect=fake_detail_results))
    client = client_for(Mock())
    templates = client.get("/api/catalogs").get_json()["unknown_code_messages"]
    fields = {
        "type": "roundtrip",
        "region": [],
        "countries": ["UK", "PT"],
        "airlines": ["LH", "XX"],
    }

    estimate = client.post("/api/estimate", json={**fields, "dest": ["ZZD"]})

    assert estimate.status_code == 200, estimate.get_json()
    assert sorted(estimate.get_json()["warnings"]) == sorted(
        [
            templates["airlines"].replace("{code}", "XX"),
            templates["countries"].replace("{code}", "UK"),
            templates["dest"].replace("{code}", "ZZD"),
        ]
    )
