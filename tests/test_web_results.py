from dataclasses import replace
from datetime import date, time, timedelta
from unittest.mock import Mock

from airport_factory import airport
from test_web import app_for, start_search, wait_for_final_state

from flight_search.airports import CityGroup
from flight_search.candidates import Candidate
from flight_search.combine import FlightOption, LegInfo
from flight_search.config import SearchSettings
from flight_search.dates import DatePair
from flight_search.search import SearchRequest, SearchResult, SearchStats
from flight_search.windows import DepartureWindow, ReturnWindow

LISBON = CityGroup("LIS", "Lisbon", "PT", (airport("LIS", "PT"),))
ROME = CityGroup("FCO", "Rome", "IT", (airport("FCO", "IT"),))
FRIDAY = date(2026, 12, 4)
SUNDAY = FRIDAY + timedelta(days=2)


def option(
    number, day, route, *, price=100, departs="18:00", arrives="20:00", operator="LH"
):
    departure = f"{day}T{departs}"
    arrival = f"{day}T{arrives}"
    origin, destination = route
    leg = LegInfo(
        "LH",
        "Lufthansa",
        number,
        origin,
        destination,
        departure,
        arrival,
        120,
        operating_airline=operator,
    )
    return FlightOption(price, "EUR", departure, arrival, 0, 120, (leg,))


def candidate(city, depart, ret):
    return Candidate(city, DatePair(depart, ret), 100, 100, 200)


def result_with(shortlist, options, *, request=None):
    if request is None:
        request = SearchRequest(
            home=("FRA",),
            destinations=LISBON.airports + ROME.airports,
            pairs=tuple(item.pair for item in shortlist),
            depart_window=DepartureWindow(after=time(17)),
            return_window=ReturnWindow(arrive_before=time(21)),
            settings=SearchSettings(),
            batch_size=1,
            concurrency=1,
            max_candidates=10,
            per_city=3,
            airlines=frozenset({"LH"}),
        )
    return SearchResult(
        request=request,
        shortlist=tuple(shortlist),
        options=options,
        stats=SearchStats(
            2, 2, len(shortlist), 1, 1, 1, len(shortlist), len(shortlist), 0
        ),
        failures=(),
    )


def choices_by_date(projection):
    return {group["date"]: group for group in projection["outbound_groups"]}


def flight_numbers(projection, ids):
    return {projection["options"][key]["legs"][0]["flight_number"] for key in ids}


def test_outbound_choices_keep_costlier_flights_and_share_return_options():
    from flight_search.web_results import project_outbound_choices

    saturday = FRIDAY + timedelta(days=1)
    cheap = option("10", FRIDAY, ("FRA", "LIS"))
    costlier = option("11", FRIDAY, ("FRA", "LIS"), price=145)
    following = option("12", saturday, ("FRA", "LIS"))
    inbound = option("20", SUNDAY, ("LIS", "FRA"))
    result = result_with(
        [candidate(LISBON, FRIDAY, SUNDAY), candidate(LISBON, saturday, SUNDAY)],
        {
            ("LIS", FRIDAY, "out"): (cheap, costlier),
            ("LIS", saturday, "out"): (following,),
            ("LIS", SUNDAY, "ret"): (inbound,),
        },
    )
    assert {pair.out for pair in result.itineraries()} == {cheap, following}

    projection = project_outbound_choices(result).payload()
    assert set(projection) == {"options", "outbound_groups", "returns_by_outbound"}
    groups = choices_by_date(projection)
    friday_group = groups[FRIDAY.isoformat()]
    saturday_group = groups[saturday.isoformat()]
    for group in projection["outbound_groups"]:
        assert set(group) == {"city_key", "city", "country", "date", "options"}
    assert friday_group["city"] == "Lisbon"
    assert friday_group["country"] == "PT"
    assert flight_numbers(projection, friday_group["options"]) == {"10", "11"}
    assert flight_numbers(projection, saturday_group["options"]) == {"12"}
    returns = projection["returns_by_outbound"]
    listed = [*friday_group["options"], *saturday_group["options"]]
    assert {(row["id"], row["date"]) for out in listed for row in returns[out]} == {
        (returns[listed[0]][0]["id"], SUNDAY.isoformat())
    }
    return_option_id = returns[listed[0]][0]["id"]
    returned = projection["options"][return_option_id]
    assert returned["legs"][0]["flight_number"] == "20"
    assert returned["price"] == 100
    assert returned["currency"] == "EUR"
    assert returned["departure"] == inbound.departure
    assert returned["arrival"] == inbound.arrival
    assert returned["duration"] == 120
    assert returned["segments"] == 1
    assert returned["layovers"] == []
    assert returned["booking_url"].startswith("https://www.google.com/travel/flights")


