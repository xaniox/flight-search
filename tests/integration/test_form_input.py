"""The search form: what it starts with, what its fields do, what it rejects.

The fields of the request body carry the names of the shareable link
(ADR 0007), and ``/api/catalogs`` sends the defaults under the same names. An
invalid search starts nothing; its answer sends the form field it concerns as
``field`` beside ``error``, an error without one field has none (ADR 0012).
Which values the core rejects, and in which words, is the core's test
(test_input_errors.py).
"""

from datetime import date, time, timedelta
from unittest.mock import Mock

import pytest
from airport_factory import airport
from cli_runs import TODAY
from fake_flights import direct_flight, fake_detail_results, use_provider
from web_client import finished_search, web_client

from flight_search.config import EUROPE, Region, SearchSettings
from flight_search.destinations import unknown_code_message
from flight_search.search_setup import unknown_airline_message
from flight_search.windows import DepartureWindow, ReturnWindow

AIRPORTS = (
    airport("FRA", municipality="Frankfurt"),
    airport("STR", municipality="Stuttgart"),
    airport("LIS", "PT", municipality="Lisbon"),
    airport("JFK", "US", "NA", municipality="New York"),
    airport("YYZ", "CA", "NA", municipality="Toronto"),
    airport("KEF", "IS", municipality="Reykjavik"),
)
REGIONS = {
    "europe": EUROPE,
    "transatlantic": Region(countries=frozenset({"US"})),
}


def form_client(**query):
    return web_client(airports=AIRPORTS, known_regions=REGIONS, query=query)


def test_the_catalogs_offer_the_choices_and_defaults_of_the_form():
    client = form_client(airline_codes=("LH",))

    response = client.get("/api/catalogs")

    assert response.status_code == 200
    catalogs = response.get_json()
    assert {item["code"] for item in catalogs["airports"]} == {
        item.iata for item in AIRPORTS
    }
    assert {
        "code": "FRA",
        "name": "FRA Airport",
        "city": "Frankfurt",
        "country": "DE",
    } in catalogs["airports"]
    assert catalogs["regions"] == ["europe", "transatlantic"]
    assert set(catalogs["countries"]) == {"DE", "PT", "US", "CA", "IS"}
    airlines = {item["code"]: item["name"] for item in catalogs["airlines"]}
    assert airlines["LH"]
    assert len(airlines) > 1
    defaults = catalogs["defaults"]
    assert defaults["origin"] == ["FRA"]
    assert defaults["airlines"] == ["LH"]
    # The form sends back what it got.
    estimate = client.post("/api/estimate", json={"mode": "roundtrip", **defaults})
    assert estimate.status_code == 200, estimate.get_json()


# A value for every field, each different from its default.
SHARED = {
    "origin": ["FRA", "STR"],
    "region": ["transatlantic"],
    "countries": ["PT"],
    "dest": ["YYZ"],
    "start": "2027-03-01",
    "end": "2027-03-17",
    "depart_days": ["thu"],
    "depart_after": "17",
    "depart_before": "21",
    "airlines": ["LH"],
    "allow_codeshare": True,
}
ROUNDTRIP_ONLY = {
    "return_days": ["sat", "mon", "wed"],
    "min_nights": 3,
    "max_nights": 5,
    "return_depart_after": "10",
    "return_arrive_before": "20",
}
THURSDAYS = {date(2027, 3, 4), date(2027, 3, 11)}


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_every_field_of_the_form_reaches_the_search(monkeypatch, mode):
    """The route, days and time bounds show in the requests to Google, the
    airline rule in the flights of the answer. That also names the currency and
    the adults of the server, which the page shows and a comparison starts from."""
    asked = {"out": [], "ret": []}

    def search(origins, destinations, day, restrictions, *_args, **_kwargs):
        away = "FRA" in origins
        asked["out" if away else "ret"].append(
            (set(origins), set(destinations), day, restrictions)
        )
        hour = 18 if away else 12

        def offer(number, seller, operator):
            return direct_flight(
                origins[0],
                destinations[0],
                f"{day}T{hour}:00",
                f"{day}T{hour + 2}:00",
                airline=(seller, seller),
                number=number,
                operating=(operator, operator),
            )

        return [offer("1", "LH", "LH"), offer("2", "LH", "TP"), offer("3", "TP", "TP")]

    use_provider(monkeypatch, search)
    client = form_client(settings=SearchSettings(currency="CHF", adults=2))
    fields = SHARED if mode == "oneway" else SHARED | ROUNDTRIP_ONLY
    defaults = client.get("/api/catalogs").get_json()["defaults"]
    assert defaults.keys() == (SHARED | ROUNDTRIP_ONLY).keys(), "a field is missing"
    assert not [name for name in fields if fields[name] == defaults[name]]

    _, result = finished_search(client, mode=mode, **fields)

    assert (result["currency"], result["adults"]) == ("CHF", 2)

    def together(requests):
        homes, places, days, bounds = zip(*requests, strict=True)
        return set().union(*homes), set().union(*places), set(days), set(bounds)

    home, abroad = {"FRA", "STR"}, {"LIS", "JFK", "YYZ"}
    evening = DepartureWindow(after=time(17), before=time(21)).restrictions()
    assert together(asked["out"]) == (home, abroad, THURSDAYS, {evening})
    if mode == "oneway":
        assert asked["ret"] == []
        options = result["options"]
    else:
        # Four nights on, the only return day within the nights.
        mondays = {day + timedelta(days=4) for day in THURSDAYS}
        daytime = ReturnWindow(depart_after=time(10), arrive_before=time(20))
        bounds = {daytime.restrictions()}
        assert together(asked["ret"]) == (abroad, home, mondays, bounds)
        options = result["outbound_choices"]["options"]
    assert {
        leg["flight_number"] for option in options.values() for leg in option["legs"]
    } == {"1", "2"}


