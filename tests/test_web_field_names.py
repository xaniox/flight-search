"""The JSON API names its fields like the shareable link.

The request body of ``/api/estimate`` and ``/api/searches`` and the defaults of
``/api/catalogs`` use ``origin``, ``airlines``, ``region``, ``countries`` and
``dest``; ``web.py`` translates them to the core's names. An old name is not
read: a body with one is rejected instead of searching with the configured
destination behind the sender's back.
"""

from unittest.mock import Mock

import pytest
from fake_flights import use_provider
from test_web import app_for
from test_web_destination_airports import DEST_PRESET, client_for

OLD_NAMES = {
    "from": ["FRA"],
    "origins": ["FRA"],
    "airline_codes": ["LH"],
    "regions": ["europe"],
    "airports": ["LIS"],
}


def rejected(client, fields):
    # The estimate goes first, so a body it accepts never starts a search.
    estimate = client.post("/api/estimate", json=fields)
    assert estimate.status_code == 400, estimate.get_json()
    start = client.post("/api/searches", json=fields)
    assert start.status_code == 400, start.get_json()
    assert estimate.get_json() == start.get_json()
    return start.get_json()


@pytest.fixture
def fetch(monkeypatch):
    """A one-way search fetches through fli_api, not the runner: no flights."""
    fetch = Mock(side_effect=AssertionError("A rejected body must not fetch"))
    use_provider(monkeypatch, fetch)
    return fetch


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
@pytest.mark.parametrize("name", OLD_NAMES)
def test_old_field_names_are_unknown_search_fields(fetch, mode, name):
    """An old name gets 400 and starts nothing."""
    runner = Mock()
    client = app_for(runner).test_client()

    answer = rejected(client, {"type": mode, name: OLD_NAMES[name]})

    assert answer["error"] == f"Unknown search field: {name}."
    runner.assert_not_called()
    fetch.assert_not_called()


def test_max_requests_is_an_unknown_search_field(fetch):
    """``max_requests`` is no field of the request body."""
    runner = Mock()
    client = app_for(runner).test_client()

    answer = rejected(client, {"type": "roundtrip", "max_requests": 100})

    assert answer["error"] == "Unknown search field: max_requests."
    runner.assert_not_called()
    fetch.assert_not_called()


@pytest.mark.parametrize(
    "destination", [None, DEST_PRESET], ids=["region", "configured-preset"]
)
def test_catalog_defaults_are_a_valid_request_body(destination):
    """``defaults`` holds exactly the
    fields of the request body, also with a configured destination preset."""
    client = client_for(Mock(), destination)
    defaults = client.get("/api/catalogs").get_json()["defaults"]

    estimate = client.post("/api/estimate", json={"type": "roundtrip", **defaults})

    assert estimate.status_code == 200, estimate.get_json()


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_invalid_airline_code_is_reported_under_the_api_field_name(fetch, mode):
    """An invalid airline code names the field ``airlines`` of the API."""
    runner = Mock()
    client = app_for(runner).test_client()

    answer = rejected(client, {"type": mode, "airlines": ["XYZ"]})

    assert answer["error"] == (
        "airlines entry 'XYZ' is not an airline code (two letters or digits)."
    )
    runner.assert_not_called()


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_an_unknown_region_is_reported_at_the_destination_field(fetch, mode):
    """The error names the known regions; nothing is searched."""
    runner = Mock()
    client = app_for(runner).test_client()

    answer = rejected(client, {"type": mode, "region": ["europe", "nowhere"]})

    assert answer == {
        "error": "Unknown region nowhere. Known regions: europe, transatlantic.",
        "field": "destination",
    }
    runner.assert_not_called()