def test_outbound_choices_apply_shortlist_windows_and_codeshare_filter():
    from flight_search.web_results import project_outbound_choices

    saturday = FRIDAY + timedelta(days=1)
    monday = SUNDAY + timedelta(days=1)
    result = result_with(
        [
            candidate(LISBON, FRIDAY, SUNDAY),
            candidate(LISBON, saturday, monday),
            candidate(ROME, FRIDAY, SUNDAY),
        ],
        {
            ("LIS", FRIDAY, "out"): (
                option("10", FRIDAY, ("FRA", "LIS")),
                option("11", FRIDAY, ("FRA", "LIS"), departs="16:00"),
                option("12", FRIDAY, ("FRA", "LIS"), operator="TP"),
            ),
            ("LIS", saturday, "out"): (option("13", saturday, ("FRA", "LIS")),),
            ("LIS", SUNDAY, "ret"): (
                option("20", SUNDAY, ("LIS", "FRA")),
                option("21", SUNDAY, ("LIS", "FRA"), arrives="22:00"),
                option("22", SUNDAY, ("LIS", "FRA"), operator="TP"),
            ),
            ("LIS", monday, "ret"): (option("23", monday, ("LIS", "FRA")),),
            ("FCO", FRIDAY, "out"): (option("30", FRIDAY, ("FRA", "FCO")),),
            ("FCO", SUNDAY, "ret"): (
                option("31", SUNDAY, ("FCO", "FRA"), arrives="22:00"),
            ),
        },
    )

    for allow_codeshare, outbound, inbound in (
        (False, {"10"}, {"20"}),
        (True, {"10", "12"}, {"20", "22"}),
    ):
        request = replace(result.request, allow_codeshare=allow_codeshare)
        projection = project_outbound_choices(
            replace(result, request=request)
        ).payload()
        assert {group["city"] for group in projection["outbound_groups"]} == {"Lisbon"}
        groups = choices_by_date(projection)
        assert set(groups) == {FRIDAY.isoformat(), saturday.isoformat()}
        friday_group = groups[FRIDAY.isoformat()]
        assert flight_numbers(projection, friday_group["options"]) == outbound
        returns = projection["returns_by_outbound"]
        for outbound_id in friday_group["options"]:
            rows = returns[outbound_id]
            assert flight_numbers(projection, [row["id"] for row in rows]) == inbound
            assert {row["date"] for row in rows} == {SUNDAY.isoformat()}
        for outbound_id in groups[saturday.isoformat()]["options"]:
            rows = returns[outbound_id]
            assert {row["date"] for row in rows} == {monday.isoformat()}


def test_search_status_and_booking_reuse_confirmed_options():
    def run(request, **_):
        pair = request.pairs[0]
        return result_with(
            [candidate(LISBON, pair.depart, pair.ret)],
            {
                ("LIS", pair.depart, "out"): (
                    option("10", pair.depart, ("FRA", "LIS")),
                ),
                ("LIS", pair.ret, "ret"): (option("20", pair.ret, ("LIS", "FRA")),),
            },
            request=request,
        )

    runner = Mock(side_effect=run)
    client = app_for(runner).test_client()
    path = start_search(client, regions=["europe"])
    state = wait_for_final_state(client, path)
    assert state["status"] == "done", state
    assert client.get(path).get_json() == state
    [pair] = state["result"]["pairs"]
    assert pair["city"] == "Lisbon"
    choices = state["result"]["outbound_choices"]
    [group] = choices["outbound_groups"]
    [outbound_id] = group["options"]
    [return_entry] = choices["returns_by_outbound"][outbound_id]
    return_id = return_entry["id"]

    url = f"{path}/booking"
    booking = client.get(
        url, query_string={"outbound": outbound_id, "return": return_id}
    )
    assert 300 <= booking.status_code < 400
    assert booking.location.startswith("https://www.google.com/travel/flights")
    invalid = client.get(
        url, query_string={"outbound": outbound_id, "return": outbound_id}
    )
    assert invalid.status_code == 404
    unknown = client.get(
        url, query_string={"outbound": outbound_id, "return": "unknown"}
    )
    assert unknown.status_code == 404
    runner.assert_called_once()


