"""What a round-trip search finds, how it ranks it and what it asks Google for.

Every test runs the command line, or the browser server for a deep search,
against a fake provider that records its requests. Most switch the cache off,
so each request the search needs shows (docs/behaviour.md, How it works).
"""

from __future__ import annotations

from collections import Counter
from datetime import date

import pytest
from airport_factory import airport
from cli_runs import BASE_ARGS, json_run, run_quiet
from fake_flights import fake_detail_results
from recorded_searches import BARCELONA, Row, flights_of
from search_inputs import AIRPORTS
from web_client import finished_search, launch_all, wait_for_completion, web_client

from flight_search.destinations import DestinationChoice

HOME = ("FRA", "STR")
WEEKENDS = tuple(
    (date(2027, 3, friday), date(2027, 3, friday + 2)) for friday in (5, 12, 19)
)
[(FRI, SUN), _, _] = WEEKENDS
# BASE_ARGS leaves after 15:00; these tests set their own window or none.
SEARCH = tuple(arg for arg in BASE_ARGS if arg not in ("--depart-after", "15"))
ONE_WEEKEND = (*SEARCH, "--end", SUN.isoformat())
NO_CACHE = "--no-cache"


def trips(payload) -> list[tuple[str, date, float]]:
    """(city, day of departure, price) of each result, best first."""
    return [
        (hit["city"], date.fromisoformat(hit["depart_date"]), hit["total"])
        for hit in payload["results"]
    ]


# --- What is found and in which order ----------------------------------------


def test_trips_go_by_price_then_stops_of_both_directions_then_date(
    cache_dir, capsys, transport
):
    (fri1, sun1), (fri2, sun2), (fri3, sun3) = WEEKENDS
    direct, one_stop = (Row(100),), (Row(100, stops=1),)
    transport.answer = flights_of(
        {
            ("PMI", fri1): one_stop,
            ("PMI", sun1): direct,
            ("PMI", fri2): direct,
            ("PMI", sun2): direct,
            ("PMI", fri3): one_stop,
            ("PMI", sun3): one_stop,
            # Cheaper with more stops; no flight on the first weekend.
            ("LIS", fri2): (Row(90, stops=2),),
            ("LIS", sun2): (Row(90, stops=2),),
            ("LIS", fri3): direct,
            ("LIS", sun3): one_stop,
        }
    )

    payload = json_run(
        cache_dir, capsys, "--dest", "PMI,LIS", "--origin", "FRA", base=SEARCH
    )

    assert trips(payload) == [
        ("Lisbon", fri2, 180),
        ("Palma", fri2, 200),
        ("Palma", fri1, 200),
        ("Lisbon", fri3, 200),
        ("Palma", fri3, 200),
    ]


def test_a_city_joins_its_airports_and_shows_the_cheapest_trip_per_airport_pair(
    cache_dir, capsys, transport
):
    """Barcelona is cheaper than Lisbon only out to Girona and back from
    Barcelona, so it takes the one place on the shortlist by that open jaw."""
    transport.answer = flights_of(
        {
            ("FRA", "BCN", FRI): (Row(100), Row(60, "11:00")),
            ("STR", "GRO", FRI): (Row(20),),
            ("BCN", "FRA", SUN): (Row(20),),
            ("BCN", "STR", SUN): (Row(50),),
            ("GRO", "FRA", SUN): (Row(100),),
            ("LIS", FRI): (Row(35),),
            ("LIS", SUN): (Row(35),),
        }
    )

    payload = json_run(
        cache_dir,
        capsys,
        *("--countries", "ES,PT", "--max-candidates", "1", NO_CACHE),
        base=ONE_WEEKEND,
    )

    shown = [
        (
            f"{out['origin']}-{out['destination']} {back['origin']}-{back['destination']}",
            hit["total"],
            hit["open_jaw"]["label"],
        )
        for hit in payload["results"]
        for out, back in [(hit["outbound"]["legs"][0], hit["return"]["legs"][0])]
    ]
    assert shown == [
        ("STR-GRO BCN-FRA", 40, "both"),
        ("STR-GRO BCN-STR", 70, "dest"),
        ("FRA-BCN BCN-FRA", 80, ""),
        ("FRA-BCN BCN-STR", 110, "origin"),
        ("STR-GRO GRO-FRA", 120, "origin"),
        ("FRA-BCN GRO-FRA", 160, "dest"),
    ]


