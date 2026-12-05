"""The round-trip matrix projects the prices of the actual two search phases."""

from dataclasses import replace
from datetime import date, datetime, time, timedelta

from airport_factory import airport
from fake_flights import FakeResult
from test_web import start_search, wait_for_final_state

from flight_search import fli_api
from flight_search.config import KARLSRUHE, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.roundtrip import RoundtripQuery
from flight_search.web import create_app


def matrix_detail_results(
    origins, destinations, travel_date, _restrictions, _settings, *, return_date=None
):
    if return_date is not None:
        return []
    rows = []
    when = datetime.combine(travel_date, time(10))
    for origin in origins:
        for destination in destinations:
            outbound = origin in {"FRA", "STR"}
            broad = len(destinations if outbound else origins) > 1
            city_airport = destination if outbound else origin
            if not outbound and city_airport == "BCN" and travel_date.weekday() == 6:
                continue
            if city_airport != "LIS":
                price = 400
            elif outbound and broad:
                price = 40 if origin == "FRA" else 60
            elif outbound:
                price = 100 if origin == "FRA" else 130
            elif not broad:
                price = 80
            else:
                price = 10 if travel_date.weekday() == 5 else 22
            rows.append(FakeResult(origin, destination, price, when, 0))
    return rows


def test_roundtrip_matrix_keeps_estimates_per_outbound_origin_and_prefers_checked_prices(
    monkeypatch,
):
    monkeypatch.setattr(fli_api, "_search_results", matrix_detail_results)
    tomorrow = date.today() + timedelta(days=1)
    friday = tomorrow + timedelta(days=(4 - tomorrow.weekday()) % 7)
    saturday = friday + timedelta(days=1)
    sunday = friday + timedelta(days=2)
    client = create_app(
        RoundtripQuery(
            start=friday.isoformat(),
            end=sunday.isoformat(),
            depart_days=("fri",),
            return_days=("sat", "sun"),
            min_nights=1,
            max_nights=2,
            home=("FRA", "STR"),
            destination=DestinationChoice(region="europe"),
            center=KARLSRUHE,
            settings=SearchSettings(currency="EUR"),
            max_requests=10,
            max_candidates=1,
        ),
        configured_regions={},
        airport_loader=lambda *, include_small: (
            airport("FRA", municipality="Frankfurt"),
            airport("STR", municipality="Stuttgart"),
            airport("LIS", "PT", municipality="Lisbon"),
            airport("BCN", "ES", municipality="Barcelona"),
        ),
        cache_enabled=False,
    ).test_client()
    path = start_search(client, type="roundtrip")
    state = wait_for_final_state(client, path)

    assert state["status"] == "done", state
    result = state["result"]
    matrix = result["matrix"]
    depart_axis, return_axis = result["axis"]["depart"], result["axis"]["ret"]
    return_columns = result["axis"]["return_columns"]
    out = depart_axis.index(friday.isoformat())
    saturday_index = return_axis.index(saturday.isoformat())
    sunday_index = return_axis.index(sunday.isoformat())
    not_a_departure = depart_axis.index(saturday.isoformat())
    lisbon = next(city["key"] for city in result["cities"] if city["name"] == "Lisbon")
    barcelona = next(
        city["key"] for city in result["cities"] if city["name"] == "Barcelona"
    )

    assert return_columns[out] == [saturday_index, sunday_index]
    assert return_columns[not_a_departure] == []

    for origin, checked, estimated in [("FRA", 180, 62), ("STR", 210, 82)]:
        pairs = matrix[origin]["pairs"][lisbon]
        assert pairs[out][str(saturday_index)][:2] == ["found", checked]
        assert pairs[out][str(sunday_index)][:2] == ["estimate", estimated]
        assert pairs[not_a_departure] == {}
        barcelona_pairs = matrix[origin]["pairs"][barcelona]
        assert set(barcelona_pairs[out]) == {str(saturday_index)}
        assert barcelona_pairs[out][str(saturday_index)][:2] == ["estimate", 800]
        assert matrix[origin]["overview"][lisbon][out][:2] == ["found", checked]


# Level 1 (design note §7): cells, overview and failures straight from
# build_roundtrip_matrix, without the web layer.

FRIDAY = date(2027, 4, 16)
DAYS = tuple(FRIDAY + timedelta(days=index) for index in range(5))
FRI, SAT, SUN, MON, TUE = DAYS


def roundtrip_result():
    """Lisbon: Fri->Mon checked and found, Fri->Sun checked without a hit,
    the Saturday outbound fetch failed; Rome: the Sunday return fetch failed.
    Estimates add the outbound price of a day to the return price of a day."""
    from test_web_results import LISBON, ROME, candidate, option, result_with

    from flight_search.airports import build_city_groups
    from flight_search.dates import DatePair
    from flight_search.discover import AirportScreen, DiscoveryResult

    groups = build_city_groups(LISBON.airports + ROME.airports)
    cities = {city.codes[0]: city for city in groups}
    lisbon, rome = cities["LIS"], cities["FCO"]

    pairs = tuple(
        DatePair(depart, ret) for depart in (FRI, SAT) for ret in (SUN, MON, TUE)
    )
    result = result_with(
        [candidate(lisbon, FRI, SUN), candidate(lisbon, FRI, MON)],
        {
            (lisbon.key, FRI, "out"): (option("10", FRI, ("FRA", "LIS")),),
            (lisbon.key, MON, "ret"): (option("20", MON, ("LIS", "FRA")),),
            (lisbon.key, SUN, "ret"): (),
        },
    )
    discovery = DiscoveryResult(
        screens={
            "LIS": AirportScreen(
                "LIS",
                ret={
                    SUN.isoformat(): 25.0,
                    MON.isoformat(): 30.0,
                    TUE.isoformat(): 20.0,
                },
            ),
        },
        failures=[],
        requests=0,
        outbound_prices={("FRA", "LIS", FRI): 40.0, ("FRA", "LIS", SAT): 50.0},
        failed={("LIS", SAT, "out"), ("FCO", SUN, "ret")},
    )
    request = replace(result.request, pairs=pairs)
    return replace(result, request=request, discovery=discovery), lisbon, rome


