from dataclasses import replace
from datetime import date, time, timedelta
from unittest.mock import Mock

import pytest
from airport_factory import airport
from cache_db import age_rows, cache_file
from fake_flights import fake_detail_results
from search_inputs import KARLSRUHE

from flight_search.airports import AirportInfo
from flight_search.config import SearchSettings
from flight_search.dates import DatePair
from flight_search.destinations import DestinationChoice
from flight_search.fli_api import RequestBudget
from flight_search.search import SearchRequest
from flight_search.store import FlightStore, LegQuery

TODAY = date(2026, 12, 1)
LISBON = AirportInfo(
    "LIS", "Lisbon Airport", "Lisbon", "PT", "large_airport", "EU", 38.77, -9.13
)


def roundtrip_query(*, max_requests: int = 20):
    from flight_search.roundtrip import RoundtripQuery

    return RoundtripQuery(
        start="2026-12-04",
        end="2026-12-13",
        depart_days=("fri",),
        return_days=("sun",),
        min_nights=2,
        max_nights=2,
        origins=("FRA",),
        destination=DestinationChoice(codes=("LIS",)),
        center=KARLSRUHE,
        settings=SearchSettings(adults=2, currency="CHF"),
        max_requests=max_requests,
        max_candidates=3,
    )


def test_prepare_roundtrip_resolves_structured_search():
    from flight_search.roundtrip import prepare_roundtrip

    query = replace(
        roundtrip_query(),
        destination=DestinationChoice(codes=("LIS", "ZZZ")),
        depart_after="17:30",
        return_arrive_before="22:15",
        airline_codes=(" lh ", "u2", "LH"),
        allow_codeshare=True,
        batch_size=1,
    )
    airport_loader = Mock(return_value=(LISBON,))

    plan = prepare_roundtrip(query, today=TODAY, airport_loader=airport_loader)

    airport_loader.assert_called_once()
    assert isinstance(plan.request, SearchRequest)
    assert plan.request.origins == ("FRA",)
    assert plan.request.destinations == (LISBON,)
    assert list(plan.warnings) == ["Unknown or unsupported destination code: ZZZ"]
    assert plan.request.pairs == (
        DatePair(date(2026, 12, 4), date(2026, 12, 6)),
        DatePair(date(2026, 12, 11), date(2026, 12, 13)),
    )
    assert plan.request.depart_window.after == time(17, 30)
    assert plan.request.return_window.arrive_before == time(22, 15)
    assert plan.request.settings == query.settings
    assert plan.request.airlines == frozenset({"LH", "U2"})
    assert plan.request.allow_codeshare is True
    assert plan.request.batch_size == 1
    assert plan.request.max_candidates == 3
    # LIS is fetched alone and reused, no confirmation fetch.
    assert plan.estimated_requests == 4


def test_origins_are_never_destinations():
    from flight_search.roundtrip import resolve_roundtrip_destinations

    selection = resolve_roundtrip_destinations(
        ("FRA",),
        DestinationChoice(countries=frozenset({"DE"}), codes=("FRA",)),
        center=KARLSRUHE,
        airport_loader=lambda **_: (airport("FRA"), airport("STR")),
    )

    assert [a.iata for a in selection.destinations] == ["STR"]
    assert selection.explicit == frozenset()


def test_prepare_roundtrip_rejects_past_start_before_loading_airports():
    from flight_search.roundtrip import RoundtripError, prepare_roundtrip

    airport_loader = Mock(side_effect=AssertionError("unexpected airport load"))

    with pytest.raises(RoundtripError, match="in the past"):
        prepare_roundtrip(
            roundtrip_query(), today=date(2026, 12, 5), airport_loader=airport_loader
        )

    airport_loader.assert_not_called()


@pytest.mark.parametrize(
    "fetch_age, readable",
    [(timedelta(minutes=29), True), (timedelta(minutes=31), False)],
)
def test_create_search_resources_uses_the_supplied_cache_settings_and_limit(
    tmp_path, fetch_age, readable
):
    from flight_search.search_setup import create_search_resources

    cache, budget = create_search_resources(
        cache_dir=tmp_path, cache_ttl="30m", cache_enabled=True, request_limit=4
    )
    leg = LegQuery(
        trip_origins=("FRA",),
        trip_destinations=("LIS",),
        day=TODAY,
        direction="out",
        restrictions=None,
        settings=SearchSettings(),
    )
    cache.put_leg(leg, fake_detail_results(["FRA"], ["LIS"], TODAY, None, None))
    age_rows(tmp_path, by=fetch_age)

    assert isinstance(cache, FlightStore)
    assert cache.active is True
    assert cache_file(tmp_path).is_file()
    assert (cache.latest_fetch(leg) is not None) is readable
    cache.close()
    assert isinstance(budget, RequestBudget)
    assert budget.limit == 4
    assert budget.used == 0


def test_create_search_resources_without_the_cache_opens_no_file(tmp_path):
    from flight_search.search_setup import create_search_resources

    cache, _ = create_search_resources(
        cache_dir=tmp_path, cache_ttl="30m", cache_enabled=False, request_limit=4
    )

    assert cache.active is False
    assert not cache_file(tmp_path).exists()


def test_prepare_roundtrip_rejects_too_many_date_pairs_even_without_budget(monkeypatch):
    from flight_search import roundtrip
    from flight_search.roundtrip import RoundtripDatePairError, prepare_roundtrip

    def unexpected_expansion(*args, **kwargs):
        pytest.fail("expanded date pairs before the pair limit check")

    monkeypatch.setattr(roundtrip, "expand_date_pairs", unexpected_expansion)
    query = replace(
        roundtrip_query(max_requests=1_000_000),
        start="2027-01-01",
        end="2035-01-01",
        depart_days=("mon", "tue", "wed", "thu", "fri", "sat", "sun"),
        return_days=("mon", "tue", "wed", "thu", "fri", "sat", "sun"),
        min_nights=0,
        max_nights=3000,
    )
    airport_loader = Mock(return_value=(LISBON,))

    with pytest.raises(RoundtripDatePairError) as raised:
        prepare_roundtrip(query, today=TODAY, airport_loader=airport_loader)

    assert raised.value.date_pairs == 4_273_426
    assert raised.value.max_date_pairs == roundtrip.MAX_DATE_PAIRS == 100_000
    assert "Date pairs (4273426) exceed the limit (100000)" in str(raised.value)
