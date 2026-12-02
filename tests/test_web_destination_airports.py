"""Individual destination airports in the start request of both browser modes.

LOG-DECISION-37: both web modes offer individual destination airports.
LOG-DECISION-02: they join the regions and countries, each IATA code once.
LOG-DECISION-05 / LOG-DECISION-41: they are fetched alone, per date (and
direction), not in the batches.
LOG-DECISION-90: ``add_dest`` of the config reaches the browser form.
"""

from collections import Counter
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from airport_factory import airport
from fake_flights import fake_detail_results
from test_web import start_search, wait_for_final_state

from flight_search import fli_api
from flight_search.config import KARLSRUHE, SearchSettings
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
            home=("FRA",),
            destination=destination or DestinationChoice(region="europe"),
            center=KARLSRUHE,
            settings=SearchSettings(),
            max_requests=200,
            max_candidates=4,
        ),
        configured_regions={},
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
        "regions": [],
        "countries": ["ES", "IT"],
        # BCN also belongs to Spain; LIS comes from an unselected country.
        "airports": ["BCN", "LIS"],
    }
    fetch = Mock(side_effect=fake_detail_results)
    monkeypatch.setattr(fli_api, "detail_results", fetch)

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


@pytest.mark.parametrize(
    ("airport_fields", "expected_groups"),
    [
        ({}, {("BCN", "PMI"), ("LIS",)}),
        ({"airports": []}, {("BCN", "PMI")}),
    ],
    ids=["omitted", "empty"],
)
def test_oneway_fetches_configured_added_airports_only_when_kept(
    monkeypatch, airport_fields, expected_groups
):
    configured = DestinationChoice(countries=frozenset({"ES"}), added_codes=("LIS",))
    client = client_for(run_search, configured)
    fetch = Mock(side_effect=fake_detail_results)
    monkeypatch.setattr(fli_api, "detail_results", fetch)

    path = start_search(
        client, type="oneway", regions=[], countries=["ES"], **airport_fields
    )
    state = wait_for_final_state(client, path)

    assert state["status"] == "done", state
    assert {
        tuple(sorted(call.args[1])) for call in fetch.call_args_list
    } == expected_groups


def test_roundtrip_fetches_chosen_airports_alone_beside_countries(monkeypatch):
    client = client_for(run_search)
    outbound = date.fromisoformat(
        client.get("/api/catalogs").get_json()["defaults"]["start"]
    )
    inbound = outbound + timedelta(days=2)
    fetch = Mock(side_effect=fake_detail_results)
    monkeypatch.setattr(fli_api, "detail_results", fetch)

    path = start_search(
        client,
        type="roundtrip",
        start=outbound.isoformat(),
        end=inbound.isoformat(),
        regions=[],
        countries=["ES", "IT"],
        airports=["BCN", "LIS"],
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
        client, runner, regions=[], countries=["ES"], airports=["bcn", "LIS"]
    )

    assert sorted(a.iata for a in request.destinations) == ["BCN", "LIS", "PMI"]
    assert request.explicit == frozenset({"BCN", "LIS"})


def test_configured_added_airports_are_form_defaults_that_stay_explicit_or_go():
    configured = DestinationChoice(countries=frozenset({"ES"}), added_codes=("LIS",))
    runner = Mock(return_value=SimpleNamespace(itineraries=list))
    client = client_for(runner, configured)
    catalog = client.get("/api/catalogs").get_json()
    defaults = catalog["defaults"]

    assert defaults["countries"] == ["ES"]
    assert defaults["airports"] == ["LIS"]
    assert "LIS" in {item["code"] for item in catalog["airports"]}

    kept = finished_request(
        client,
        runner,
        regions=defaults["regions"],
        countries=defaults["countries"],
        airports=defaults["airports"],
    )
    assert sorted(a.iata for a in kept.destinations) == ["BCN", "LIS", "PMI"]
    assert kept.explicit == frozenset({"LIS"})

    runner.reset_mock()
    removed = finished_request(
        client, runner, regions=[], countries=["ES"], airports=[]
    )
    assert sorted(a.iata for a in removed.destinations) == ["BCN", "PMI"]
    assert not removed.explicit


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
@pytest.mark.parametrize("airports", ["LIS", ["LIS", ""], [7]])
def test_start_and_estimate_reject_airports_that_are_no_list_of_codes(mode, airports):
    runner = Mock()
    client = client_for(runner)
    fields = {"type": mode, "countries": ["ES"], "airports": airports}

    start = client.post("/api/searches", json=fields)
    estimate = client.post("/api/estimate", json=fields)

    assert start.status_code == estimate.status_code == 400
    assert start.get_json() == estimate.get_json()
    error = start.get_json()["error"]
    # The field is known; the value is what is wrong.
    assert "airports" in error and "Unknown search field" not in error
    runner.assert_not_called()