def test_pair_results_keep_every_confirmed_itinerary():
    from flight_search.web_results import confirmed_pairs, pair_payload

    days = [FRIDAY + timedelta(days=offset) for offset in range(25)]
    shortlist = [candidate(LISBON, day, day + timedelta(days=2)) for day in days]
    options = {}
    for day in days:
        back = day + timedelta(days=2)
        options[("LIS", day, "out")] = (option("10", day, ("FRA", "LIS")),)
        options[("LIS", back, "ret")] = (option("20", back, ("LIS", "FRA")),)
    result = result_with(shortlist, options)
    assert len(result.itineraries()) > 20

    pairs = pair_payload(confirmed_pairs(result, result.request.settings))["pairs"]

    assert len(pairs) == len(result.itineraries())


def two_city_result():
    return result_with(
        [candidate(LISBON, FRIDAY, SUNDAY), candidate(ROME, FRIDAY, SUNDAY)],
        {
            ("LIS", FRIDAY, "out"): (option("10", FRIDAY, ("FRA", "LIS")),),
            ("LIS", SUNDAY, "ret"): (option("20", SUNDAY, ("LIS", "FRA")),),
            ("FCO", FRIDAY, "out"): (option("30", FRIDAY, ("FRA", "FCO")),),
            ("FCO", SUNDAY, "ret"): (option("31", SUNDAY, ("FCO", "FRA")),),
        },
    )


def test_pair_ids_are_stable_and_unique_per_result():
    from flight_search.web_results import confirmed_pairs, pair_payload

    result = two_city_result()
    first = pair_payload(confirmed_pairs(result, result.request.settings))["pairs"]
    second = pair_payload(confirmed_pairs(result, result.request.settings))["pairs"]

    ids = [pair["id"] for pair in first]
    assert ids == [pair["id"] for pair in second]
    assert len(set(ids)) == len(ids) == 2


def test_pairs_carry_the_city_key():
    from flight_search.web_results import confirmed_pairs, pair_payload

    result = two_city_result()

    pairs = pair_payload(confirmed_pairs(result, result.request.settings))["pairs"]

    assert {pair["city"]: pair["city_key"] for pair in pairs} == {
        "Lisbon": "LIS",
        "Rome": "FCO",
    }


def test_outbound_groups_carry_the_city_key():
    from flight_search.web_results import project_outbound_choices

    result = two_city_result()

    groups = project_outbound_choices(result).payload()["outbound_groups"]

    assert {group["city"]: group["city_key"] for group in groups} == {
        "Lisbon": "LIS",
        "Rome": "FCO",
    }


def test_search_state_carries_the_per_city_limit():
    def run(request, **_):
        assert request.per_city == 2
        pair = request.pairs[0]
        return result_with(
            [candidate(LISBON, pair.depart, pair.ret)],
            {
                ("LIS", pair.depart, "out"): (
                    option("10", pair.depart, ("FRA", "LIS")),
                ),
                ("LIS", pair.ret, "ret"): (option("20", pair.ret, ("LIS", "FRA")),),
            },
            request=request,
        )

    client = app_for(Mock(side_effect=run), per_city=2).test_client()
    path = start_search(client, regions=["europe"])
    state = wait_for_final_state(client, path)

    assert state["status"] == "done", state
    assert state["result"]["per_city"] == 2


def test_option_and_group_ids_are_the_same_for_the_same_result():
    from flight_search.web_results import project_outbound_choices

    result = two_city_result()

    first = project_outbound_choices(result).payload()
    second = project_outbound_choices(result).payload()

    assert first == second
    assert len(first["options"]) == 4


