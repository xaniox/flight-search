"""A rejected search names the form field it concerns.

web.py maps the query field of the core error to the name of
the form field and sends it as ``field`` beside ``error``; without a field the
answer has none. Estimate and start answer alike. ``origins`` → ``origin``;
the one field ``destination`` stands for the whole destination picker.
"""

from datetime import date, timedelta
from unittest.mock import Mock

import pytest
from test_web import app_for


def answers(fields):
    runner = Mock()
    client = app_for(runner).test_client()
    estimate = client.post("/api/estimate", json=fields)
    start = client.post("/api/searches", json=fields)
    runner.assert_not_called()
    assert estimate.status_code == start.status_code == 400
    assert estimate.get_json() == start.get_json()
    return start.get_json()


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_missing_origin_is_reported_at_the_origin_field(mode):
    assert answers({"type": mode, "origin": []}) == {
        "error": "At least one origin airport is required.",
        "field": "origin",
    }


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
@pytest.mark.parametrize(
    ("countries", "error"),
    [
        ([], "No destination airports selected."),
        # The client shows only the text, so it carries the warnings.
        (["UK"], "No destination airports selected. Unknown country code: UK."),
    ],
    ids=["empty", "unknown-code"],
)
def test_missing_destination_is_reported_at_the_destination_field(
    mode, countries, error
):
    answer = answers({"type": mode, "region": [], "countries": countries, "dest": []})
    assert answer == {"error": error, "field": "destination"}


def test_nights_error_is_reported_at_the_max_nights_field():
    answer = answers({"type": "roundtrip", "min_nights": 3, "max_nights": 1})
    assert answer == {
        "error": "Max. nights must not be less than min. nights.",
        "field": "max_nights",
    }


def test_past_start_is_reported_at_the_start_field():
    yesterday = date.today() - timedelta(days=1)
    answer = answers(
        {
            "type": "oneway",
            "start": yesterday.isoformat(),
            "end": (yesterday + timedelta(days=3)).isoformat(),
        }
    )
    assert answer == {"error": "Start date is in the past.", "field": "start"}


def test_error_of_several_fields_has_no_field():
    # Friday departures, Sunday returns, exactly zero nights: no date pair.
    answer = answers({"type": "roundtrip", "min_nights": 0, "max_nights": 0})
    assert answer == {
        "error": "No departure and return dates in the range match "
        "the weekdays and nights."
    }
