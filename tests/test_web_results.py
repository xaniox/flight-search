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


def test_outbound_choices_keep_costlier_flights_and_share_return_group_ids():
    from flight_search.web_results import outbound_choices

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

    projection = outbound_choices(result)
    groups = choices_by_date(projection)
    friday_group = groups[FRIDAY.isoformat()]
    saturday_group = groups[saturday.isoformat()]
    assert friday_group["city"] == "Lisbon"
    assert friday_group["country"] == "PT"
    assert flight_numbers(projection, friday_group["options"]) == {"10", "11"}
    assert flight_numbers(projection, saturday_group["options"]) == {"12"}
    [return_group_id] = friday_group["return_groups"]
    assert saturday_group["return_groups"] == [return_group_id]
    assert set(projection["return_groups"]) == {return_group_id}
    shared_return = projection["return_groups"][return_group_id]
    assert shared_return["date"] == SUNDAY.isoformat()
    [return_option_id] = shared_return["options"]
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
    from flight_search.web_results import outbound_choices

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
        projection = outbound_choices(replace(result, request=request))
        assert {group["city"] for group in projection["outbound_groups"]} == {"Lisbon"}
        groups = choices_by_date(projection)
        assert set(groups) == {FRIDAY.isoformat(), saturday.isoformat()}
        friday_group = groups[FRIDAY.isoformat()]
        assert flight_numbers(projection, friday_group["options"]) == outbound
        [sunday_id] = friday_group["return_groups"]
        assert (
            flight_numbers(
                projection, projection["return_groups"][sunday_id]["options"]
            )
            == inbound
        )
        assert projection["return_groups"][sunday_id]["date"] == SUNDAY.isoformat()
        [monday_id] = groups[saturday.isoformat()]["return_groups"]
        assert projection["return_groups"][monday_id]["date"] == monday.isoformat()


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
    [return_group_id] = group["return_groups"]
    [return_id] = choices["return_groups"][return_group_id]["options"]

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
    from flight_search.web_results import pair_results

    days = [FRIDAY + timedelta(days=offset) for offset in range(25)]
    shortlist = [candidate(LISBON, day, day + timedelta(days=2)) for day in days]
    options = {}
    for day in days:
        back = day + timedelta(days=2)
        options[("LIS", day, "out")] = (option("10", day, ("FRA", "LIS")),)
        options[("LIS", back, "ret")] = (option("20", back, ("LIS", "FRA")),)
    result = result_with(shortlist, options)
    assert len(result.itineraries()) > 20

    pairs = pair_results(result, result.request.settings)["pairs"]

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
    from flight_search.web_results import pair_results

    result = two_city_result()
    first = pair_results(result, result.request.settings)["pairs"]
    second = pair_results(result, result.request.settings)["pairs"]

    ids = [pair["id"] for pair in first]
    assert ids == [pair["id"] for pair in second]
    assert len(set(ids)) == len(ids) == 2


def test_pairs_carry_the_city_key():
    from flight_search.web_results import pair_results

    result = two_city_result()

    pairs = pair_results(result, result.request.settings)["pairs"]

    assert {pair["city"]: pair["city_key"] for pair in pairs} == {
        "Lisbon": "LIS",
        "Rome": "FCO",
    }


def test_outbound_groups_carry_the_city_key():
    from flight_search.web_results import outbound_choices

    result = two_city_result()

    groups = outbound_choices(result)["outbound_groups"]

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
    from flight_search.web_results import outbound_choices

    result = two_city_result()

    first = outbound_choices(result)
    second = outbound_choices(result)

    assert first == second
    assert len(first["options"]) == 4


def test_option_id_follows_the_flight_content_and_changes_with_its_price():
    from flight_search.web_results import outbound_choices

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
        projection = outbound_choices(result)
        [group] = projection["outbound_groups"]
        [outbound_id] = group["options"]
        [return_group_id] = group["return_groups"]
        [return_id] = projection["return_groups"][return_group_id]["options"]
        return outbound_id, return_group_id, return_id

    cheap_out, cheap_group, cheap_return = projected(100)
    dear_out, dear_group, dear_return = projected(120)

    assert dear_out != cheap_out
    assert (dear_group, dear_return) == (cheap_group, cheap_return)


def test_equal_flights_in_one_group_are_listed_once():
    from flight_search.web_results import outbound_choices

    flight = option("10", FRIDAY, ("FRA", "LIS"))
    inbound = option("20", SUNDAY, ("LIS", "FRA"))
    result = result_with(
        [candidate(LISBON, FRIDAY, SUNDAY)],
        {
            ("LIS", FRIDAY, "out"): (flight, flight),
            ("LIS", SUNDAY, "ret"): (inbound, inbound),
        },
    )

    projection = outbound_choices(result)

    [group] = projection["outbound_groups"]
    [return_group_id] = group["return_groups"]
    assert len(group["options"]) == 1
    assert len(projection["return_groups"][return_group_id]["options"]) == 1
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
    from flight_search.web_results import pair_results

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

    pairs = pair_results(result, result.request.settings)["pairs"]

    by_city = {pair["city"]: pair for pair in pairs}
    assert by_city["Lisbon"]["keys"] == {"price": 160, "travel": 500, "stops": 3}
    assert by_city["Rome"]["keys"] == {"price": 120, "travel": 230, "stops": 0}
    assert [by_city[city]["rank"] for city in ranked] == [0, 1]


def test_outbound_keys_take_the_best_compatible_return_per_key():
    """LOG-DECISION-19: stops of a ``Hinflug zuerst`` row are the outbound's
    plus the fewest of its compatible returns, like the travel time, which
    takes the shortest compatible return, and the price, the cheapest one.
    A return that leaves before the outbound lands does not count."""
    from flight_search.web_results import outbound_choices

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

    projection = outbound_choices(result)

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
    from flight_search.web_results import outbound_choices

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

    projection = outbound_choices(result)

    [group] = projection["outbound_groups"]
    [outbound_id] = group["options"]
    assert projection["options"][outbound_id]["keys"] is None


def test_outbound_ranks_follow_the_order_of_the_search_core():
    from flight_search.web_results import outbound_choices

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

    projection = outbound_choices(result)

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
    from flight_search.web_results import outbound_choices, pair_results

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

    pairs = pair_results(result, result.request.settings)["pairs"]
    assert [pair["keys"]["price"] for pair in pairs] == [20.3, 20.3]
    choices = outbound_choices(result)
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