def rejected(monkeypatch, fields, **query):
    """The one answer of estimate and start to an invalid body."""
    fetch = Mock(side_effect=fake_detail_results)
    use_provider(monkeypatch, fetch)
    client = form_client(**query)
    # The estimate goes first, so a body it accepts never starts a search.
    estimate = client.post("/api/estimate", json=fields)
    assert estimate.status_code == 400, estimate.get_json()
    start = client.post("/api/searches", json=fields)
    assert start.status_code == 400, start.get_json()
    assert start.get_json() == estimate.get_json()
    fetch.assert_not_called()
    return start.get_json()


@pytest.mark.parametrize(
    ("fields", "field", "named"),
    [
        # The shape of the body: a mistake of the sender, not of the user.
        ([], None, ""),
        ({"dest": "LIS"}, None, "dest"),
        ({"dest": ["LIS", ""]}, None, "dest"),
        ({"max_requests": 100}, None, "max_requests"),
        ({"mode": "oneway", "min_nights": 2}, None, "min_nights"),
        # What the user entered. The client shows only the text, so it carries
        # the warnings about the unknown codes that left a selection empty.
        ({"origin": []}, "origin", ""),
        (
            {"region": [], "countries": ["UK"]},
            "destination",
            unknown_code_message("country", "UK"),
        ),
        ({"region": ["europe", "nowhere"]}, "destination", "nowhere"),
        ({"min_nights": 3, "max_nights": 1}, "max_nights", ""),
        # Friday departures and Sunday returns with exactly zero nights.
        ({"min_nights": 0, "max_nights": 0}, None, ""),
        ({"airlines": ["XYZ"]}, "airlines", "XYZ"),
        ({"airlines": ["XX"]}, "airlines", unknown_airline_message("XX")),
        (
            {
                "mode": "oneway",
                "start": (TODAY - timedelta(days=1)).isoformat(),
                "end": (TODAY + timedelta(days=2)).isoformat(),
            },
            "start",
            "",
        ),
    ],
    ids=[
        "no-object",
        "text-for-a-list",
        "empty-list-entry",
        "unknown-field",
        "field-of-the-other-mode",
        "no-origin",
        "only-an-unknown-country",
        "unknown-region",
        "nights-reversed",
        "no-date-pair",
        "malformed-airline",
        "only-an-unknown-airline",
        "past-start",
    ],
)
def test_an_invalid_input_starts_nothing_and_names_its_form_field(
    monkeypatch, fields, field, named
):
    answer = rejected(monkeypatch, fields)

    assert answer.get("field") == field
    assert answer["error"]
    assert named in answer["error"]


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_an_invalid_setting_of_the_server_has_no_form_field(monkeypatch, mode):
    """The form does not show the number of adults, so the text names it alone."""
    answer = rejected(monkeypatch, {"mode": mode}, settings=SearchSettings(adults=0))
    assert answer.keys() == {"error"}
    assert answer["error"].startswith("adults: ")
