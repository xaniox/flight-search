"""What the server answers for a finished search: lists, prices, times, matrix.

The browser only sorts and shows this view model (ADR 0010). Each test gives
Google's flights for a few days and reads the answer of the server, so how the
server builds it stays free.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from airport_factory import airport
from fake_flights import (
    direct_flight,
    empty_detail_results,
    fixture_flight_number,
    use_provider,
)
from web_client import finished_search, web_client

FRI, SAT, SUN, MON, TUE = (date(2027, 3, day) for day in range(5, 10))
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
LISBON, ROME = "city:PT:lisbon", "metro:rome"
AIRPORTS = (
    airport("FRA", municipality="Frankfurt"),
    airport("STR", municipality="Stuttgart"),
    airport("LIS", "PT", municipality="Lisbon"),
    airport("FCO", "IT", municipality="Rome"),
    airport("CIA", "IT", municipality="Rome"),
)


def flight(
    number,
    route,
    day,
    departs="18:00",
    arrives="20:00",
    price=100.0,
    *,
    lands=None,
    operator="LH",
    **changes,
):
    """A direct Lufthansa flight along ``route`` ("FRA-LIS") on ``day``.

    It lands on the day ``lands`` if that is another one; ``changes`` replace
    fields such as ``stops`` and ``duration``.
    """
    origin, destination = route.split("-")
    option = direct_flight(
        origin,
        destination,
        f"{day}T{departs}",
        f"{lands or day}T{arrives}",
        price,
        number=number,
        operating=(operator, operator),
    )
    return replace(option, **changes)


def google_offers(monkeypatch, *flights, failing=()):
    """Google knows only ``flights``; a request for an (airport, day) in
    ``failing`` fails."""

    def search(origins, destinations, day, *_args, **_kwargs):
        if any((code, day) in failing for code in (*origins, *destinations)):
            raise RuntimeError("fake outage")
        return [
            option
            for option in flights
            if option.legs[0].origin in origins
            and option.legs[-1].destination in destinations
            and option.departure.startswith(day.isoformat())
        ]

    use_provider(monkeypatch, search)


def searched(client=None, **fields):
    """The path and the result of a search from Friday to Sunday.

    Destinations named in ``dest`` are asked for alone, so a round trip
    confirms every pair of them.
    """
    return finished_search(
        client or web_client(airports=AIRPORTS),
        **{
            "start": FRI.isoformat(),
            "end": SUN.isoformat(),
            "region": [],
            "dest": ["LIS"],
            **fields,
        },
    )


def number(option) -> str:
    return option["legs"][0]["flight_number"]


def outbound_lists(result) -> dict:
    """Per (city, day) the outbounds in their order: flight number, option and
    the entries of their returns by flight number."""
    choices = result["outbound_choices"]
    options = choices["options"]
    return {
        (group["city"], group["date"]): {
            number(options[out]): (
                {"id": out, **options[out]},
                {
                    number(options[entry["id"]]): entry
                    for entry in choices["returns_by_outbound"][out]
                },
            )
            for out in group["options"]
        }
        for group in choices["outbound_groups"]
    }


def keys(price, travel, stops):
    return {"price": price, "travel": travel, "stops": stops}


# --- The lists of a round trip -----------------------------------------------


@pytest.fixture
def weekend_in_two_cities(monkeypatch):
    """Client, path and result of a search with time windows and an airline:
    Rome with two airports and two return days, Lisbon with one return."""
    google_offers(
        monkeypatch,
        flight("30", "FRA-FCO", FRI, "18:00", "20:00", 50),
        flight("31", "FRA-CIA", FRI, "18:30", "20:30", 44),
        flight("32", "FRA-CIA", FRI, "19:00", "21:00", 60),
        flight("33", "FRA-FCO", FRI, "07:10", "09:10", 30),  # leaves too early
        flight("34", "FRA-CIA", FRI, price=20, operator="FR"),
        flight("40", "FCO-FRA", SUN, "17:00", "19:00", 60),
        flight("41", "CIA-FRA", SUN, "18:00", "20:00", 55),
        flight("42", "CIA-FRA", SUN, "20:05", "22:05", 40),  # lands too late
        flight("43", "FCO-FRA", MON, "16:00", "18:00", 70),
        flight("10", "FRA-LIS", FRI, price=100),
        flight("11", "FRA-LIS", FRI, "19:30", "21:30", 145),
        flight("20", "LIS-FRA", SUN, price=60),
        flight("21", "LIS-FRA", SUN, price=20, operator="TP"),
    )
    client = web_client(airports=AIRPORTS, query={"per_city": 2})
    return client, *searched(
        client,
        dest=["LIS", "FCO", "CIA"],
        end=MON.isoformat(),
        return_days=["sun", "mon"],
        max_nights=3,
        depart_after="17",
        return_arrive_before="21",
        airlines=["LH"],
    )


def test_the_outbound_lists_hold_every_flight_that_passes_the_filters(
    weekend_in_two_cities,
):
    _, _, result = weekend_in_two_cities

    listed = outbound_lists(result)

    friday = FRI.isoformat()
    assert {
        place: {out: set(returns) for out, (_, returns) in outbounds.items()}
        for place, outbounds in listed.items()
    } == {
        ("Rome", friday): {n: {"40", "41", "43"} for n in ("30", "31", "32")},
        ("Lisbon", friday): {"10": {"20"}, "11": {"20"}},
    }
    rome = listed["Rome", friday]
    returns = rome["30"][1]
    assert {n: entry["date"] for n, entry in returns.items()} == {
        "40": SUN.isoformat(),
        "41": SUN.isoformat(),
        "43": MON.isoformat(),
    }
    # A return shared by several outbounds is one option.
    assert len({entries["40"]["id"] for _, entries in rome.values()}) == 1
    # The rank breaks ties: distinct, and the cheaper city comes first.
    ranks = {
        n: out["rank"]
        for outbounds in listed.values()
        for n, (out, _) in outbounds.items()
    }
    assert {ranks[n] for n in ("30", "31", "32")} == {0, 1, 2}
    assert {ranks[n] for n in ("10", "11")} == {3, 4}


def test_each_confirmed_pair_is_a_combination_of_the_outbound_lists(
    weekend_in_two_cities,
):
    """The browser opens a pair in those lists, at the same price, and books
    it under the same link."""
    client, path, result = weekend_in_two_cities
    listed = outbound_lists(result)
    pairs = result["pairs"]
    # The page shows this many pairs of a city at first.
    assert result["per_city"] == 2

    # The cheapest pair per dates and airports, the open jaw through Rome too.
    assert {(number(pair["outbound"]), number(pair["return"])) for pair in pairs} == {
        *((out, back) for out in ("30", "31") for back in ("40", "41", "43")),
        ("10", "20"),
    }
    assert [pair["total"] for pair in pairs] == [99, 104, 105, 110, 114, 120, 160]
    assert [pair["rank"] for pair in pairs] == list(range(7))
    assert len({pair["id"] for pair in pairs}) == 7
    # A cell of the matrix shows the cheapest of its pairs.
    days = result["axis"]["ret"]
    assert result["matrix"]["FRA"]["pairs"][ROME][0] == {
        str(days.index(SUN.isoformat())): ["found", 99],
        str(days.index(MON.isoformat())): ["found", 114],
    }
    for pair in pairs:
        outbounds = listed[pair["city"], pair["depart_date"]]
        out, returns = outbounds[number(pair["outbound"])]
        entry = returns[number(pair["return"])]
        assert entry["date"] == pair["return_date"]
        assert entry["keys"] == pair["keys"], pair
        answer = client.get(f"{path}/booking?outbound={out['id']}&return={entry['id']}")
        assert answer.status_code == 302
        assert answer.location == pair["booking_url"]
        for link in ("booking_url", "outbound_url", "return_url"):
            assert pair[link].startswith("https://www.google.com/travel/flights")


def test_a_return_that_leaves_before_the_outbound_lands_is_no_combination(monkeypatch):
    """The keys of an outbound take the cheapest, the shortest and the most
    direct of its possible returns, each on its own."""
    late = {"departs": "18:00", "arrives": "15:00", "lands": SUN}
    google_offers(
        monkeypatch,
        flight("10", "FRA-LIS", FRI, **late, duration=200, stops=1),
        flight("20", "LIS-FRA", SUN, "12:00", "14:00", 10, duration=60),
        flight("21", "LIS-FRA", SUN, "16:00", "20:00", 40, duration=400, stops=2),
        flight("22", "LIS-FRA", SUN, "17:00", "19:00", 90, duration=100, stops=1),
        flight("23", "LIS-FRA", SUN, "17:30", "20:30", 95, duration=180),
        flight("30", "FRA-FCO", FRI, **late),
        flight("31", "FCO-FRA", SUN, "12:00", "14:00"),
    )
    client = web_client(airports=AIRPORTS)

    path, result = searched(client, dest=["LIS", "FCO"])

    listed = outbound_lists(result)
    outbound, returns = listed["Lisbon", FRI.isoformat()]["10"]
    assert outbound["keys"] == keys(140, 300, 1)
    assert {
        n: (entry["keys"], entry["stay_minutes"]) for n, entry in returns.items()
    } == {
        "21": (keys(140, 600, 3), 60),
        "22": (keys(190, 300, 2), 120),
        "23": (keys(195, 380, 1), 150),
    }
    [pair] = result["pairs"]
    assert (number(pair["return"]), pair["keys"]) == ("21", keys(140, 600, 3))
    # Rome's only return is too early.
    stranded, none = listed["Rome", FRI.isoformat()]["30"]
    assert (stranded["keys"], none) == (None, {})

    ids = {
        number(option): key
        for key, option in result["outbound_choices"]["options"].items()
    }
    for out, back in (
        (ids["10"], ids["20"]),
        (ids["21"], ids["10"]),  # swapped
        (ids["10"], "unknown"),
    ):
        answer = client.get(f"{path}/booking?outbound={out}&return={back}")
        assert answer.status_code == 404


def test_an_option_id_follows_the_flight_whatever_its_price(monkeypatch):
    """An open selection stays with its flight when a new answer changes the
    price (ADR 0010)."""

    def ids(price):
        out = flight("10", "FRA-LIS", FRI, price=price)
        back = flight("20", "LIS-FRA", SUN)
        google_offers(monkeypatch, out, back)
        _, result = searched()
        outbound, returns = outbound_lists(result)["Lisbon", FRI.isoformat()]["10"]
        [pair] = result["pairs"]
        return outbound["id"], returns["20"]["id"], pair["id"]

    assert ids(100) == ids(120)


@pytest.mark.parametrize("mode", ["oneway", "roundtrip"])
def test_a_flight_listed_at_two_prices_is_one_offer_at_the_cheaper(monkeypatch, mode):
    """Google may list one flight with two fares in the same answer. The lists
    then name one price for it, whichever fare comes first."""
    google_offers(
        monkeypatch,
        flight("10", "FRA-LIS", FRI, price=120),
        flight("10", "FRA-LIS", FRI, price=100),
        flight("20", "LIS-FRA", SUN, price=60),
        flight("20", "LIS-FRA", SUN, price=80),
    )

    _, result = searched(mode=mode)

    if mode == "oneway":
        [city] = result["cities"]
        assert [row["keys"]["price"] for row in city["rows"]] == [100]
        assert [option["price"] for option in result["options"].values()] == [100]
        return
    choices = result["outbound_choices"]
    assert sorted(option["price"] for option in choices["options"].values()) == [
        60,
        100,
    ]
    [returns] = choices["returns_by_outbound"].values()
    assert [entry["keys"]["price"] for entry in returns] == [160]
    assert [pair["total"] for pair in result["pairs"]] == [160]


def test_prices_that_look_equal_are_equal_to_the_browser(monkeypatch):
    """10.10 + 10.20 ties with 10.00 + 10.30, as the cards show it."""
    google_offers(
        monkeypatch,
        flight("10", "FRA-LIS", FRI, price=10.10),
        flight("20", "LIS-FRA", SUN, price=10.20),
        flight("30", "FRA-FCO", FRI, price=10.00),
        flight("31", "FCO-FRA", SUN, price=10.30),
    )

    _, result = searched(dest=["LIS", "FCO"])

    shown = [pair["keys"]["price"] for pair in result["pairs"]]
    for outbounds in outbound_lists(result).values():
        for outbound, returns in outbounds.values():
            shown.append(outbound["keys"]["price"])
            shown += [entry["keys"]["price"] for entry in returns.values()]
    assert shown == [20.3] * 6


def test_a_long_search_answers_every_confirmed_pair(monkeypatch):
    days = [date(2027, 3, day) for day in range(1, 31)]
    google_offers(
        monkeypatch,
        *(flight("10", "FRA-LIS", day) for day in days),
        *(flight("20", "LIS-FRA", day) for day in days),
    )

    _, result = searched(
        start=days[0].isoformat(),
        end=days[-1].isoformat(),
        depart_days=WEEKDAYS,
        return_days=WEEKDAYS,
    )

    assert sorted(pair["depart_date"] for pair in result["pairs"]) == [
        day.isoformat() for day in days[:-2]
    ]


@pytest.mark.parametrize(
    ("destination", "saturday", "arrival", "stay"),
    [
        # Clocks go forward on 28 March 2027, so that night is an hour shorter.
        ("LIS", date(2027, 3, 27), datetime(2027, 3, 27, 20, tzinfo=UTC), 21 * 60),
        ("LIS", date(2027, 3, 20), datetime(2027, 3, 20, 20, tzinfo=UTC), 22 * 60),
        ("ZZZ", date(2027, 3, 20), None, None),
    ],
    ids=["clock-change", "ordinary", "unknown-time-zone"],
)
def test_a_stay_is_real_time_at_the_destination(
    monkeypatch, destination, saturday, arrival, stay
):
    """Without a known time zone the browser shows none (ADR 0013)."""
    sunday = saturday + timedelta(days=1)
    google_offers(
        monkeypatch,
        flight("10", f"FRA-{destination}", saturday),
        flight("20", f"{destination}-FRA", sunday),
    )
    nowhere = airport("ZZZ", "PT", municipality="Nowhere")

    _, result = searched(
        web_client(airports=(*AIRPORTS, nowhere)),
        dest=[destination],
        start=saturday.isoformat(),
        end=sunday.isoformat(),
        depart_days=["sat"],
        min_nights=1,
        max_nights=1,
    )

    [pair] = result["pairs"]
    [outbounds] = outbound_lists(result).values()
    outbound, returns = outbounds["10"]
    assert outbound["arrival_utc"] == (arrival and arrival.timestamp())
    assert pair["stay_minutes"] == returns["20"]["stay_minutes"] == stay


# --- The matrix of a round trip ----------------------------------------------


def test_the_roundtrip_matrix_prefers_checked_prices_to_estimates_to_failures(
    monkeypatch,
):
    """Google prices the batch of all cities for the estimates; asked for
    Lisbon alone, to confirm the one pair of this search, it answers dearer."""
    batch = {
        ("FRA-LIS", FRI): 40,
        ("STR-LIS", FRI): 60,
        ("FRA-LIS", SAT): 50,
        ("LIS-FRA", SUN): 22,
        ("LIS-FRA", MON): 10,
        ("LIS-FRA", TUE): 30,
        ("FRA-CIA", FRI): 70,
        ("CIA-FRA", SUN): 70,
        ("FCO-FRA", SUN): 90,
        ("CIA-FRA", TUE): 75,
    }
    alone = {("FRA-LIS", FRI): 100, ("STR-LIS", FRI): 130, ("LIS-FRA", MON): 80}

    def search(origins, destinations, day, *_args, **_kwargs):
        cities = destinations if "FRA" in origins else origins
        # The airport asked for by name has one dear return and fails on two days.
        if "FCO" in cities and day in {SAT, TUE}:
            raise RuntimeError("fake outage")
        prices = alone if tuple(cities) == ("LIS",) else batch
        return [
            flight(
                fixture_flight_number(route[:3], route[4:], 0), route, when, price=price
            )
            for (route, when), price in prices.items()
            if when == day and route[:3] in origins and route[4:] in destinations
        ]

    use_provider(monkeypatch, search)
    barcelona = airport("BCN", "ES", municipality="Barcelona")
    client = web_client(airports=(*AIRPORTS, barcelona), query={"max_candidates": 1})

    _, result = searched(
        client,
        origin=["FRA", "STR"],
        countries=["PT", "ES", "IT"],
        dest=["FCO"],
        end=TUE.isoformat(),
        depart_days=["fri", "sat"],
        return_days=["sun", "mon", "tue"],
        min_nights=1,
        max_nights=4,
    )

    assert result["priced"] is True
    days = [day.isoformat() for day in (FRI, SAT, SUN, MON, TUE)]
    fri, sat, sun, mon, tue = range(5)
    assert result["axis"] == {
        "depart": days,
        "ret": days,
        "return_columns": [[sun, mon, tue], [sun, mon, tue], [], [], []],
    }
    matrix = result["matrix"]
    lisbon = matrix["FRA"]["pairs"][LISBON]
    assert lisbon == [
        {
            str(sun): ["estimate", 62],
            str(mon): ["found", 180],
            str(tue): ["estimate", 70],
        },
        {
            str(sun): ["estimate", 72],
            str(mon): ["estimate", 60],
            str(tue): ["estimate", 80],
        },
        {},
        {},
        {},
    ]
    # Each origin has its own prices.
    assert matrix["STR"]["pairs"][LISBON][fri] == {
        str(sun): ["estimate", 82],
        str(mon): ["found", 210],
        str(tue): ["estimate", 90],
    }
    assert matrix["STR"]["pairs"][LISBON][sat] == {}
    # On Sunday the cheaper of Rome's airports counts. The named one failed on
    # Saturday and Tuesday; a price of the other one counts all the same, and
    # Monday, without a flight, stays empty.
    assert matrix["FRA"]["pairs"][ROME][:2] == [
        {str(sun): ["estimate", 140], str(tue): ["estimate", 145]},
        {str(day): ["failed"] for day in (sun, mon, tue)},
    ]
    assert matrix["STR"]["pairs"][ROME][fri] == {str(tue): ["failed"]}
    # The overview takes the checked price although an estimate is lower. It
    # names the columns of the other prices instead of repeating them, which
    # keeps the answer of a long search small.
    overview = matrix["FRA"]["overview"]
    assert overview[LISBON] == [
        ["found", 180, {"return": mon, "alternatives": [sun, tue]}],
        ["estimate", 60, {"return": mon, "alternatives": [sun, tue]}],
        *[["excluded"]] * 3,
    ]
    assert overview[ROME][sat] == ["failed"]
    assert overview["metro:barcelona"][:2] == [["empty"]] * 2


def test_a_pair_checked_without_a_hit_loses_its_estimate(monkeypatch):
    """The estimate named a flight that Google does not have after all."""

    def search(origins, destinations, day, *_args, **_kwargs):
        if tuple(origins) == ("LIS",):
            return []
        return [
            flight("1", f"{start}-{end}", day)
            for start in origins
            for end in destinations
        ]

    use_provider(monkeypatch, search)

    _, result = searched(countries=["PT", "IT"], dest=[])

    assert {pair["city"] for pair in result["pairs"]} == {"Rome"}
    matrix = result["matrix"]["FRA"]
    assert matrix["pairs"][LISBON][0] == {}
    assert matrix["overview"][LISBON][0] == ["empty"]


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_a_search_without_a_flight_still_names_its_cities(monkeypatch, mode):
    """So the user can start a deep search of each."""
    use_provider(monkeypatch, empty_detail_results)

    _, result = searched(mode=mode, dest=["LIS", "FCO"])

    assert {(city["name"], city["best"]) for city in result["cities"]} == {
        ("Lisbon", None),
        ("Rome", None),
    }
    if mode == "roundtrip":
        assert result["priced"] is False
        assert result["pairs"] == []


# --- One-way -----------------------------------------------------------------


def test_oneway_flights_rank_over_the_whole_search(monkeypatch):
    dearest = flight("103", "FRA-LIS", FRI, price=180)
    google_offers(
        monkeypatch,
        flight("101", "FRA-LIS", FRI, "09:00", "11:00"),
        dearest,
        dearest,
        flight("102", "FRA-FCO", FRI),
    )

    _, result = searched(mode="oneway", end=FRI.isoformat(), dest=["LIS", "FCO"])

    assert result["count"] == len(result["options"]) == 3
    lisbon, rome = result["cities"]
    assert (lisbon["key"], rome["key"]) == (LISBON, ROME)

    def ranks(city):
        return {
            number(result["options"][row["id"]]): row["rank"] for row in city["rows"]
        }

    # At the same price the earlier departure comes first.
    assert ranks(lisbon) == {"101": 0, "103": 2}
    assert ranks(rome) == {"102": 1}
    assert (lisbon["rank"], rome["rank"]) == (0, 1)
    for city in (lisbon, rome):
        assert city["best"] == city["rows"][0]["keys"] == keys(100, 120, 0)


def test_the_oneway_matrix_shows_the_cheapest_flight_per_origin_city_and_day(
    monkeypatch,
):
    google_offers(
        monkeypatch,
        flight("1", "FRA-CIA", FRI, price=51),
        flight("2", "FRA-CIA", FRI, "09:00", "11:00", price=66),
        flight("3", "STR-CIA", FRI, price=38),
        flight("4", "FRA-FCO", TUE, price=23),
        flight("5", "FRA-CIA", TUE, price=30),
        # On Friday Rome's other airport has a price, on Monday none.
        failing={("FCO", FRI), ("CIA", MON)},
    )

    _, result = searched(
        mode="oneway",
        origin=["FRA", "STR"],
        dest=["LIS", "FCO", "CIA"],
        depart_days=["fri", "sun", "mon", "tue"],
        end=TUE.isoformat(),
    )

    assert result["origins"] == ["FRA", "STR"]
    assert result["axis"]["depart"] == [
        day.isoformat() for day in (FRI, SAT, SUN, MON, TUE)
    ]
    empty, excluded, failed = ["empty"], ["excluded"], ["failed"]
    no_flight = [empty, excluded, empty, empty, empty]
    assert result["matrix"] == {
        "FRA": {
            ROME: [["found", 51], excluded, empty, failed, ["found", 23]],
            LISBON: no_flight,
        },
        "STR": {
            ROME: [["found", 38], excluded, empty, failed, empty],
            LISBON: no_flight,
        },
    }