def test_option_id_follows_the_flight_content_and_changes_with_its_price():
    from flight_search.web_results import project_outbound_choices

    def projected(outbound_price):
        result = result_with(
            [candidate(LISBON, FRIDAY, SUNDAY)],
            {
                ("LIS", FRIDAY, "out"): (
                    option("10", FRIDAY, ("FRA", "LIS"), price=outbound_price),
                ),
                ("LIS", SUNDAY, "ret"): (option("20", SUNDAY, ("LIS", "FRA")),),
            },
        )
        projection = project_outbound_choices(result).payload()
        [group] = projection["outbound_groups"]
        [outbound_id] = group["options"]
        [return_entry] = projection["returns_by_outbound"][outbound_id]
        return outbound_id, return_entry["id"]

    cheap_out, cheap_return = projected(100)
    dear_out, dear_return = projected(120)

    assert dear_out != cheap_out
    assert dear_return == cheap_return


def test_equal_flights_in_one_group_are_listed_once():
    from flight_search.web_results import project_outbound_choices

    flight = option("10", FRIDAY, ("FRA", "LIS"))
    inbound = option("20", SUNDAY, ("LIS", "FRA"))
    result = result_with(
        [candidate(LISBON, FRIDAY, SUNDAY)],
        {
            ("LIS", FRIDAY, "out"): (flight, flight),
            ("LIS", SUNDAY, "ret"): (inbound, inbound),
        },
    )

    projection = project_outbound_choices(result).payload()

    [group] = projection["outbound_groups"]
    [outbound_id] = group["options"]
    assert len(projection["returns_by_outbound"][outbound_id]) == 1
    assert len(projection["options"]) == 2


# Sort keys and rank (slice 2, design note §4): every row the browser sorts
# carries ``keys = {price, travel, stops}`` and ``rank``, the position in the
# ranking of the search core that breaks ties (LOG-DECISION-43).


def flight(number, depart_at, arrive_at, route, *, price, duration, stops):
    origin, destination = route
    leg = LegInfo(
        "LH", "Lufthansa", number, origin, destination, depart_at, arrive_at, 60
    )
    return FlightOption(price, "EUR", depart_at, arrive_at, stops, duration, (leg,))


def test_pairs_carry_keys_summed_over_both_directions_and_the_core_rank():
    from flight_search.web_results import confirmed_pairs, pair_payload

    result = result_with(
        [candidate(LISBON, FRIDAY, SUNDAY), candidate(ROME, FRIDAY, SUNDAY)],
        {
            ("LIS", FRIDAY, "out"): (
                flight(
                    "10",
                    f"{FRIDAY}T18:00",
                    f"{FRIDAY}T20:00",
                    ("FRA", "LIS"),
                    price=100,
                    duration=200,
                    stops=1,
                ),
            ),
            ("LIS", SUNDAY, "ret"): (
                flight(
                    "20",
                    f"{SUNDAY}T18:00",
                    f"{SUNDAY}T20:00",
                    ("LIS", "FRA"),
                    price=60,
                    duration=300,
                    stops=2,
                ),
            ),
            ("FCO", FRIDAY, "out"): (
                flight(
                    "30",
                    f"{FRIDAY}T18:00",
                    f"{FRIDAY}T20:00",
                    ("FRA", "FCO"),
                    price=70,
                    duration=120,
                    stops=0,
                ),
            ),
            ("FCO", SUNDAY, "ret"): (
                flight(
                    "31",
                    f"{SUNDAY}T18:00",
                    f"{SUNDAY}T20:00",
                    ("FCO", "FRA"),
                    price=50,
                    duration=110,
                    stops=0,
                ),
            ),
        },
    )
    ranked = [pair.city for pair in result.itineraries()]

    pairs = pair_payload(confirmed_pairs(result, result.request.settings))["pairs"]

    by_city = {pair["city"]: pair for pair in pairs}
    assert by_city["Lisbon"]["keys"] == {"price": 160, "travel": 500, "stops": 3}
    assert by_city["Rome"]["keys"] == {"price": 120, "travel": 230, "stops": 0}
    assert [by_city[city]["rank"] for city in ranked] == [0, 1]


