"""Flight IDs agree across search entry points."""

import pytest
from cli_runs import MODES, load_golden_airports, run_json, timetable, weekend_args
from fake_flights import direct_flight, flight_option, timed_leg
from web_client import client_beside_cli, finished_search

OUTBOUND_ID = "A3803@2027-03-05+OA90@2027-03-06+LH12"
RETURN_ID = "LH92@2027-03-07"


@pytest.mark.parametrize("mode", MODES)
def test_search_json_and_browser_use_the_same_flight_id(
    cache_dir, capsys, monkeypatch, transport, mode
):
    """The first and overnight departures name their local days in both modes."""
    outbound = flight_option(
        [
            timed_leg(
                "FRA",
                "ATH",
                "2027-03-05T20:00",
                "2027-03-05T23:40",
                ("A3", "Aegean Airlines"),
                "803",
            ),
            timed_leg(
                "ATH",
                "FCO",
                "2027-03-06T08:00",
                "2027-03-06T09:00",
                ("OA", "Olympic Air"),
                "90",
            ),
            timed_leg(
                "FCO", "PMI", "2027-03-06T10:00", "2027-03-06T12:00", number="12"
            ),
        ]
    )
    inbound = direct_flight(
        "PMI", "FRA", "2027-03-07T18:00", "2027-03-07T20:20", number="92"
    )
    transport.answer = timetable(outbound, inbound)
    client = client_beside_cli(monkeypatch, load_golden_airports())

    payload = run_json(capsys, cache_dir, *weekend_args(mode, "--dest", "PMI"))
    _, browser = finished_search(
        client,
        mode=mode,
        origin=["FRA"],
        start="2027-03-05",
        end="2027-03-07",
        depart_days=["fri"],
        region=[],
        dest=["PMI"],
    )

    [hit] = payload["results"]
    if mode == "oneway":
        [browser_id] = browser["options"]
        assert (hit["outbound"].get("flight"), browser_id) == (OUTBOUND_ID, OUTBOUND_ID)
    else:
        [pair] = browser["pairs"]
        assert (
            hit["outbound"].get("flight"),
            hit["return"].get("flight"),
            pair["id"],
        ) == (OUTBOUND_ID, RETURN_ID, f"{OUTBOUND_ID},{RETURN_ID}")
