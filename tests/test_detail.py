import logging
from datetime import date, timedelta
from typing import get_type_hints

import pytest
from fake_flights import fake_detail_results

from flight_search import fli_api
from flight_search.cache import Cache
from flight_search.config import SearchSettings
from flight_search.detail import _detail_key, confirm_options, fetch_options
from flight_search.discover import batch_key, run_discovery
from flight_search.fli_api import BudgetExceeded, RequestBudget


def test_confirm_options_progress_hint_matches_run_discovery():
    detail_hint = get_type_hints(confirm_options)["progress"]
    discover_hint = get_type_hints(run_discovery)["progress"]

    assert detail_hint == discover_hint


# Characterization of the cached fetch flow of fetch_options (slice K1).

DAY = date(2027, 3, 5)


def _counting_transport(monkeypatch, calls, *, error=None):
    def fake_fetch_leg(home, codes, day, direction, restrictions, settings):
        calls.append((tuple(home), tuple(codes), day, direction))
        if error is not None:
            raise error
        if direction == "out":
            origins, destinations = list(home), list(codes)
        else:
            origins, destinations = list(codes), list(home)
        return fli_api.options_from_results(
            fake_detail_results(origins, destinations, day, restrictions, settings)
        )

    monkeypatch.setattr(fli_api, "fetch_leg", fake_fetch_leg)


def _fetch(cache, budget, direction="out"):
    return fetch_options(
        home=("FRA",),
        city_codes=("BCN",),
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
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)

    cold = _fetch(cache, budget)
    warm = _fetch(cache, budget)

    assert len(calls) == 1
    assert budget.used == 1
    assert len(cold) == 2
    assert warm == cold
    key = _detail_key(("FRA",), ("BCN",), DAY, "out", SearchSettings(), None)
    assert cache.get(key) == [option.to_dict() for option in cold]


def test_fetch_options_without_cache_fetches_every_time(monkeypatch, tmp_path):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = Cache(directory=tmp_path, ttl=timedelta(0))
    budget = RequestBudget(10)

    _fetch(cache, budget)
    _fetch(cache, budget)

    assert len(calls) == 2
    assert budget.used == 2


def test_fetch_options_cached_empty_list_is_a_hit(monkeypatch, tmp_path):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)
    cache.put(_detail_key(("FRA",), ("BCN",), DAY, "out", SearchSettings(), None), [])

    assert _fetch(cache, budget) == []
    assert calls == []
    assert budget.used == 0


def test_fetch_options_undecodable_entry_is_refetched_and_replaced(
    monkeypatch, tmp_path
):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)
    key = _detail_key(("FRA",), ("BCN",), DAY, "out", SearchSettings(), None)
    cache.put(key, [{"price": 1}])

    options = _fetch(cache, budget)

    assert len(calls) == 1
    assert budget.used == 1
    assert cache.get(key) == [option.to_dict() for option in options]


def test_fetch_options_budget_error_skips_transport_and_cache(
    monkeypatch, tmp_path, caplog
):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(0)
    caplog.set_level(logging.DEBUG, logger="flight_search.detail")

    with pytest.raises(BudgetExceeded):
        _fetch(cache, budget)

    assert calls == []
    assert list(tmp_path.glob("*.json")) == []
    # The fetch is announced before the budget is charged.
    assert [record.getMessage() for record in caplog.records] == [
        "Fetching outbound 2027-03-05 from Google · BCN"
    ]


def test_fetch_options_transport_error_charges_budget_and_caches_nothing(
    monkeypatch, tmp_path
):
    calls = []
    _counting_transport(monkeypatch, calls, error=RuntimeError("boom"))
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)

    with pytest.raises(RuntimeError, match="boom"):
        _fetch(cache, budget)

    assert len(calls) == 1
    assert budget.used == 1
    assert list(tmp_path.glob("*.json")) == []


def test_fetch_options_logs_source_and_option_count(monkeypatch, tmp_path, caplog):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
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


def test_detail_and_discovery_cache_entries_stay_separate(monkeypatch, tmp_path):
    calls = []
    _counting_transport(monkeypatch, calls)
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)
    settings = SearchSettings()
    discovery_key = batch_key(("FRA",), ("BCN",), DAY, "out", settings, None)
    cache.put(discovery_key, [])

    options = _fetch(cache, budget)

    assert len(calls) == 1
    assert len(options) == 2
    assert cache.get(discovery_key) == []
    assert _detail_key(("FRA",), ("BCN",), DAY, "out", settings, None) != (
        discovery_key
    )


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

    def transport(home, codes, day, direction, restrictions, settings):
        calls.append((direction, day))
        cancel.set()
        return []

    with pytest.raises(SearchCancelled):
        confirm_options(
            [candidate],
            home=("FRA",),
            settings=SearchSettings(),
            cache=Cache(tmp_path, timedelta(0)),
            budget=RequestBudget(None),
            depart_window=DepartureWindow(),
            return_window=ReturnWindow(),
            cancel=cancel,
            transport=transport,
        )
    assert calls == [("out", out)]