def test_outbound_keys_take_the_best_compatible_return_per_key():
    """LOG-DECISION-19: stops of an ``Outbound first`` row are the outbound's
    plus the fewest of its compatible returns, like the travel time, which
    takes the shortest compatible return, and the price, the cheapest one.
    A return that leaves before the outbound lands does not count."""
    from flight_search.web_results import project_outbound_choices

    outbound = flight(
        "10",
        f"{FRIDAY}T18:00",
        f"{SUNDAY}T15:00",
        ("FRA", "LIS"),
        price=100,
        duration=200,
        stops=1,
    )
    too_early = flight(
        "20",
        f"{SUNDAY}T12:00",
        f"{SUNDAY}T14:00",
        ("LIS", "FRA"),
        price=10,
        duration=60,
        stops=0,
    )
    cheap = flight(
        "21",
        f"{SUNDAY}T16:00",
        f"{SUNDAY}T20:00",
        ("LIS", "FRA"),
        price=40,
        duration=400,
        stops=2,
    )
    short = flight(
        "22",
        f"{SUNDAY}T17:00",
        f"{SUNDAY}T19:00",
        ("LIS", "FRA"),
        price=90,
        duration=100,
        stops=1,
    )
    direct = flight(
        "23",
        f"{SUNDAY}T17:30",
        f"{SUNDAY}T20:30",
        ("LIS", "FRA"),
        price=95,
        duration=180,
        stops=0,
    )
    result = result_with(
        [candidate(LISBON, FRIDAY, SUNDAY)],
        {
            ("LIS", FRIDAY, "out"): (outbound,),
            ("LIS", SUNDAY, "ret"): (too_early, cheap, short, direct),
        },
    )

    projection = project_outbound_choices(result).payload()

    [group] = projection["outbound_groups"]
    [outbound_id] = group["options"]
    assert projection["options"][outbound_id]["keys"] == {
        "price": 140,
        "travel": 300,
        "stops": 1,
    }
    returns = projection["returns_by_outbound"][outbound_id]
    by_flight = {
        next(iter(flight_numbers(projection, [row["id"]]))): row for row in returns
    }
    assert set(by_flight) == {"21", "22", "23"}
    assert by_flight["21"]["keys"] == {"price": 140, "travel": 600, "stops": 3}
    assert by_flight["22"]["keys"] == {"price": 190, "travel": 300, "stops": 2}
    assert by_flight["23"]["keys"] == {"price": 195, "travel": 380, "stops": 1}
    assert [by_flight[n]["stay_minutes"] for n in ("21", "22", "23")] == [60, 120, 150]
    assert {row["date"] for row in returns} == {SUNDAY.isoformat()}
    assert len({row["rank"] for row in returns}) == 3


def test_an_outbound_without_a_compatible_return_has_no_keys():
    from flight_search.web_results import project_outbound_choices

    outbound = flight(
        "10",
        f"{FRIDAY}T18:00",
        f"{SUNDAY}T15:00",
        ("FRA", "LIS"),
        price=100,
        duration=200,
        stops=0,
    )
    too_early = flight(
        "20",
        f"{SUNDAY}T12:00",
        f"{SUNDAY}T14:00",
        ("LIS", "FRA"),
        price=10,
        duration=60,
        stops=0,
    )
    result = result_with(
        [candidate(LISBON, FRIDAY, SUNDAY)],
        {("LIS", FRIDAY, "out"): (outbound,), ("LIS", SUNDAY, "ret"): (too_early,)},
    )

    projection = project_outbound_choices(result).payload()

    [group] = projection["outbound_groups"]
    [outbound_id] = group["options"]
    assert projection["options"][outbound_id]["keys"] is None


def test_outbound_ranks_follow_the_order_of_the_search_core():
    from flight_search.web_results import project_outbound_choices

    saturday = FRIDAY + timedelta(days=1)
    result = result_with(
        [
            candidate(ROME, FRIDAY, SUNDAY),
            candidate(LISBON, FRIDAY, SUNDAY),
            candidate(LISBON, saturday, SUNDAY),
        ],
        {
            ("FCO", FRIDAY, "out"): (option("30", FRIDAY, ("FRA", "FCO")),),
            ("FCO", SUNDAY, "ret"): (option("31", SUNDAY, ("FCO", "FRA")),),
            ("LIS", FRIDAY, "out"): (
                option("10", FRIDAY, ("FRA", "LIS")),
                option("11", FRIDAY, ("FRA", "LIS"), price=145),
            ),
            ("LIS", saturday, "out"): (option("12", saturday, ("FRA", "LIS")),),
            ("LIS", SUNDAY, "ret"): (option("20", SUNDAY, ("LIS", "FRA")),),
        },
    )

    projection = project_outbound_choices(result).payload()

    listed = [
        option_id
        for group in projection["outbound_groups"]
        for option_id in group["options"]
    ]
    assert flight_numbers(projection, listed[:1]) == {"30"}
    assert [projection["options"][key]["rank"] for key in listed] == [0, 1, 2, 3]


