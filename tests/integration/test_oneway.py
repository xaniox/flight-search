"""What a one-way search finds, how it ranks it and what it asks Google for.

Every test runs the command line, or the browser server for a deep search,
against a fake provider that records its requests (docs/behaviour.md, One-way
search).
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from cli_runs import json_run, run_quiet
from fake_flights import fake_detail_results
from recorded_searches import LISBON, PALMA, Row, flights_of
from search_inputs import next_friday
from web_client import deep_url, finished_search, web_client

from flight_search.destinations import DestinationChoice

FRI, SAT, SUN = (date(2027, 3, day) for day in (5, 6, 7))


def test_cities_go_by_their_cheapest_flight_and_flights_by_price_stops_and_time(
    cache_dir, capsys, transport
):
    transport.answer = flights_of(
        {
            # The later day is the cheaper one, and Girona belongs to Barcelona.
            ("BCN", FRI): (Row(85),),
            ("GRO", SAT): (Row(70),),
            ("PMI", FRI): (
                Row(90, "06:00"),
                Row(80, "18:00"),
                Row(80, "05:00", stops=1),
                Row(80, "07:00"),
            ),
            ("LIS", SUN): (Row(65),),
        }
    )

    payload = json_run(
        cache_dir, capsys, "--countries", "ES,PT", "--origin", "FRA", "--no-cache"
    )

    assert [
        (hit["city"], hit["depart_date"], hit["total"])
        for hit in payload["best_per_city"]
    ] == [
        ("Lisbon", SUN.isoformat(), 65),
        ("Barcelona", SAT.isoformat(), 70),
        ("Palma", FRI.isoformat(), 80),
    ]
    cities = dict.fromkeys(hit["city"] for hit in payload["results"])
    assert list(cities) == ["Lisbon", "Barcelona", "Palma"]
    assert [
        (hit["total"], hit["outbound"]["stops"], hit["outbound"]["departure"][-8:-3])
        for hit in payload["results"]
        if hit["city"] == "Palma"
    ] == [
        (80, 0, "07:00"),
        (80, 0, "18:00"),
        (80, 1, "05:00"),
        (90, 0, "06:00"),
    ]


def test_each_day_asks_the_countries_in_a_batch_and_each_named_airport_alone(
    cache_dir, transport
):
    """An origin is no destination, although its country is chosen."""
    selection = ("--countries", "ES", "--add-dest", "LIS,CIA", "--origin", "STR,BCN")

    assert run_quiet(cache_dir, *selection) == 0

    assert Counter(transport.calls) == Counter(
        (("BCN", "STR"), codes, day)
        for codes in (("GRO", "PMI"), ("LIS",), ("CIA",))
        for day in (FRI, SAT, SUN)
    )


def test_a_deep_search_asks_only_for_the_days_an_airport_was_not_answered_alone(
    transport,
):
    """Lisbon is named and fails on one day, Palma was asked in a batch."""
    start = next_friday()

    def answer(origins, destinations, day, *args, **kwargs):
        if tuple(destinations) == ("LIS",) and day == start:
            raise RuntimeError("fake outage")
        return fake_detail_results(origins, destinations, day, *args, **kwargs)

    transport.answer = answer
    destination = DestinationChoice(countries=frozenset({"ES"}), codes=("LIS",))
    client = web_client(query={"destination": destination})
    end = (start + timedelta(days=3)).isoformat()
    path, _ = finished_search(client, mode="oneway", end=end)

    def requests(city):
        choices = client.get(deep_url(path, city)).get_json()["choices"]
        return {choice["kind"]: choice["requests"] for choice in choices}

    assert requests(LISBON)["all"] == 1
    assert requests(PALMA)["all"] == 4
