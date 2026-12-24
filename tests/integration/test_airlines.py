"""``--airlines`` keeps only trips whose every leg is sold and operated by a
listed airline, ``--allow-codeshare`` checks the seller alone
(docs/behaviour.md, Airline filter).

A code is known when Google's airline catalogue has it: LH, A3, OA and GQ are,
XX and YY are not.
"""

from __future__ import annotations

import pytest
from cli_runs import (
    MODES,
    run_json,
    run_printed,
    timetable,
    weekend_args,
    write_config,
)
from fake_flights import flight_option, timed_leg

from flight_search.destinations import unknown_code_message
from flight_search.search_setup import unknown_airline_message

DAY = {"out": "2027-03-05", "back": "2027-03-07"}


def flight(route, airlines, price=50.0, *, day="out", departs=9):
    """A flight along ``route``, one leg per airline: ``A3``, or ``A3/OA`` when
    A3 sells and OA operates it."""
    points = route.split("-")
    legs = []
    for index, codes in enumerate(airlines.split()):
        seller, _, operator = codes.partition("/")
        hour = departs + 3 * index
        legs.append(
            timed_leg(
                points[index],
                points[index + 1],
                f"{DAY[day]}T{hour:02}:00:00",
                f"{DAY[day]}T{hour + 2:02}:00:00",
                (seller, seller),
                operating=(operator, operator) if operator else None,
            )
        )
    return flight_option(legs, price)


def sold_by(hit, direction):
    return [leg["airline"] for leg in hit[direction]["legs"]]


# --- The rule -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("out", "back", "options", "kept"),
    [
        ("A3 GQ", "A3", "--airlines A3", False),
        ("A3", "A3 GQ", "--airlines A3", False),
        ("A3/OA", "OA", "--airlines A3,OA", True),
        ("A3/OA", "A3", "--airlines A3", False),
        ("A3/OA", "A3", "--airlines A3 --allow-codeshare", True),
        ("OA/A3", "A3", "--airlines A3 --allow-codeshare", False),
        ("A3 GQ/OA", "LH", "", True),
    ],
    ids=[
        "other-airline-out",
        "other-airline-back",
        "codeshare-both-listed",
        "codeshare-seller-listed",
        "codeshare-allowed",
        "codeshare-allowed-operator-listed",
        "no-filter",
    ],
)
def test_every_leg_must_be_sold_and_operated_by_a_listed_airline(
    cache_dir, capsys, transport, out, back, options, kept
):
    outbound = flight("FRA-MUC-PMI" if " " in out else "FRA-PMI", out)
    inbound = flight("PMI-MUC-FRA" if " " in back else "PMI-FRA", back, day="back")
    transport.answer = timetable(outbound, inbound)
    search = ("--dest", "PMI", *options.split(), "--cache-dir", str(cache_dir))

    code, _, err = run_printed(capsys, *weekend_args("roundtrip", *search))
    assert code == (0 if kept else 1), err
    # One-way sees the outbound flight alone.
    if back == "A3":
        assert run_printed(capsys, *weekend_args("oneway", *search))[0] == code


@pytest.mark.parametrize(
    ("options", "city", "total"),
    [
        ((), "Palma", 60),
        (("--airlines", "A3"), "Lisbon", 100),
        (("--airlines", "A3", "--allow-codeshare"), "Palma", 80),
    ],
    ids=["no-filter", "strict", "codeshare"],
)
def test_cities_are_ranked_and_priced_by_their_matching_flights(
    cache_dir, capsys, transport, options, city, total
):
    """Discovery picks the one city that is confirmed, the confirmation its
    flights; both must look past the cheaper flights the filter drops."""
    transport.answer = timetable(
        flight("FRA-PMI", "GQ", 30),
        flight("FRA-PMI", "A3/OA", 50, departs=12),
        flight("FRA-PMI", "A3", 90, departs=18),
        flight("PMI-FRA", "A3", 30, day="back"),
        flight("FRA-LIS", "GQ", 60),
        flight("FRA-LIS", "A3", 70, departs=12),
        flight("LIS-FRA", "A3", 30, day="back"),
    )
    search = ("--countries", "ES,PT", "--max-candidates", "1", "--no-cache")

    found = run_json(capsys, cache_dir, *weekend_args("roundtrip", *search, *options))

    best = found["results"][0]
    assert (best["city"], best["total"]) == (city, total)


def test_a_new_filter_answers_from_the_cache(cache_dir, capsys, transport):
    """The filter runs on what Google returned, so it costs no request."""
    search = weekend_args("roundtrip", "--countries", "ES,IT", origin="STR")
    unfiltered = run_json(capsys, cache_dir, *search)
    sellers = {
        code
        for hit in unfiltered["results"]
        for code in sold_by(hit, "outbound") + sold_by(hit, "return")
    }
    assert sellers > {"FR"}
    transport.calls.clear()

    found = run_json(capsys, cache_dir, *search, "--airlines", "FR")

    assert transport.calls == []
    assert found["stats"]["requests"] == 0
    for hit in found["results"]:
        assert sold_by(hit, "outbound") + sold_by(hit, "return") == ["FR", "FR"]