def test_a_cheap_city_leaves_room_for_another_on_the_shortlist(
    cache_dir, capsys, transport
):
    prices = {"BCN": 50, "LIS": 90, "PMI": 95}
    transport.answer = flights_of(
        {
            (code, day): (Row(price + week),)
            for code, price in prices.items()
            for week, weekend in enumerate(WEEKENDS)
            for day in weekend
        }
    )

    payload = json_run(
        cache_dir,
        capsys,
        *("--countries", "ES,PT", "--origin", "FRA", NO_CACHE),
        *("--per-city", "2", "--max-candidates", "3"),
        base=SEARCH,
    )

    assert trips(payload) == [
        ("Barcelona", WEEKENDS[0][0], 100),
        ("Barcelona", WEEKENDS[1][0], 102),
        ("Lisbon", WEEKENDS[0][0], 180),
    ]


def test_time_windows_hold_to_the_minute_and_cost_no_request_within_the_hour(
    cache_dir, capsys, transport
):
    transport.answer = flights_of(
        {
            ("LIS", FRI): (Row(50, "17:15"), Row(80, "17:45")),
            # Back in Frankfurt at 14:15 and 14:45.
            ("LIS", SUN): (Row(80, "12:15"), Row(50, "12:45")),
        }
    )

    def times(leave_after, back_before):
        payload = json_run(
            cache_dir,
            capsys,
            *("--dest", "LIS", "--origin", "FRA"),
            *("--depart-after", leave_after, "--return-arrive-before", back_before),
            base=ONE_WEEKEND,
        )
        [hit] = payload["results"]
        return hit["outbound"]["departure"][-8:-3], hit["return"]["departure"][-8:-3]

    assert times("17:00", "14:50") == ("17:15", "12:45")
    assert times("17:30", "14:30") == ("17:45", "12:15")
    assert len(transport.calls) == 2


# --- What Google is asked ----------------------------------------------------


@pytest.mark.parametrize("outage", [False, True], ids=["answered", "outage"])
def test_a_named_airport_is_asked_alone_and_its_city_only_for_the_rest(
    cache_dir, capsys, transport, outage
):
    """The confirmation repeats a single fetch only when it failed (ADR 0004)."""

    def answer(origins, destinations, *args, **kwargs):
        first = transport.batches.count(("GRO",)) == 1
        if outage and first and tuple(destinations) == ("GRO",):
            raise RuntimeError("fake outage")
        return fake_detail_results(origins, destinations, *args, **kwargs)

    transport.answer = answer

    payload = json_run(
        cache_dir,
        capsys,
        *("--countries", "ES", "--add-dest", "GRO", "--top", "100", NO_CACHE),
        base=ONE_WEEKEND,
    )

    rest_out = ("BCN", "GRO") if outage else ("BCN",)
    assert Counter(transport.calls) == Counter(
        [
            # Discovery: the country in a batch, the named airport alone.
            *((HOME, codes, FRI) for codes in (("BCN", "PMI"), ("GRO",))),
            *((codes, HOME, SUN) for codes in (("BCN", "PMI"), ("GRO",))),
            # Confirmation of Barcelona and Palma.
            *((HOME, codes, FRI) for codes in (rest_out, ("PMI",))),
            *((codes, HOME, SUN) for codes in (("BCN",), ("PMI",))),
        ]
    )
    assert len(payload["failed"]) == outage
    barcelona = [hit for hit in payload["results"] if hit["city"] == "Barcelona"]
    for way, end in (("outbound", "destination"), ("return", "origin")):
        assert {hit[way]["legs"][0][end] for hit in barcelona} == {"BCN", "GRO"}


