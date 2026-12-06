from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import waitress
from airport_factory import airport
from test_web import start_search, wait_for_final_state

from flight_search import cli
from flight_search.config import BUILT_IN_REGIONS, KARLSRUHE, Region, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.roundtrip import RoundtripQuery
from flight_search.web import create_app

AIRPORTS = (
    airport("FRA", lat=50.03, lon=8.57),
    airport("STR", lat=48.69, lon=9.22),
    airport("BER", lat=52.36, lon=13.50),
    airport("SXB", "FR", lat=48.54, lon=7.63),
    airport("LIS", "PT", lat=38.77, lon=-9.13),
)


NEAR = Region(within_km=150)


def browser_with_target(choice, runner):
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
            destination=choice,
            center=KARLSRUHE,
            settings=SearchSettings(),
            max_requests=10,
            max_candidates=4,
        ),
        known_regions={**BUILT_IN_REGIONS, "near": NEAR},
        search_runner=runner,
        airport_loader=lambda *, include_small: AIRPORTS,
    ).test_client()


def test_configured_regions_and_countries_are_plain_form_defaults_that_unite():
    runner = Mock(return_value=SimpleNamespace(itineraries=list))
    client = browser_with_target(
        DestinationChoice(regions={"near": NEAR}, countries=frozenset({"DE"})), runner
    )
    defaults = client.get("/api/catalogs").get_json()["defaults"]
    assert (defaults["region"], defaults["countries"], defaults["dest"]) == (
        ["near"],
        ["DE"],
        [],
    )

    path = start_search(client, region=defaults["region"], countries=["DE", "PT"])
    state = wait_for_final_state(client, path)
    assert state["status"] == "done", state
    runner.assert_called_once()
    [request] = runner.call_args.args
    assert sorted(item.iata for item in request.destinations) == [
        "BER",
        "LIS",
        "STR",
        "SXB",
    ]


def test_without_a_configured_destination_the_form_opens_empty(
    monkeypatch, xdg_config_home
):
    serve = Mock()
    monkeypatch.setattr(waitress, "serve", serve)
    assert cli.main(["web"]) == 0
    client = serve.call_args.args[0].test_client()
    defaults = client.get("/api/catalogs").get_json()["defaults"]
    assert (defaults["region"], defaults["countries"], defaults["dest"]) == ([], [], [])
