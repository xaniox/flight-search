"""What the user asks for is what Google is asked: every search setting reaches
every request of its direction, from the command line and from the browser.

The requests are read where the provider is faked (``fake_flights``); that they
reach Google unchanged from there is tested in ``test_google_requests.py``.
"""

from __future__ import annotations

from datetime import date
from typing import NamedTuple

import pytest
from cli_runs import (
    MODES,
    load_golden_airports,
    run_json,
    weekend_args,
    write_config,
)
from fake_flights import fake_detail_results
from web_client import client_beside_cli, finished_search

from flight_search.config import SearchSettings
from flight_search.windows import HourBounds


class Request(NamedTuple):
    origins: tuple[str, ...]
    destinations: tuple[str, ...]
    day: date
    window: HourBounds | None
    settings: SearchSettings
    return_date: date | None

    @property
    def kind(self) -> str:
        if self.return_date:
            return "whole trip"
        return "out" if self.origins == ("STR",) else "back"


@pytest.fixture
def requests(transport) -> list[Request]:
    """Every request to Google; from STR nearly every flight is one of FR."""
    sent = []

    def answer(origins, destinations, day, window, settings, *, return_date=None, **kw):
        sent.append(
            Request(
                tuple(origins), tuple(destinations), day, window, settings, return_date
            )
        )
        return fake_detail_results(
            origins, destinations, day, window, settings, return_date=return_date, **kw
        )

    transport.answer = answer
    return sent


# Every one differs from its default.
SETTINGS = SearchSettings(
    adults=2,
    cabin="BUSINESS",
    max_stops="1",
    currency="CHF",
    country="CH",
    language="fr",
)
# Google takes whole hours, so a bound within the hour is sent as that hour.
OUT = HourBounds(earliest_departure=15, latest_departure=19)
BACK = HourBounds(earliest_departure=16, latest_arrival=23)
OUT_FIELDS = {"depart_after": "15:30", "depart_before": "19:45"}
BACK_FIELDS = {"return_depart_after": "16:30", "return_arrive_before": "23:15"}


def windows(requests) -> dict[str, set[HourBounds | None]]:
    """Kind of request -> the time windows its requests carry."""
    return {
        kind: {request.window for request in requests if request.kind == kind}
        for kind in {request.kind for request in requests}
    }


def options(fields: dict[str, str]) -> list[str]:
    return [f"--{name.replace('_', '-')}={value}" for name, value in fields.items()]


@pytest.mark.parametrize("mode", MODES)
def test_every_option_reaches_every_request_of_its_direction(
    cache_dir, capsys, requests, mode
):
    """Discovery in batches, the confirmation of a city and the comparison
    with whole round trips; the airline filter works on the answers."""
    roundtrip = mode == "roundtrip"
    found = run_json(
        capsys,
        cache_dir,
        *weekend_args(mode, "--countries", "ES", origin="STR"),
        *("--adults", "2", "--cabin", "business", "--max-stops", "1"),
        *("--currency", "chf", "--country", "ch", "--language", "fr"),
        *("--airlines", "FR"),
        *options(OUT_FIELDS),
        *(options(BACK_FIELDS) + ["--compare-roundtrip"] if roundtrip else []),
    )

    expected = {"out": {OUT}, "back": {BACK}, "whole trip": {None}}
    assert windows(requests) == (expected if roundtrip else {"out": {OUT}})
    assert {request.settings for request in requests} == {SETTINGS}
    asked = {request.destinations for request in requests if request.kind == "out"}
    assert ("BCN", "GRO", "PMI") in asked
    assert (("BCN", "GRO") in asked) == roundtrip

    assert found["results"]
    for hit in found["results"]:
        for direction in ("outbound", "return") if roundtrip else ("outbound",):
            assert {leg["airline"] for leg in hit[direction]["legs"]} == {"FR"}


@pytest.mark.parametrize("mode", MODES)
def test_the_browser_asks_with_the_files_settings_and_the_windows_of_the_form(
    monkeypatch, requests, xdg_config_home, mode
):
    write_config(
        xdg_config_home,
        'adults = 2\ncabin = "business"\nmax_stops = "1"\n'
        'currency = "chf"\ncountry = "ch"\nlanguage = "fr"\n',
    )
    client = client_beside_cli(monkeypatch, load_golden_airports())

    finished_search(
        client,
        mode=mode,
        origin=["STR"],
        start="2027-03-05",
        end="2027-03-07",
        depart_days=["fri"],
        countries=["ES"],
        **OUT_FIELDS,
        **(BACK_FIELDS if mode == "roundtrip" else {}),
    )

    expected = {"out": {OUT}, "back": {BACK}}
    assert windows(requests) == (expected if mode == "roundtrip" else {"out": {OUT}})
    assert {request.settings for request in requests} == {SETTINGS}


@pytest.mark.parametrize("mode", MODES)
def test_the_market_of_the_config_file_reaches_google_and_no_window_is_made_up(
    cache_dir, capsys, requests, xdg_config_home, mode
):
    """The market keys are the settings both commands take from the file."""
    write_config(xdg_config_home, 'currency = "CHF"\ncountry = "CH"\nlanguage = "fr"\n')

    run_json(capsys, cache_dir, *weekend_args(mode, "--countries", "ES", origin="STR"))

    assert {request.settings for request in requests} == {
        SearchSettings(currency="CHF", country="CH", language="fr")
    }
    assert {request.window for request in requests} == {None}