def test_a_deep_search_asks_a_city_only_for_its_airports_not_named(transport):
    """The single fetches of the search answer for Girona, also without a cache."""
    destination = DestinationChoice(countries=frozenset({"ES"}), codes=("GRO",))
    airports = (*AIRPORTS, airport("GRO", "ES", municipality="Girona"))
    client = web_client(airports=airports, query={"destination": destination})
    path, before = finished_search(client)
    transport.calls.clear()

    launch_all(client, path, BARCELONA)
    after = wait_for_completion(client, path, BARCELONA, "done")

    def pairs(result):
        return [pair for pair in result["pairs"] if pair["city_key"] == BARCELONA]

    assert len(pairs(after)) > len(pairs(before))
    assert transport.calls
    for origins, destinations, _ in transport.calls:
        assert ("BCN",) in (origins, destinations)


@pytest.mark.parametrize(
    ("selection", "requests"),
    [
        # The batch is Lisbon's one airport.
        (("--countries", "PT"), 1),
        # The batch is both airports of Rome.
        (("--countries", "IT"), 1),
        # One airport of Rome is asked alone, the batch is the other one.
        (("--countries", "IT", "--add-dest", "CIA"), 2),
    ],
    ids=["one-airport", "two-airports", "rest-of-a-city"],
)
def test_a_batch_of_one_city_also_confirms_its_every_trip(
    transport, cache_dir, capsys, selection, requests
):
    """The confirmation would send the same request again (ADR 0005), so all
    trips show at no cost beyond ``--per-city``."""
    payload = json_run(
        cache_dir,
        capsys,
        *selection,
        *("--per-city", "1", "--top", "100", NO_CACHE),
        base=SEARCH,
    )

    assert {day for _, day, _ in trips(payload)} == {fri for fri, _ in WEEKENDS}
    # Three Fridays out and three Sundays back, each fetch once.
    assert len(transport.calls) == 6 * requests


def test_a_batch_of_several_cities_confirms_none(transport, cache_dir):
    """A batch holds only the cheapest flights of its cities (ADR 0004)."""
    assert run_quiet(cache_dir, "--countries", "PT,IT", NO_CACHE, base=SEARCH) == 0

    assert {("LIS",), ("CIA", "FCO")} <= set(transport.batches)


def test_without_a_cache_trips_that_share_a_day_share_its_request(transport, cache_dir):
    """Requests are the scarce resource (ADR 0005)."""
    selection = ("--countries", "ES,PT", "--return-days", "sun,mon", NO_CACHE)
    assert run_quiet(cache_dir, *selection, base=SEARCH) == 0

    assert ("LIS",) in transport.batches
    assert len(transport.calls) == len(set(transport.calls))


def test_a_comparison_asks_for_the_fare_of_each_city_and_dates_once(
    transport, cache_dir
):
    """All trips of a city and weekend share its fare, also without a cache."""
    trip = ("--dest", "PMI,LIS", "--top", "100", NO_CACHE)
    assert run_quiet(cache_dir, *trip, base=SEARCH) == 0
    search = len(transport.calls)
    transport.calls.clear()

    assert run_quiet(cache_dir, *trip, "--compare-roundtrip", base=SEARCH) == 0

    assert len(transport.calls) - search == 2 * len(WEEKENDS)


def test_a_shortlist_of_zero_asks_for_no_confirmation(transport, cache_dir, capsys):
    selection = ("--countries", "ES,PT", "--max-candidates", "0")

    assert run_quiet(cache_dir, *selection, base=SEARCH) == 1

    assert "No itineraries confirmed." in capsys.readouterr().err
    assert len(transport.calls) == 6