def test_search_state_sends_the_keys_and_rank_of_each_pair():
    def run(request, **_):
        pair = request.pairs[0]
        return result_with(
            [candidate(LISBON, pair.depart, pair.ret)],
            {
                ("LIS", pair.depart, "out"): (
                    option("10", pair.depart, ("FRA", "LIS")),
                ),
                ("LIS", pair.ret, "ret"): (option("20", pair.ret, ("LIS", "FRA")),),
            },
            request=request,
        )

    client = app_for(Mock(side_effect=run)).test_client()
    path = start_search(client, regions=["europe"])
    state = wait_for_final_state(client, path)

    assert state["status"] == "done", state
    [pair] = state["result"]["pairs"]
    assert pair["keys"] == {"price": 200, "travel": 240, "stops": 0}
    assert pair["rank"] == 0
    choices = state["result"]["outbound_choices"]
    [group] = choices["outbound_groups"]
    [outbound_id] = group["options"]
    assert choices["options"][outbound_id]["keys"] == pair["keys"]
    assert choices["options"][outbound_id]["rank"] == 0


def test_price_keys_round_to_cents_so_equal_prices_tie():
    """LOG-DECISION-43: a tie in price is the price the card shows, so the
    key is the sum rounded to cents (10.10 + 10.20 ties with 10.00 + 10.30)."""
    from flight_search.web_results import (
        confirmed_pairs,
        pair_payload,
        project_outbound_choices,
    )

    def trip(route, out_price, ret_price):
        out = flight(
            "10" + route,
            f"{FRIDAY}T18:00",
            f"{FRIDAY}T20:00",
            ("FRA", route),
            price=out_price,
            duration=120,
            stops=0,
        )
        ret = flight(
            "20" + route,
            f"{SUNDAY}T18:00",
            f"{SUNDAY}T20:00",
            (route, "FRA"),
            price=ret_price,
            duration=120,
            stops=0,
        )
        return {(route, FRIDAY, "out"): (out,), (route, SUNDAY, "ret"): (ret,)}

    result = result_with(
        [candidate(LISBON, FRIDAY, SUNDAY), candidate(ROME, FRIDAY, SUNDAY)],
        trip("LIS", 10.10, 10.20) | trip("FCO", 10.00, 10.30),
    )

    pairs = pair_payload(confirmed_pairs(result, result.request.settings))["pairs"]
    assert [pair["keys"]["price"] for pair in pairs] == [20.3, 20.3]
    choices = project_outbound_choices(result).payload()
    options = choices["options"]
    assert sorted(o["keys"]["price"] for o in options.values() if "keys" in o) == [
        20.3,
        20.3,
    ]
    assert sorted(
        row["keys"]["price"]
        for returns in choices["returns_by_outbound"].values()
        for row in returns
    ) == [20.3, 20.3]


def test_oneway_results_rank_price_ties_globally_and_report_each_citys_best():
    from flight_search.oneway import OnewayCity, OnewayFlight, OnewayResult
    from flight_search.web_results import oneway_results

    early = OnewayFlight(
        FRIDAY, option("101", FRIDAY, ("FRA", "LIS"), departs="09:00", arrives="11:00")
    )
    late = OnewayFlight(FRIDAY, option("102", FRIDAY, ("FRA", "FCO")))
    expensive = OnewayFlight(FRIDAY, option("103", FRIDAY, ("FRA", "LIS"), price=180))
    result = OnewayResult(
        cities=(
            OnewayCity(LISBON, (early, expensive, expensive)),
            OnewayCity(ROME, (late,)),
        ),
        failures=(),
        requests=1,
    )

    projection = oneway_results(result, SearchSettings())

    assert projection["count"] == len(projection["options"]) == 3
    lisbon, rome = projection["cities"]
    assert (lisbon["key"], rome["key"]) == ("LIS", "FCO")
    assert [row["rank"] for row in lisbon["rows"]] == [0, 2]
    assert [row["rank"] for row in rome["rows"]] == [1]
    assert (lisbon["rank"], rome["rank"]) == (0, 1)
    for city in (lisbon, rome):
        assert city["best"] == {"price": 100, "travel": 120, "stops": 0}
        assert city["best"] == city["rows"][0]["keys"]


