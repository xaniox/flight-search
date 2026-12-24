"""An input that cannot be searched stops before any request and says why.

The command line prints the message, the browser shows it at the form field it
names (ADR 0012); options and form fields share their names (ADR 0007), so one
row covers both. Errors of destinations, airlines and the config file are
tested with these topics.
"""

from __future__ import annotations

import pytest
from cli_runs import MODES, fix_console, load_golden_airports, run_printed
from web_client import client_beside_cli

EVERY_DAY = "mon,tue,wed,thu,fri,sat,sun"
WEEKDAYS = "Use mon,tue,wed,thu,fri,sat,sun."
NINE = "FRA,STR,MUC,BER,HAM,CGN,DUS,NUE,LEJ"

# The changed inputs, the form field and the message.
SHARED = {
    "start-in-the-past": (
        {"start": "2027-01-14"},
        "start",
        "Start date is in the past.",
    ),
    "bad-start": (
        {"start": "05.03.2027"},
        "start",
        "Invalid date '05.03.2027': expected YYYY-MM-DD",
    ),
    "bad-end": (
        {"end": "07.03.2027"},
        "end",
        "Invalid date '07.03.2027': expected YYYY-MM-DD",
    ),
    "end-before-start": (
        {"end": "2027-03-04"},
        "end",
        "End date is before the start date.",
    ),
    # A value that looks like Rich markup is printed as it is.
    "unknown-weekday": (
        {"depart_days": "[/x]"},
        "depart_days",
        f"Unknown weekday '[/x]'. {WEEKDAYS}",
    ),
    "bad-time": (
        {"depart_after": "25:00"},
        "depart_after",
        "Invalid time '25:00': out of range",
    ),
    "depart-before-midnight": (
        {"depart_before": "00:00"},
        "depart_before",
        "A latest departure of 00:00 is not meaningful.",
    ),
    "depart-before-one": (
        {"depart_before": "00:30"},
        "depart_before",
        "A latest departure before 01:00 is not supported.",
    ),
    "empty-window": (
        {"depart_after": "18:00", "depart_before": "10:00"},
        "depart_before",
        (
            "Departure window crosses midnight or is empty: 18:00–10:00. "
            "Windows must stay inside one day."
        ),
    ),
    "no-origin": ({"origin": ""}, "origin", "At least one origin airport is required."),
    "unknown-origin": (
        {"origin": "FRA,XXQ"},
        "origin",
        "Unknown origin airport code XXQ.",
    ),
}
ROUNDTRIP = {
    "too-many-origins": (
        {"origin": NINE},
        "origin",
        (
            "At most 8 origin airports can be searched at once; "
            "Google accepts 14 airports per request."
        ),
    ),
    "unknown-return-day": (
        {"return_days": "someday"},
        "return_days",
        f"Unknown weekday 'someday'. {WEEKDAYS}",
    ),
    "max-below-min-nights": (
        {"min_nights": 3, "max_nights": 1},
        "max_nights",
        "Max. nights must not be less than min. nights.",
    ),
    "bad-return-time": (
        {"return_depart_after": "noon"},
        "return_depart_after",
        "Invalid time 'noon': expected HH or HH:MM",
    ),
    "arrive-before-midnight": (
        {"return_arrive_before": "00:00"},
        "return_arrive_before",
        "A latest arrival of 00:00 is not meaningful; use 23:59 for 'before midnight'.",
    ),
    "arrive-before-one": (
        {"return_arrive_before": "00:30"},
        "return_arrive_before",
        "A latest arrival before 01:00 is not supported.",
    ),
    "no-date-pair": (
        {"min_nights": 5, "max_nights": 5},
        None,
        "No departure and return dates in the range match the weekdays and nights.",
    ),
    "too-many-date-pairs": (
        {
            "end": "2037-03-05",
            "depart_days": EVERY_DAY,
            "return_days": EVERY_DAY,
            "min_nights": 0,
            "max_nights": 3000,
        },
        None,
        (
            "Date pairs (6464154) exceed the limit (100000). "
            "Narrow the date range or the nights."
        ),
    ),
}
ONEWAY = {
    "too-many-origins": (
        {"origin": f"{NINE},LCA,PFO"},
        "origin",
        "At most 10 origin airports can be searched at once.",
    ),
    "no-departure-day": (
        {"depart_days": "mon"},
        None,
        "No departure day in the range matches the weekdays.",
    ),
}
LISTS = {"origin", "dest", "depart_days", "return_days"}


@pytest.mark.parametrize(
    ("mode", "changes", "field", "message"),
    [
        pytest.param(mode, *row, id=f"{mode}-{name}")
        for mode, own in (("roundtrip", ROUNDTRIP), ("oneway", ONEWAY))
        for name, row in {**SHARED, **own}.items()
    ],
)
def test_an_invalid_input_is_named_on_the_command_line_and_at_its_field(
    cache_dir, capsys, monkeypatch, transport, mode, changes, field, message
):
    fix_console(monkeypatch, columns=1000)
    inputs = {
        "origin": "FRA",
        "start": "2027-03-05",
        "end": "2027-03-07",
        "dest": "PMI",
        **changes,
    }

    options = [f"--{name.replace('_', '-')}={value}" for name, value in inputs.items()]
    code, out, err = run_printed(capsys, mode, *options)
    assert (code, out) == (2, "")
    assert err.splitlines()[-1] == f"Error: {message}"

    client = client_beside_cli(monkeypatch, load_golden_airports())
    form = {
        name: [part for part in value.split(",") if part] if name in LISTS else value
        for name, value in inputs.items()
    }
    answer = client.post("/api/searches", json={"mode": mode, **form})
    assert answer.status_code == 400
    named = {"field": field} if field else {}
    assert answer.get_json() == {"error": message, **named}

    assert transport.calls == []


@pytest.mark.parametrize("field", ["depart_days", "return_days"])
def test_a_form_without_a_weekday_is_told_at_the_field(monkeypatch, transport, field):
    """On the command line an empty list is one that matches no day."""
    client = client_beside_cli(monkeypatch, load_golden_airports())

    answer = client.post("/api/searches", json={"dest": ["PMI"], field: []})

    assert answer.status_code == 400
    assert answer.get_json() == {
        "error": "At least one weekday is required.",
        "field": field,
    }
    assert transport.calls == []


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("option", "value"),
    [
        *(("--cache-ttl", value) for value in ("bogus", "-1h", "1e100h", "800000d")),
        # Only a positive age marks prices; 0 and off turn nothing off.
        *(("--stale-after", value) for value in ("bogus", "0", "off")),
    ],
)
def test_an_invalid_duration_names_its_option(
    cache_dir, capsys, transport, mode, option, value
):
    dates = ("--start", "2027-03-05", "--end", "2027-03-07")
    code, _, err = run_printed(
        capsys, mode, "--origin", "FRA", "--dest", "PMI", *dates, f"{option}={value}"
    )

    assert code == 2
    assert f"Error: {option} '{value}'" in err
    assert transport.calls == []