def matrix_of(result):
    from flight_search.result_view import build_roundtrip_matrix
    from flight_search.web_results import confirmed_pairs

    pairs = confirmed_pairs(result, result.request.settings)
    return build_roundtrip_matrix(result, pairs, start=FRI, end=TUE)


def test_roundtrip_cells_prefer_checked_prices_then_estimates_then_failures():
    result, lisbon, rome = roundtrip_result()
    matrix = matrix_of(result)["matrix"]["FRA"]
    fri, sat = DAYS.index(FRI), DAYS.index(SAT)
    sun, mon, tue = DAYS.index(SUN), DAYS.index(MON), DAYS.index(TUE)

    lisbon_pairs = matrix["pairs"][lisbon.key]
    assert lisbon_pairs[fri] == {mon: ("found", 200), tue: ("estimate", 60.0)}
    # Fri->Sun was checked without a hit: no estimate (it would be 65), and
    # nothing failed, so the cell is empty.
    assert sun not in lisbon_pairs[fri]
    # The Saturday outbound fetch failed; an estimate still wins over it.
    assert lisbon_pairs[sat] == {
        sun: ("estimate", 75.0),
        mon: ("estimate", 80.0),
        tue: ("estimate", 70.0),
    }
    # Rome's Sunday return fetch failed; no other Rome cell has a price.
    rome_pairs = matrix["pairs"][rome.key]
    assert rome_pairs[fri] == rome_pairs[sat] == {sun: ("failed",)}


def test_roundtrip_overview_takes_checked_before_estimated_then_the_cheapest():
    result, lisbon, rome = roundtrip_result()
    matrix = matrix_of(result)["matrix"]["FRA"]
    fri, sat = DAYS.index(FRI), DAYS.index(SAT)

    sun, mon, tue = DAYS.index(SUN), DAYS.index(MON), DAYS.index(TUE)

    # The overview names the return column and the other priced columns,
    # whose states and prices stand in the pair cells.
    overview = matrix["overview"][lisbon.key]
    assert overview[fri] == ("found", 200, {"return": mon, "alternatives": [tue]})
    assert overview[sat] == (
        "estimate",
        70.0,
        {"return": tue, "alternatives": [sun, mon]},
    )
    assert overview[DAYS.index(SUN) :] == [("excluded",)] * 3
    assert matrix["overview"][rome.key][:2] == [("failed",), ("failed",)]


def test_a_long_roundtrip_matrix_stays_small():
    """LOG-DECISION-187: 90 days, 1-7 nights, 50 cities and two origins with an
    estimate in every allowed pair; the overview refers to the pair cells by
    column instead of repeating them."""
    import json

    from test_web_results import result_with

    from flight_search.dates import DatePair
    from flight_search.discover import AirportScreen, DiscoveryResult

    days = [FRIDAY + timedelta(days=index) for index in range(90)]
    codes = [f"Q{index:02d}" for index in range(50)]
    pairs = tuple(
        DatePair(day, day + timedelta(days=nights))
        for day in days
        for nights in range(1, 8)
        if day + timedelta(days=nights) <= days[-1]
    )
    result = result_with([], {})
    request = replace(
        result.request,
        home=("FRA", "STR"),
        destinations=tuple(
            airport(code, "XX", municipality=f"City {code}") for code in codes
        ),
        pairs=pairs,
    )
    discovery = DiscoveryResult(
        screens={
            code: AirportScreen(
                code,
                ret={
                    day.isoformat(): 50.0 + index % 7 for index, day in enumerate(days)
                },
            )
            for code in codes
        },
        failures=[],
        requests=0,
        outbound_prices={
            (origin, code, day): 40.0 + index % 5
            for origin in request.home
            for code in codes
            for index, day in enumerate(days)
        },
    )
    result = replace(result, request=request, discovery=discovery)

    from flight_search.result_view import build_roundtrip_matrix

    view = build_roundtrip_matrix(result, [], start=days[0], end=days[-1])

    assert len(pairs) > 600
    q07 = next(city["key"] for city in view["cities"] if city["name"] == "City Q07")
    assert view["matrix"]["STR"]["overview"][q07][0][0] == "estimate"
    size = len(json.dumps(view, separators=(",", ":")))
    assert size < 2_500_000, size


def test_the_matrix_says_whether_any_cell_has_a_price():
    """LOG-DECISION-188: the browser shows the result area for estimates too."""
    from flight_search.discover import DiscoveryResult

    result, _, _ = roundtrip_result()
    assert matrix_of(result)["priced"] is True

    unpriced = replace(
        result,
        shortlist=(),
        discovery=DiscoveryResult(screens={}, failures=[], requests=0),
    )
    assert matrix_of(unpriced)["priced"] is False