ROME_AIRPORTS = CityGroup(
    "ROM", "Rome", "IT", (airport("FCO", "IT"), airport("CIA", "IT"))
)


def as_listed(listed: dict, flight: dict) -> bool:
    """Whether an option of ``outbound_choices`` is the flight of a pair."""
    return {key: listed.get(key) for key in flight} == flight


def test_every_confirmed_pair_is_a_combination_of_the_outbound_choices():
    """Design note P4 §5.2, §10: the browser builds every combination of a
    date pair from ``outbound_choices`` (LOG-DECISION-88), so each confirmed
    pair, one per airport of a city (LOG-DECISION-89), is one of them, at the
    same total. The flights outside the time windows leave both alike."""
    from flight_search.web_results import (
        confirmed_pairs,
        pair_payload,
        project_outbound_choices,
    )

    monday = SUNDAY + timedelta(days=1)

    def two_hours_later(departs):
        return f"{int(departs[:2]) + 2:02d}{departs[2:]}"

    def out(number, airport_code, departs, price):
        return option(
            number,
            FRIDAY,
            ("FRA", airport_code),
            price=price,
            departs=departs,
            arrives=two_hours_later(departs),
        )

    def back(number, day, airport_code, departs, price):
        return option(
            number,
            day,
            (airport_code, "FRA"),
            price=price,
            departs=departs,
            arrives=two_hours_later(departs),
        )

    result = result_with(
        [
            candidate(ROME_AIRPORTS, FRIDAY, SUNDAY),
            candidate(ROME_AIRPORTS, FRIDAY, monday),
            candidate(LISBON, FRIDAY, SUNDAY),
        ],
        {
            ("ROM", FRIDAY, "out"): (
                out("30", "FCO", "18:00", 50),
                out("31", "CIA", "18:30", 44),
                out("32", "CIA", "19:00", 60),
                # Before the outbound window of 17:00.
                out("33", "FCO", "07:10", 30),
            ),
            ("ROM", SUNDAY, "ret"): (
                back("40", SUNDAY, "FCO", "17:00", 60),
                back("41", SUNDAY, "CIA", "18:00", 55),
                # Lands after the return window of 21:00.
                back("42", SUNDAY, "CIA", "20:05", 40),
            ),
            ("ROM", monday, "ret"): (back("43", monday, "FCO", "16:00", 70),),
            ("LIS", FRIDAY, "out"): (
                out("10", "LIS", "18:00", 100),
                out("11", "LIS", "19:30", 100),
            ),
            ("LIS", SUNDAY, "ret"): (back("20", SUNDAY, "LIS", "18:00", 60),),
        },
    )

    pairs = pair_payload(confirmed_pairs(result, result.request.settings))["pairs"]
    choices = project_outbound_choices(result).payload()

    places = {
        (pair["outbound"]["legs"][0]["destination"], pair["return_date"])
        for pair in pairs
    }
    assert {("FCO", SUNDAY.isoformat()), ("CIA", SUNDAY.isoformat())} <= places
    assert ("FCO", monday.isoformat()) in places
    for pair in pairs:
        (group,) = [
            group
            for group in choices["outbound_groups"]
            if (group["city_key"], group["date"])
            == (pair["city_key"], pair["depart_date"])
        ]
        matches = [
            entry
            for outbound_id in group["options"]
            if as_listed(choices["options"][outbound_id], pair["outbound"])
            for entry in choices["returns_by_outbound"][outbound_id]
            if entry["date"] == pair["return_date"]
            and as_listed(choices["options"][entry["id"]], pair["return"])
        ]
        assert len(matches) == 1, pair
        assert matches[0]["keys"]["price"] == pair["keys"]["price"], pair
