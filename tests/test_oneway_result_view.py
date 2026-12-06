"""One-way price matrix cells use the executed search and its coverage."""

from datetime import date, datetime, time, timedelta

import pytest
from airport_factory import airport

from flight_search.airports import build_city_groups
from flight_search.combine import FlightOption, LegInfo
from flight_search.config import SearchSettings
from flight_search.destinations import BrowserDestinationChoice
from flight_search.oneway import (
    OnewayCity,
    OnewayFailure,
    OnewayFlight,
    OnewayQuery,
    OnewayResult,
    prepare_oneway,
)

FIRST_DAY = date(2027, 4, 16)
DEPARTURES = tuple(FIRST_DAY + timedelta(days=index) for index in range(5))
ORIGINS = ("FRA", "STR")
DESTINATIONS = (
    airport("CIA", "IT", municipality="Rome"),
    airport("FCO", "IT", municipality="Rome"),
    airport("LIS", "PT", municipality="Lisbon"),
)


def _flight(day: date, origin: str, destination: str, price: int, hour: int):
    departure = datetime.combine(day, time(hour))
    arrival = (departure + timedelta(hours=2)).isoformat()
    leg = LegInfo(
        airline="LH",
        airline_name="Lufthansa",
        flight_number=f"{hour}01",
        origin=origin,
        destination=destination,
        departure=departure.isoformat(),
        arrival=arrival,
        duration=120,
    )
    return OnewayFlight(
        day,
        FlightOption(
            price=price,
            currency="EUR",
            departure=leg.departure,
            arrival=leg.arrival,
            stops=0,
            duration=120,
            legs=(leg,),
        ),
    )


@pytest.fixture
def one_way_search():
    query = OnewayQuery(
        origins=ORIGINS,
        start=DEPARTURES[0].isoformat(),
        end=DEPARTURES[-1].isoformat(),
        depart_days=("fri", "sun", "mon", "tue"),
        destination=BrowserDestinationChoice(countries=frozenset({"IT", "PT"})),
        settings=SearchSettings(adults=2),
        batch_size=1,
    )
    plan = prepare_oneway(
        query,
        today=FIRST_DAY,
        airport_loader=lambda *, include_small: DESTINATIONS,
    )
    cities = {city.display: city for city in build_city_groups(plan.destinations)}
    friday, _, _, monday, tuesday = DEPARTURES
    found = OnewayCity(
        cities["Rome"],
        (
            _flight(tuesday, "FRA", "FCO", 23, 10),
            _flight(friday, "STR", "CIA", 38, 10),
            _flight(friday, "FRA", "CIA", 51, 9),
            _flight(friday, "FRA", "FCO", 87, 11),
        ),
    )
    result = OnewayResult(
        cities=(found,),
        failures=(
            OnewayFailure(monday, ("CIA",), "offline test outage"),
            OnewayFailure(friday, ("FCO",), "offline test outage"),
        ),
        requests=len(plan.fetches),
    )
    return result, plan, cities


def test_oneway_matrix_minimizes_each_origin_and_day_across_city_airports(
    one_way_search,
):
    from flight_search.result_view import build_oneway_view

    result, plan, cities = one_way_search
    view = build_oneway_view(result, plan=plan, per_city=1)

    assert not {"type", "revision", "query"} & set(view)
    assert view["adults"] == 2
    assert list(view["origins"]) == list(ORIGINS)
    assert list(view["axis"]["depart"]) == [day.isoformat() for day in DEPARTURES]
    rome = cities["Rome"].key
    fra = view["matrix"]["FRA"][rome]
    str_ = view["matrix"]["STR"][rome]
    assert list(fra[0][:2]) == ["found", 51]
    assert list(str_[0][:2]) == ["found", 38]
    assert list(fra[4][:2]) == ["found", 23]
    assert str_[4][0] == "empty"


def test_oneway_matrix_distinguishes_excluded_empty_and_failed(one_way_search):
    from flight_search.result_view import build_oneway_view

    result, plan, cities = one_way_search
    view = build_oneway_view(result, plan=plan, per_city=1)

    rome = cities["Rome"].key
    lisbon = cities["Lisbon"].key
    for origin in ORIGINS:
        rows = view["matrix"][origin]
        # FCO failed on Friday, but CIA has a price that day: found wins.
        assert [cell[0] for cell in rows[rome][:4]] == [
            "found",
            "excluded",
            "empty",
            "failed",
        ]
        assert [cell[0] for cell in rows[lisbon]] == [
            "empty",
            "excluded",
            "empty",
            "empty",
            "empty",
        ]
