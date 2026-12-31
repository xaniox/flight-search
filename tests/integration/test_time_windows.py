"""Time windows hold to the minute (docs/behaviour.md, Time windows).

Google takes whole hours and no arrival day, so it also returns flights just
outside a window; the tool drops them. What Google is asked is tested in
``test_search_settings.py``.
"""

from __future__ import annotations

from cli_runs import run_json, timetable, weekend_args
from fake_flights import direct_flight, fixture_flight_number


def flight(route, departure, arrival, price):
    """A direct flight on 5 to 8 March 2027; both times as ``day HH:MM``."""
    origin, destination = route.split("-")
    hours, minutes = map(int, departure.split()[1].split(":"))
    return direct_flight(
        origin,
        destination,
        *(f"2027-03-0{when.replace(' ', 'T')}:00" for when in (departure, arrival)),
        price=price,
        number=fixture_flight_number(origin, destination, 60 * hours + minutes),
    )


# Every flight outside the window 17:30 to 21:15 is cheaper than those inside.
OUTBOUND = (
    flight("FRA-PMI", "5 17:29", "5 19:30", 10),
    flight("FRA-PMI", "5 21:16", "5 23:20", 20),
    flight("FRA-PMI", "5 21:15", "5 23:15", 30),
    flight("FRA-PMI", "5 17:30", "5 19:35", 40),
)


def test_oneway_shows_the_flights_from_the_first_to_the_last_minute(
    cache_dir, capsys, transport
):
    transport.answer = timetable(*OUTBOUND)
    window = ("--depart-after", "17:30", "--depart-before", "21:15")

    found = run_json(
        capsys, cache_dir, *weekend_args("oneway", "--dest", "PMI", *window)
    )

    assert {hit["outbound"]["departure"][11:16] for hit in found["results"]} == {
        "17:30",
        "21:15",
    }


def test_cities_are_ranked_by_their_flights_inside_the_windows(
    cache_dir, capsys, transport
):
    """Only the first city of the ranking is confirmed: Palma is the cheaper one
    outside each window and the dearer one inside."""
    transport.answer = timetable(
        flight("FRA-PMI", "5 17:10", "5 19:10", 10),
        flight("FRA-PMI", "5 17:45", "5 19:45", 200),
        flight("PMI-FRA", "7 12:00", "7 14:00", 10),
        flight("PMI-FRA", "7 18:00", "7 20:00", 200),
        flight("FRA-LIS", "5 17:45", "5 19:45", 60),
        flight("LIS-FRA", "7 18:00", "7 20:00", 60),
    )
    search = ("--countries", "ES,PT", "--max-candidates", "1")
    for window in (
        ("--depart-after", "17:30"),
        ("--return-depart-after", "15:30"),
    ):
        found = run_json(
            capsys, cache_dir, *weekend_args("roundtrip", *search, *window)
        )
        assert [hit["city"] for hit in found["results"]] == ["Lisbon"], window


def test_a_round_trip_takes_the_cheapest_flights_inside_both_windows(
    cache_dir, capsys, transport
):
    """The latest arrival counts on the return day: a night flight that lands
    before the hour of the next day is too late."""
    transport.answer = timetable(
        *OUTBOUND,
        flight("PMI-FRA", "7 15:29", "7 17:30", 10),
        flight("PMI-FRA", "7 23:00", "8 01:00", 20),
        flight("PMI-FRA", "7 20:00", "7 22:01", 30),
        # Departs with the first minute and lands with the last.
        flight("PMI-FRA", "7 15:30", "7 22:00", 40),
        flight("PMI-FRA", "7 18:00", "7 20:00", 50),
    )
    windows = (
        *("--depart-after", "17:30", "--depart-before", "21:15"),
        *("--return-depart-after", "15:30", "--return-arrive-before", "22:00"),
    )

    found = run_json(
        capsys, cache_dir, *weekend_args("roundtrip", "--dest", "PMI", *windows)
    )

    best = found["results"][0]
    assert best["outbound"]["departure"][11:16] == "21:15"
    assert best["return"]["departure"][11:16] == "15:30"
    assert best["total"] == 70