def test_request_without_airports_keeps_the_configured_added_airport():
    """LOG-DECISION-142: an older tab sends no ``airports`` at all."""
    configured = DestinationChoice(countries=frozenset({"ES"}), added_codes=("LIS",))
    runner = Mock(return_value=SimpleNamespace(itineraries=list))
    client = client_for(runner, configured)

    request = finished_request(client, runner, regions=[], countries=["ES"])

    assert sorted(a.iata for a in request.destinations) == ["BCN", "LIS", "PMI"]
    assert request.explicit == frozenset({"LIS"})


DEST_PRESET = DestinationChoice(codes=("BCN", "LIS"))


def preset_fields(client, mode):
    defaults = client.get("/api/catalogs").get_json()["defaults"]
    [preset] = defaults["regions"]
    assert preset == defaults["configured_destination"]["id"]
    start = date.fromisoformat(defaults["start"])
    fields = {
        "type": mode,
        "start": start.isoformat(),
        "end": (start + timedelta(days=2)).isoformat(),
        "regions": [preset],
        "countries": [],
        "airports": [],
    }
    return fields, start


def test_roundtrip_fetches_codes_of_a_configured_dest_preset_alone(monkeypatch):
    """LOG-DECISION-138: the codes of a ``dest`` preset count as explicit."""
    runner = Mock(return_value=SimpleNamespace(itineraries=list))
    client = client_for(runner, DEST_PRESET)
    fields, start = preset_fields(client, "roundtrip")

    request = finished_request(client, runner, **fields)

    assert sorted(a.iata for a in request.destinations) == ["BCN", "LIS"]
    assert request.explicit == frozenset({"BCN", "LIS"})

    client = client_for(run_search, DEST_PRESET)
    fetch = Mock(side_effect=fake_detail_results)
    monkeypatch.setattr(fli_api, "detail_results", fetch)
    same_airports = {**fields, "regions": [], "airports": ["BCN", "LIS"]}
    estimate = client.post("/api/estimate", json=fields)
    assert estimate.status_code == 200, estimate.get_json()
    assert (
        estimate.get_json()
        == client.post("/api/estimate", json=same_airports).get_json()
    )

    state = wait_for_final_state(client, start_search(client, **fields))

    assert state["status"] == "done", state
    legs = Counter(
        (call.args[2], tuple(sorted(call.args[0])), tuple(sorted(call.args[1])))
        for call in fetch.call_args_list
        if call.kwargs.get("return_date") is None
    )
    friday, sunday = start, start + timedelta(days=2)
    assert legs == Counter(
        [
            (friday, ("FRA",), ("BCN",)),
            (friday, ("FRA",), ("LIS",)),
            (sunday, ("BCN",), ("FRA",)),
            (sunday, ("LIS",), ("FRA",)),
        ]
    )
    assert fetch.call_count == estimate.get_json()["requests"]


def test_oneway_fetches_codes_of_a_configured_dest_preset_alone(monkeypatch):
    """LOG-DECISION-138, guard: one-way already fetches the preset codes alone."""
    client = client_for(Mock(), DEST_PRESET)
    fields, start = preset_fields(client, "oneway")
    fetch = Mock(side_effect=fake_detail_results)
    monkeypatch.setattr(fli_api, "detail_results", fetch)

    estimate = client.post("/api/estimate", json=fields)

    assert estimate.status_code == 200, estimate.get_json()
    assert estimate.get_json()["requests"] == 2 * 3

    state = wait_for_final_state(client, start_search(client, **fields))

    assert state["status"] == "done", state
    assert Counter(
        (call.args[2], tuple(sorted(call.args[1]))) for call in fetch.call_args_list
    ) == Counter(
        (start + timedelta(days=offset), (code,))
        for offset in range(3)
        for code in ("BCN", "LIS")
    )
