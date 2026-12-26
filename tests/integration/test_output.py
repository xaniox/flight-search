"""What a search prints, writes and links: approved text and JSON, booking
links, stale marks and the output file (docs/behaviour.md, Terminal output,
JSON output and Google Flights links).

The approved files under ``golden/`` hold stdout and stderr of an offline run
on a fixed day with fixed airports and flights, so every change of the output
shows as a diff in review. A run compares and fails on a missing file; record
an intended change with ``GOLDEN_UPDATE=1`` and review the diff.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import replace
from datetime import date, timedelta

import pytest
from cache_db import age
from cli_runs import (
    BASE_ARGS,
    MODES,
    ONEWAY_ARGS,
    REGION_ARGS,
    check_golden,
    fix_console,
    freeze_clock,
    run_json,
    run_printed,
    timetable,
    weekend_args,
)
from fake_flights import direct_flight, flight_option, timed_leg

FRI, SAT, SUN = date(2027, 3, 5), date(2027, 3, 6), date(2027, 3, 7)


def leg(route, number, departure, arrival, *, operator=None):
    """A leg of 5 to 8 March 2027, times as ``day HH:MM``; the airline is the
    code before the number."""
    seller, digits = number.split()
    return timed_leg(
        *route.split("-"),
        *(f"2027-03-0{when.replace(' ', 'T')}:00" for when in (departure, arrival)),
        (seller, seller),
        digits,
        operating=operator and (operator, operator),
    )


# To Barcelona and back from Girona with every kind of connection: a change of
# airport overnight, a self-transfer, an operator of its own, late arrivals.
# To Palma with a plain connection and back with a direct flight.
TO_BCN = flight_option(
    [
        leg("FRA-LGW", "LH 901", "5 22:00", "5 23:30"),
        leg("STN-BCN", "FR 902", "6 06:15", "6 09:05"),
    ],
    price=1150,
)
FROM_GRO = flight_option(
    [
        leg("GRO-ZRH", "OA 601", "7 18:40", "7 19:35"),
        leg("ZRH-FRA", "A3 603", "8 08:45", "8 10:20", operator="OA"),
    ],
    price=95,
    self_transfer=True,
)
TO_PMI = flight_option(
    [
        leg("FRA-MUC", "LH 101", "5 09:00", "5 09:45"),
        leg("MUC-PMI", "LH 102", "5 11:05", "5 13:00", operator="EN"),
    ],
    price=60.5,
)
FROM_PMI = flight_option([leg("PMI-FRA", "LH 103", "7 20:05", "7 22:07")], price=55.25)
CONNECTIONS = timetable(
    *(TO_BCN, FROM_GRO, TO_PMI, FROM_PMI),
    whole_trips=[flight_option(TO_PMI.legs, 130), flight_option(TO_BCN.legs, 1200)],
)

# --- Approved output ----------------------------------------------------------

SPAIN = ("--countries", "ES", "--compare-roundtrip")
PALMA = ("--dest", "PMI", "--compare-roundtrip")
# The header names the nights, the return days and the return window.
NIGHTS_AND_WINDOW = (
    *("--return-depart-after", "10", "--return-arrive-before", "22"),
    *("--min-nights", "2", "--max-nights", "3", "--return-days", "sat,sun,mon,tue"),
)
ITALY_AND_SPAIN = ("--countries", "IT,ES", "--add-dest", "LIS")
JSON = ("--format", "json")
CASES = {
    # Many flights: ranks, prices, places and routes line up.
    "roundtrip_text": (*BASE_ARGS, *REGION_ARGS),
    "roundtrip_best_per_city": (*BASE_ARGS, *REGION_ARGS, "--best-per-city"),
    "roundtrip_dry_run": (*BASE_ARGS, *REGION_ARGS, *NIGHTS_AND_WINDOW, "--dry-run"),
    "oneway_text": (*ONEWAY_ARGS, *ITALY_AND_SPAIN),
    "oneway_verbose": (
        *(*ONEWAY_ARGS, "--countries", "IT", "--verbose"),
        *("--depart-after", "15", "--depart-before", "19"),
    ),
    "oneway_dry_run": (*ONEWAY_ARGS, *ITALY_AND_SPAIN, "--dry-run"),
}
CONNECTION_CASES = {
    "roundtrip_connections": weekend_args("roundtrip", *SPAIN),
    "roundtrip_connections_verbose": weekend_args("roundtrip", *SPAIN, "--verbose"),
    "roundtrip_json": weekend_args("roundtrip", *PALMA, *JSON),
    "oneway_json": weekend_args("oneway", "--dest", "PMI", *JSON),
}


@pytest.mark.parametrize("case", [*CASES, *CONNECTION_CASES])
def test_the_output_is_the_approved_one(
    cache_dir, capsys, monkeypatch, transport, case
):
    freeze_clock(monkeypatch)
    argv = CASES.get(case) or CONNECTION_CASES[case]
    if case in CONNECTION_CASES:
        transport.answer = CONNECTIONS

    code, out, err = run_printed(capsys, *argv, "--cache-dir", str(cache_dir))

    assert code == 0, err
    check_golden(f"{case}.txt", f"{out}--- stderr ---\n{err}")


@pytest.mark.parametrize("options", [(), ("--verbose",)], ids=["short", "verbose"])
def test_oneway_marks_an_arrival_on_the_day_before(
    cache_dir, capsys, transport, options
):
    """Flying west over the date line; round trips mark later days only."""
    early = direct_flight("FRA", "PMI", "2027-03-05T01:00", "2027-03-05T03:00")
    [first] = early.legs
    first = replace(first, arrival="2027-03-04T23:00:00")
    transport.answer = timetable(flight_option([first]))

    _, out, _ = run_printed(capsys, *weekend_args("oneway", "--dest", "PMI", *options))

    assert "01:00 – 23:00 -1" in out


def test_a_narrow_terminal_shows_the_same_result_within_its_width(
    cache_dir, capsys, monkeypatch, transport
):
    transport.answer = CONNECTIONS

    def result_lines(columns):
        fix_console(monkeypatch, columns=columns)
        _, out, _ = run_printed(capsys, *weekend_args("roundtrip", *SPAIN), "--quiet")
        lines = out[out.index("\n1  ") : out.index("Google Flights links")].split("\n")
        return lines, " ".join(" ".join(lines).split())

    _, wide = result_lines(200)
    narrow_lines, narrow = result_lines(61)

    assert narrow == wide
    assert all(len(line) <= 61 for line in narrow_lines)


# --- Which results, in which form ---------------------------------------------


def test_top_limits_the_cities_of_a_oneway_search(cache_dir, capsys):
    """The JSON holds every flight of a shown city, the text its cheapest;
    ``--best-per-city`` asks for that text by name."""
    search = (*ONEWAY_ARGS, "--countries", "IT,ES")

    found = run_json(capsys, cache_dir, *search, "--top", "2")
    prices = {}
    for hit in found["results"]:
        prices.setdefault(hit["city"], []).append(hit["total"])
    assert len(prices) == 2
    assert {hit["city"]: hit["total"] for hit in found["best_per_city"]} == {
        city: min(all_prices) for city, all_prices in prices.items()
    }
    assert all(len(all_prices) > 1 for all_prices in prices.values())

    _, out, _ = run_printed(capsys, *search, "--top", "2")
    cities = {city for city in ("Barcelona", "Palma", "Rome") if f"{city} (" in out}
    assert cities == prices.keys()

    everything = [
        run_printed(capsys, *search, "--no-cache", *extra)[1]
        for extra in ((), ("--best-per-city",))
    ]
    assert everything[0] == everything[1]


@pytest.mark.parametrize("mode", MODES)
def test_output_writes_the_json_to_a_file_or_says_why_not(
    cache_dir, capsys, tmp_path, mode
):
    search = weekend_args(mode, "--dest", "PMI")
    target = tmp_path / "new" / "flights.json"

    code, _, err = run_printed(capsys, *search, "--output", str(target))
    assert code == 0
    assert f"Wrote {target}" in err
    written = json.loads(target.read_text(encoding="utf-8"))
    assert [hit["city"] for hit in written["best_per_city"]] == ["Palma"]

    below_a_file = target / "flights.json"
    code, _, err = run_printed(capsys, *search, "--output", str(below_a_file))
    assert code == 2
    assert f"Error: --output {below_a_file}: " in err
    assert json.loads(target.read_text(encoding="utf-8")) == written


# --- Stale prices -------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "aged"),
    [
        ((*BASE_ARGS, *REGION_ARGS), {"day": "2027-03-19", "direction": "out"}),
        ((*ONEWAY_ARGS, "--countries", "IT", "--verbose"), {"day": "2027-03-05"}),
    ],
    ids=MODES,
)
def test_a_price_is_marked_once_a_flight_of_it_is_older_than_stale_after(
    cache_dir, capsys, args, aged
):
    """24 hours by default; ``--verbose`` marks every flight by its own age."""
    search = (*args, "--cache-dir", str(cache_dir), "--quiet")
    run_printed(capsys, *search)
    age(cache_dir, by=timedelta(hours=25), **aged)
    shown_day = f"{date.fromisoformat(aged['day']):%a %d.%m.}"

    def marks(*options) -> list[tuple[bool, bool]]:
        """Per price: is it marked, and does it hold a flight of the aged day?"""
        _, out, _ = run_printed(capsys, *search, *options)
        blocks = re.split(r"\n(?= *(?:\d+ +)?€\d)", out)[1:]
        return [
            (block.splitlines()[0].endswith(" · stale price"), shown_day in block)
            for block in blocks
        ]

    default = marks()
    assert set(default) == {(True, True), (False, False)}
    assert {marked for marked, _ in marks("--stale-after", "48h")} == {False}


# --- Google Flights links -----------------------------------------------------

BOOKING = "https://www.google.com/travel/flights/booking?tfs="


def opened(url: str) -> bytes:
    """What a booking link asks Google for: airports, days and flights."""
    assert url.startswith(BOOKING)
    token = url.removeprefix(BOOKING).split("&")[0]
    return base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))


def named(url: str, *texts: str) -> set[str]:
    return {text for text in texts if text.encode() in opened(url)}


def test_the_links_open_the_flights_of_the_result(cache_dir, capsys, transport):
    """One link for the whole trip and one per direction, in the market of the
    search; the booking page depends on the cabin."""
    transport.answer = CONNECTIONS
    market = ("--currency", "USD", "--country", "US", "--language", "en")
    search = weekend_args("roundtrip", "--countries", "ES", *market)
    out = {"2027-03-05", "FRA", "LGW", "STN", "901", "902"}
    back = {"2027-03-07", "GRO", "ZRH", "OA", "601", "A3", "603"}

    *_, trip = run_json(capsys, cache_dir, *search)["results"]
    links = [trip[name] for name in ("booking_url", "outbound_url", "return_url")]
    for url, flights in zip(links, (out | back, out, back | {"FRA"}), strict=True):
        assert named(url, *out, *back) == flights
        assert {"curr=USD", "gl=US", "hl=en"} <= set(url.split("&"))

    *_, business = run_json(capsys, cache_dir, *search, "--cabin", "business")[
        "results"
    ]
    assert opened(business["booking_url"]) != opened(trip["booking_url"])

    oneway = weekend_args("oneway", "--countries", "ES", *market)
    hits = run_json(capsys, cache_dir, *oneway)["results"]
    assert trip["outbound_url"] in [hit["booking_url"] for hit in hits]


def test_a_flight_without_a_number_gets_a_link_to_the_search(
    cache_dir, capsys, transport
):
    """A link that cannot name the flight must not end the run."""
    nameless = direct_flight(
        "FRA", "PMI", "2027-03-05T17:20", "2027-03-05T19:30", number=""
    )
    transport.answer = timetable(nameless, FROM_PMI)

    [trip] = run_json(capsys, cache_dir, *weekend_args("roundtrip", "--dest", "PMI"))[
        "results"
    ]

    for name in ("booking_url", "outbound_url"):
        url = trip[name]
        assert url.startswith("https://www.google.com/travel/flights?q=")
        assert all(part in url for part in ("FRA", "PMI", "2027-03-05"))
    assert named(trip["return_url"], "103") == {"103"}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("options", "labels"),
    [
        ((), {"roundtrip": " · open", "oneway": " · open"}),
        (
            ("--verbose",),
            {
                "roundtrip": "Google Flights · trip · outbound · return",
                "oneway": "Google Flights · flight",
            },
        ),
    ],
    ids=["short", "verbose"],
)
def test_a_terminal_shows_the_links_as_labels(
    cache_dir, capsys, monkeypatch, mode, options, labels
):
    search = weekend_args(mode, "--dest", "PMI")
    found = run_json(capsys, cache_dir, *search)["best_per_city"][0]
    names = (
        ("booking_url", "outbound_url", "return_url") if options else ("booking_url",)
    )
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("NO_COLOR")

    _, styled, _ = run_printed(capsys, *search, *options, "--quiet")

    for url in (found[name] for name in names if name in found):
        assert f";{url}\x1b\\" in styled
    plain = re.sub(r"\x1b\]8;.*?\x1b\\|\x1b\[[\d;]*m", "", styled)
    assert labels[mode] in plain
    assert "https://" not in plain
