"""The days a search covers: range, weekdays and nights of the command line and
the dates the browser form opens with. How many date pairs a long range has is
tested in ``unit/test_dates.py``."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from cli_runs import load_golden_airports, run_json, run_printed
from web_client import client_from_cli, start_search, wait_for_final_state

from flight_search import cli, web

# Friday 5 March to Tuesday 16 March 2027.
RANGE = ("--start", "2027-03-05", "--end", "2027-03-16")


def test_weekdays_and_nights_choose_the_date_pairs_inside_the_range(cache_dir, capsys):
    code, _, err = run_printed(
        capsys,
        *("roundtrip", "--origin", "FRA", "--dest", "PMI", *RANGE, "--dry-run"),
        *("--depart-days", "fri,SATURDAY,mon", "--return-days", "sun,mon"),
        *("--min-nights", "2", "--max-nights", "3"),
    )

    assert code == 0
    # Not Saturday to Sunday, one night; nor from Monday 15, back after the range.
    assert [line.strip() for line in err.splitlines() if "→" in line] == [
        "2027-03-05 → 2027-03-07 (2 nights)",
        "2027-03-05 → 2027-03-08 (3 nights)",
        "2027-03-06 → 2027-03-08 (2 nights)",
        "2027-03-12 → 2027-03-14 (2 nights)",
        "2027-03-12 → 2027-03-15 (3 nights)",
        "2027-03-13 → 2027-03-15 (2 nights)",
    ]


@pytest.mark.parametrize(
    ("options", "days"),
    [
        (("--end", "2027-03-07"), {5, 6, 7}),
        (("--depart-days", "sat,sun"), {6, 7, 13, 14}),
    ],
    ids=["every-day", "weekdays"],
)
def test_oneway_searches_every_day_of_the_range_or_the_chosen_weekdays(
    cache_dir, capsys, transport, options, days
):
    args = ("oneway", "--origin", "FRA", "--dest", "PMI", *RANGE)
    run_json(capsys, cache_dir, *args, *options)

    assert transport.days == {date(2027, 3, day) for day in days}


def test_a_server_that_runs_for_days_keeps_its_dates_current(monkeypatch, transport):
    """The form and a search that leaves the dates out start today."""
    today = date(2040, 1, 4)

    class Clock(date):
        @classmethod
        def today(cls):
            return today

    monkeypatch.setattr(cli, "date", Clock)
    monkeypatch.setattr(web, "date", Clock)
    client = client_from_cli(monkeypatch, airports=load_golden_airports())

    def shown() -> tuple[date, date]:
        defaults = client.get("/api/catalogs").get_json()["defaults"]
        return (
            date.fromisoformat(defaults["start"]),
            date.fromisoformat(defaults["end"]),
        )

    start, end = shown()
    assert start == date(2040, 1, 4) < end

    today = date(2040, 1, 5)
    assert shown() == (today, end + timedelta(days=1))

    every_day = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    path = start_search(
        client, mode="oneway", origin=["FRA"], dest=["PMI"], depart_days=every_day
    )
    state = wait_for_final_state(client, path)
    assert state["status"] == "done", state
    assert (min(transport.days), max(transport.days)) == shown()
