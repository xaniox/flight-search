import logging
from datetime import date, timedelta
from typing import get_type_hints

import pytest
from cache_db import fetch_count
from fake_flights import fake_detail_results

from flight_search import fli_api
from flight_search.config import SearchSettings
from flight_search.detail import confirm_options, fetch_options
from flight_search.discover import run_discovery
from flight_search.fli_api import BudgetExceeded, RequestBudget
from flight_search.store import LegQuery, open_store
from flight_search.windows import DepartureWindow, ReturnWindow


def test_confirm_options_progress_hint_matches_run_discovery():
    detail_hint = get_type_hints(confirm_options)["progress"]
    discover_hint = get_type_hints(run_discovery)["progress"]

    assert detail_hint == discover_hint


# Characterization of the cached fetch flow of fetch_options.

DAY = date(2027, 3, 5)
FRA_BCN = LegQuery(
    origins=("FRA",),
    destinations=("BCN",),
    day=DAY,
    direction="out",
    restrictions=None,
    settings=SearchSettings(),
)


def _counting_transport(monkeypatch, calls, *, error=None):
    def fake_fetch_leg(origins, destinations, day, restrictions, settings):
        calls.append((tuple(origins), tuple(destinations), day))
        if error is not None:
            raise error
        return fake_detail_results(origins, destinations, day, restrictions, settings)

    monkeypatch.setattr(fli_api, "fetch_leg", fake_fetch_leg)


def _fetch(cache, budget, direction="out"):
    return fetch_options(
        origins=("FRA",),
        airports=("BCN",),
        day=DAY,
        direction=direction,
        restrictions=None,
        settings=SearchSettings(),
        cache=cache,
        budget=budget,
    )


def test_fetch_options_cold_charges_once_and_warm_hit_skips_budget(
    monkeypatch, tmp_path
):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = open_store(tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)

    cold = _fetch(cache, budget)
    warm = _fetch(cache, budget)

    assert len(calls) == 1
    assert budget.used == 1
    assert len(cold) == 2
    assert warm == cold
    cached = cache.leg(FRA_BCN)
    assert cached is not None
    assert cached.options == tuple(cold)


def test_fetch_options_without_cache_fetches_every_time(monkeypatch, tmp_path):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = open_store(tmp_path, ttl=timedelta(0))
    budget = RequestBudget(10)

    _fetch(cache, budget)
    _fetch(cache, budget)

    assert len(calls) == 2
    assert budget.used == 2


def test_fetch_options_cached_empty_list_is_a_hit(monkeypatch, tmp_path):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = open_store(tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)
    cache.put_leg(FRA_BCN, [])

    assert _fetch(cache, budget) == []
    assert calls == []
    assert budget.used == 0


def test_fetch_options_budget_error_skips_transport_and_cache(
    monkeypatch, tmp_path, caplog
):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = open_store(tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(0)
    caplog.set_level(logging.DEBUG, logger="flight_search.detail")

    with pytest.raises(BudgetExceeded):
        _fetch(cache, budget)

    assert calls == []
    assert fetch_count(tmp_path) == 0
    # The fetch is announced before the budget is charged.
    assert [record.getMessage() for record in caplog.records] == [
        "Fetching outbound 2027-03-05 from Google · BCN"
    ]


def test_fetch_options_transport_error_charges_budget_and_caches_nothing(
    monkeypatch, tmp_path
):
    calls = []
    _counting_transport(monkeypatch, calls, error=RuntimeError("boom"))
    cache = open_store(tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)

    with pytest.raises(RuntimeError, match="boom"):
        _fetch(cache, budget)

    assert len(calls) == 1
    assert budget.used == 1
    assert fetch_count(tmp_path) == 0


def test_fetch_options_logs_source_and_option_count(monkeypatch, tmp_path, caplog):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = open_store(tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)
    caplog.set_level(logging.DEBUG, logger="flight_search.detail")

    _fetch(cache, budget, direction="ret")
    _fetch(cache, budget, direction="ret")

    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 3
    assert messages[0] == "Fetching return 2027-03-05 from Google · BCN"
    assert messages[1].startswith("Return 2027-03-05 · BCN · Google in ")
    assert messages[1].endswith(" ms · options: 2")
    assert messages[2].startswith("Return 2027-03-05 · BCN · cache in ")
    assert messages[2].endswith(" ms · options: 2")


def test_a_new_run_confirms_an_explicit_airport_from_its_discovery_fetch(
    monkeypatch, tmp_path
):
    # Discovery and confirmation share one cache key: the single fetch of an
    # explicit airport answers the confirmation of a later run.
    calls = []
    _counting_transport(monkeypatch, calls)
    discovery_store = open_store(tmp_path, ttl=timedelta(hours=1))
    run_discovery(
        destinations=("BCN",),
        origins=("FRA",),
        depart_dates=[DAY],
        return_dates=[],
        depart_window=DepartureWindow(),
        return_window=ReturnWindow(),
        settings=SearchSettings(),
        cache=discovery_store,
        budget=RequestBudget(10),
        explicit=frozenset({"BCN"}),
        concurrency=1,
    )
    discovery_store.close()
    assert len(calls) == 1
    budget = RequestBudget(10)

    options = _fetch(open_store(tmp_path, ttl=timedelta(hours=1)), budget)

    assert len(calls) == 1
    assert budget.used == 0
    assert len(options) == 2


def test_cancel_after_first_confirmation_fetch(tmp_path):
    from threading import Event

    from airport_factory import airport

    from flight_search.airports import build_city_groups
    from flight_search.candidates import Candidate
    from flight_search.dates import DatePair
    from flight_search.detail import confirm_options
    from flight_search.leg_options import SearchCancelled
    from flight_search.windows import DepartureWindow, ReturnWindow

    cancel = Event()
    out, ret = date(2027, 3, 5), date(2027, 3, 7)
    [city] = build_city_groups([airport("LIS", "PT", municipality="Lisbon")])
    candidate = Candidate(city, DatePair(out, ret), 100, 100, 200)
    calls = []

    def transport(origins, destinations, day, restrictions, settings):
        calls.append((origins, destinations, day))
        cancel.set()
        return []

    with pytest.raises(SearchCancelled):
        confirm_options(
            [candidate],
            origins=("FRA",),
            settings=SearchSettings(),
            cache=open_store(tmp_path, ttl=timedelta(0)),
            budget=RequestBudget(None),
            depart_window=DepartureWindow(),
            return_window=ReturnWindow(),
            cancel=cancel,
            transport=transport,
        )
    assert calls == [(("FRA",), ("LIS",), out)]
