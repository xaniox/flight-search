"""A new search loads the pairs and legs whose fetches are all cached, without
a request, and the estimates count only uncached fetches (LOG-DECISION-136).

Every test is offline: a transport behind ``fli_api.detail_results`` records
each fetch that reaches it, and the cache lives in ``tmp_path``.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta

from fake_flights import fake_detail_results
from test_oneway import FRI, Transport, _oneway, _prepare

from flight_search import detail, fli_api, leg_options
from flight_search.cache import Cache
from flight_search.config import SearchSettings
from flight_search.discover import batch_key
from flight_search.fli_api import RequestBudget

HOUR = timedelta(hours=1)
FIFTH, TWELFTH = date(2027, 3, 5), date(2027, 3, 12)


class Recorder:
    """Stands in for ``fli_api.detail_results`` and records every call."""

    def __init__(self, rows=fake_detail_results):
        self.rows = rows
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...], date]] = []

    def __call__(self, origins, destinations, travel_date, *args, **kwargs):
        self.calls.append((tuple(origins), tuple(destinations), travel_date))
        return self.rows(origins, destinations, travel_date, *args, **kwargs)


def recording(monkeypatch, rows=fake_detail_results) -> Recorder:
    recorder = Recorder(rows)
    monkeypatch.setattr(fli_api, "detail_results", recorder)
    return recorder


def confirmed(result) -> set:
    return {(c.city.key, c.pair) for c in result.shortlist}


def expire(directory, where=lambda key: True):
    """Make the cache entries whose key matches older than any TTL used here."""
    aged = 0
    for path in directory.glob("*.json"):
        entry = json.loads(path.read_text(encoding="utf-8"))
        if not where(entry["key"]):
            continue
        created = datetime.fromisoformat(entry["created"]) - timedelta(days=2)
        entry["created"] = created.isoformat()
        path.write_text(json.dumps(entry), encoding="utf-8")
        os.utime(path, (created.timestamp(), created.timestamp()))
        aged += 1
    assert aged, "no cache entry matched"


# --- K1, K2: a pure cache lookup -------------------------------------------


def test_cache_fresh_tells_a_fresh_entry_from_a_missing_or_expired_one(tmp_path):
    cache = Cache(directory=tmp_path, ttl=HOUR)
    key = {"phase": "detail", "city": ["PMI"]}

    assert cache.fresh(key) is False
    cache.put(key, [])
    assert cache.fresh(key) is True
    assert Cache(directory=tmp_path, ttl=HOUR, enabled=False).fresh(key) is False
    assert Cache(directory=tmp_path, ttl=timedelta(0)).fresh(key) is False

    expire(tmp_path)
    assert cache.fresh(key) is False


def test_cached_leg_options_answers_from_the_cache_only(monkeypatch, tmp_path):
    recorder = recording(monkeypatch)
    cache = Cache(directory=tmp_path, ttl=HOUR)
    settings = SearchSettings()
    key = batch_key(("FRA",), ("PMI",), FIFTH, "out", settings, None)

    assert leg_options.cached_leg_options(key, cache) is None
    fetched = leg_options.fetch_leg_options(
        key,
        home=("FRA",),
        codes=("PMI",),
        day=FIFTH,
        direction="out",
        restrictions=None,
        settings=settings,
        cache=cache,
        budget=RequestBudget(1),
    )
    assert leg_options.cached_leg_options(key, cache) == fetched
    assert len(recorder.calls) == 1

    expire(tmp_path)
    assert leg_options.cached_leg_options(key, cache) is None
    assert len(recorder.calls) == 1


def test_cached_options_of_a_city_day_and_direction_send_no_request(
    monkeypatch, tmp_path
):
    recorder = recording(monkeypatch)
    cache = Cache(directory=tmp_path, ttl=HOUR)
    leg = {
        "home": ("FRA", "STR"),
        "city_codes": ("BCN", "GRO", "REU"),
        "day": TWELFTH,
        "direction": "ret",
        "restrictions": None,
        "settings": SearchSettings(),
    }

    assert detail.cached_options(**leg, cache=cache) is None
    fetched = detail.fetch_options(**leg, cache=cache, budget=RequestBudget(1))

    assert detail.cached_options(**leg, cache=cache) == fetched
    assert len(recorder.calls) == 1


def test_cached_oneway_matches_the_fetch_without_a_request(monkeypatch, tmp_path):
    oneway = _oneway()
    plan = _prepare()
    transport = Transport()
    monkeypatch.setattr(fli_api, "detail_results", transport)
    cache = Cache(directory=tmp_path, ttl=HOUR)

    assert oneway.cached_oneway(plan, FRI, ("ATH",), cache) is None
    fetched = oneway.fetch_oneway(
        plan, FRI, ("ATH",), cache=cache, budget=RequestBudget(None)
    )
    cached = oneway.cached_oneway(plan, FRI, ("ATH",), cache)

    assert cached.flights == fetched.flights
    assert cached.failure is None
    assert not cached.requested
    assert len(transport.calls) == 1