def test_the_comparison_with_whole_round_trips_covers_all_airlines(
    cache_dir, capsys, transport
):
    transport.answer = timetable(
        flight("FRA-PMI", "A3", 60),
        flight("PMI-FRA", "A3", 30, day="back"),
        whole_trips=[flight("FRA-PMI", "FR", 70)],
    )
    search = weekend_args(
        "roundtrip", "--dest", "PMI", "--airlines", "A3", "--compare-roundtrip"
    )

    found = run_json(capsys, cache_dir, *search)
    assert found["query"]["roundtrip_airlines"] == []
    [hit] = found["results"]
    assert (hit["roundtrip_price"], hit["roundtrip_delta"]) == (70, 20)

    _, out, _ = run_printed(capsys, *search, "--cache-dir", str(cache_dir))
    assert "vs RT +€20" in out
    assert "vs RT uses a conventional round-trip across all airlines." in out


# --- What the run says about the filter ---------------------------------------


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("options", "codeshare", "rule"),
    [
        ((), False, "selling and operating airline of every leg"),
        (
            ("--allow-codeshare",),
            True,
            "selling airline of every leg, codeshares allowed",
        ),
    ],
    ids=["strict", "codeshare"],
)
def test_the_run_names_the_filter_in_effect(
    cache_dir, capsys, mode, options, codeshare, rule
):
    """Codes count in any case; one may start with a digit."""
    search = weekend_args(mode, "--dest", "PMI", "--airlines", " lh , 3U,VY", *options)

    query = run_json(capsys, cache_dir, *search)["query"]
    assert (query["airlines"], query["allow_codeshare"]) == (
        ["3U", "LH", "VY"],
        codeshare,
    )

    _, out, _ = run_printed(capsys, *search, "--dry-run")
    assert f"airlines 3U, LH, VY ({rule})" in out.splitlines()


@pytest.mark.parametrize(
    ("airline_of_a_batch", "message"),
    [("LH", "No priced candidates."), ("A3", "No itineraries confirmed.")],
    ids=["nothing-found", "nothing-confirmed"],
)
def test_a_search_the_filter_leaves_empty_names_the_filter(
    cache_dir, capsys, transport, airline_of_a_batch, message
):
    """The answer for a batch may hold flights the one for the city lacks."""

    def answer(origins, destinations, day, *_args, **_kwargs):
        batch = {"BCN", "PMI"} in (set(origins), set(destinations))
        airline = airline_of_a_batch if batch else "LH"
        direction = "out" if day.isoformat() == DAY["out"] else "back"
        return [
            flight(f"{origin}-{destination}", airline, day=direction)
            for origin in origins
            for destination in destinations
        ]

    transport.answer = answer
    choice = ("--countries", "ES", "--exclude", "GRO", "--airlines", "A3")

    code, _, err = run_printed(
        capsys, *weekend_args("roundtrip", *choice, "--cache-dir", str(cache_dir))
    )

    assert code == 1
    assert message in err
    assert "--airlines A3" in err


# --- The codes ----------------------------------------------------------------

UNKNOWN_AIRLINES = [
    f"warning: {unknown_airline_message(code)}" for code in ("XX", "YY")
]
UNKNOWN_COUNTRY = f"warning: {unknown_code_message('country', 'UK')}"


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("airlines", "countries", "messages"),
    [
        (
            "LH,LUFT",
            "UK",
            [
                (
                    "Error: --airlines entry 'LUFT' is not an airline code "
                    "(two letters or digits)."
                )
            ],
        ),
        (
            "XX,YY",
            "UK,PT",
            [*UNKNOWN_AIRLINES, UNKNOWN_COUNTRY, "Error: No known airline selected."],
        ),
        (
            "XX,YY",
            "UK",
            [
                *UNKNOWN_AIRLINES,
                UNKNOWN_COUNTRY,
                "Error: No destination airports selected.",
            ],
        ),
    ],
    ids=["malformed", "none-known", "no-destination-either"],
)
def test_without_a_usable_code_the_run_stops_before_any_request(
    cache_dir, capsys, transport, mode, airlines, countries, messages
):
    search = ("--countries", countries, "--airlines", airlines)

    code, _, err = run_printed(capsys, *weekend_args(mode, *search))

    assert (code, err.splitlines()) == (2, messages)
    assert transport.calls == []


@pytest.mark.parametrize("mode", MODES)
def test_an_unknown_code_warns_and_the_known_ones_filter(cache_dir, capsys, mode):
    search = weekend_args(mode, "--dest", "PMI", "--airlines", "LH,XX")

    assert run_json(capsys, cache_dir, *search)["query"]["airlines"] == ["LH"]

    _, _, err = run_printed(capsys, *search, "--dry-run")
    assert err.splitlines()[0] == UNKNOWN_AIRLINES[0]


# --- The config file ----------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_the_config_file_sets_the_filter_and_the_command_line_wins(
    cache_dir, capsys, xdg_config_home, mode
):
    write_config(xdg_config_home, 'airlines = ["LH", "VY"]\nallow_codeshare = true\n')
    search = weekend_args(mode, "--dest", "PMI")

    query = run_json(capsys, cache_dir, *search)["query"]
    assert (query["airlines"], query["allow_codeshare"]) == (["LH", "VY"], True)

    options = ("--airlines", "LH", "--no-allow-codeshare")
    query = run_json(capsys, cache_dir, *search, *options)["query"]
    assert (query["airlines"], query["allow_codeshare"]) == (["LH"], False)


def test_a_malformed_code_of_the_file_names_the_file(
    cache_dir, capsys, xdg_config_home
):
    path = write_config(xdg_config_home, 'airlines = ["OAL"]\n')
    search = weekend_args("roundtrip", "--dest", "PMI")

    code, _, err = run_printed(capsys, *search)
    assert code == 2
    assert f"{path}: 'airlines' entry 'OAL'" in err

    run_json(capsys, cache_dir, *search, "--airlines", "LH")
