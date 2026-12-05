import json
import logging
from datetime import date, datetime, time, timedelta
from threading import Lock

import pytest
from gated_pool import Gate

from flight_search import discover, fli_api
from flight_search.cache import Cache
from flight_search.combine import options_from_results
from flight_search.config import SearchSettings
from flight_search.discover import batch_codes, batch_key, run_discovery
from flight_search.fli_api import RequestBudget, max_destinations
from flight_search.windows import DepartureWindow, ReturnWindow


class FakeAirport:
    def __init__(self, name):
        self.name = name
        self.value = name


class FakeAirline:
    name = "LH"
    value = "Lufthansa"


class FakeLeg:
    def __init__(self, origin, destination, when):
        self.airline = FakeAirline()
        self.flight_number = "100"
        self.departure_airport = FakeAirport(origin)
        self.arrival_airport = FakeAirport(destination)
        self.departure_datetime = when
        self.arrival_datetime = when + timedelta(hours=2)
        self.duration = 120
        self.aircraft = None


class FakeResult:
    def __init__(self, origin, destination, price, when):
        self.legs = [FakeLeg(origin, destination, when)]
        self.price = price
        self.currency = "EUR"
        self.duration = 120
        self.stops = 0


def test_batch_codes_respects_size():
    assert batch_codes(["A", "B", "C", "D", "E"], 2) == [
        ("A", "B"),
        ("C", "D"),
        ("E",),
    ]


def test_airport_limit_leaves_room_for_home_airports():
    assert max_destinations(1) == 10
    assert max_destinations(4) == 10
    assert max_destinations(6) == 8
    assert max_destinations(20) == 1


def test_discovery_batches_and_records_prices(monkeypatch, tmp_path):
    calls = []

    def fake_detail(
        origins,
        destinations,
        travel_date,
        restrictions,
        settings,
        *,
        return_date=None,
        top_n=1,
    ):
        calls.append((tuple(origins), tuple(destinations), travel_date))
        when = datetime.combine(travel_date, datetime.min.time()).replace(hour=10)
        if origins == ["FRA"]:
            return [FakeResult("FRA", destinations[0], 50.0, when)]
        return [FakeResult(origins[0], "FRA", 60.0, when)]

    monkeypatch.setattr(fli_api, "detail_results", fake_detail)

    cache = Cache(directory=tmp_path, ttl=timedelta(0))
    result = run_discovery(
        destinations=("BCN", "MAD", "GRO"),
        home=("FRA",),
        depart_dates=[date(2026, 11, 13)],
        return_dates=[date(2026, 11, 15)],
        depart_window=DepartureWindow(),
        return_window=ReturnWindow(),
        settings=SearchSettings(),
        cache=cache,
        budget=RequestBudget(100),
        batch_size=2,
        concurrency=1,
    )

    # Two batches (BCN/MAD and GRO) in each direction.
    assert len(calls) == 4
    assert result.requests == 4
    assert result.failures == []
    # Destinations are sorted before batching: (BCN, GRO) and (MAD,).
    # The fake only ever prices the first code of a batch, mirroring the
    # partial coverage of a real page.
    assert result.screens["BCN"].out == {"2026-11-13": 50.0}
    assert result.screens["BCN"].ret == {"2026-11-15": 60.0}
    assert result.screens["MAD"].out == {"2026-11-13": 50.0}
    assert result.screens["GRO"].out == {}


def test_discovery_applies_exact_departure_window(monkeypatch, tmp_path):
    def fake_detail(
        origins,
        destinations,
        travel_date,
        restrictions,
        settings,
        *,
        return_date=None,
        top_n=1,
    ):
        when = datetime.combine(travel_date, datetime.min.time()).replace(hour=7)
        if origins == ["FRA"]:
            return [FakeResult("FRA", destinations[0], 50.0, when)]
        return []

    monkeypatch.setattr(fli_api, "detail_results", fake_detail)

    result = run_discovery(
        destinations=("BCN",),
        home=("FRA",),
        depart_dates=[date(2026, 11, 13)],
        return_dates=[],
        depart_window=DepartureWindow(after=datetime(2026, 1, 1, 18, 0).time()),
        return_window=ReturnWindow(),
        settings=SearchSettings(),
        cache=Cache(directory=tmp_path, ttl=timedelta(0)),
        budget=RequestBudget(10),
        batch_size=10,
        concurrency=1,
    )
    # 07:00 is outside the 18:00+ window even though Google's hour bound is
    # permissive, so nothing must be recorded.
    assert result.screens["BCN"].out == {}


def _two_flight_detail(calls):
    """Fake page: one 17:15 flight for 50 EUR and one 17:45 flight for 80 EUR."""

    def fake_detail(
        origins,
        destinations,
        travel_date,
        restrictions,
        settings,
        *,
        return_date=None,
        top_n=1,
    ):
        calls.append((tuple(origins), tuple(destinations), travel_date))
        base = datetime.combine(travel_date, datetime.min.time())
        early = base.replace(hour=17, minute=15)
        late = base.replace(hour=17, minute=45)
        if origins == ["FRA"]:
            return [
                FakeResult("FRA", "BCN", 50.0, early),
                FakeResult("FRA", "BCN", 80.0, late),
            ]
        return [
            FakeResult("BCN", "FRA", 50.0, early),
            FakeResult("BCN", "FRA", 80.0, late),
        ]

    return fake_detail


def _discover(cache, *, depart_window, return_window, depart=True):
    return run_discovery(
        destinations=("BCN",),
        home=("FRA",),
        depart_dates=[date(2026, 11, 13)] if depart else [],
        return_dates=[] if depart else [date(2026, 11, 15)],
        depart_window=depart_window,
        return_window=return_window,
        settings=SearchSettings(),
        cache=cache,
        budget=RequestBudget(10),
        batch_size=10,
        concurrency=1,
    )


def test_cached_discovery_honours_minute_window_outbound(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(fli_api, "detail_results", _two_flight_detail(calls))
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))

    first = _discover(
        cache,
        depart_window=DepartureWindow(after=time(17, 0)),
        return_window=ReturnWindow(),
    )
    second = _discover(
        cache,
        depart_window=DepartureWindow(after=time(17, 30)),
        return_window=ReturnWindow(),
    )

    assert first.screens["BCN"].out == {"2026-11-13": 50.0}
    assert second.screens["BCN"].out == {"2026-11-13": 80.0}
    assert second.requests == 0
    assert len(calls) == 1


def test_cached_discovery_honours_minute_window_return(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(fli_api, "detail_results", _two_flight_detail(calls))
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))

    first = _discover(
        cache,
        depart_window=DepartureWindow(),
        return_window=ReturnWindow(depart_after=time(17, 0)),
        depart=False,
    )
    second = _discover(
        cache,
        depart_window=DepartureWindow(),
        return_window=ReturnWindow(depart_after=time(17, 30)),
        depart=False,
    )

    assert first.screens["BCN"].ret == {"2026-11-15": 50.0}
    assert second.screens["BCN"].ret == {"2026-11-15": 80.0}
    assert second.requests == 0
    assert len(calls) == 1


def test_discovery_caches_unfiltered_flights_of_batch(monkeypatch, tmp_path):
    calls = []
    fake = _two_flight_detail(calls)
    monkeypatch.setattr(fli_api, "detail_results", fake)
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))

    # 18:00+ admits neither flight, yet both belong in the cached payload.
    _discover(
        cache,
        depart_window=DepartureWindow(after=time(18, 0)),
        return_window=ReturnWindow(),
    )

    expected = [
        option.to_dict()
        for option in options_from_results(
            fake(["FRA"], ["BCN"], date(2026, 11, 13), None, SearchSettings())
        )
    ]
    payloads = [
        json.loads(path.read_text(encoding="utf-8"))["payload"]
        for path in tmp_path.glob("*.json")
    ]
    assert payloads == [expected]
    assert len(expected) == 2


def test_discovery_ignores_old_format_cache_entry(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(fli_api, "detail_results", _two_flight_detail(calls))
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    window = DepartureWindow(after=time(17, 0))
    key = batch_key(
        ("FRA",),
        ("BCN",),
        date(2026, 11, 13),
        "out",
        SearchSettings(),
        window.restrictions(),
    )
    cache.put(key, {"BCN": 999.0})

    result = _discover(cache, depart_window=window, return_window=ReturnWindow())

    assert result.failures == []
    assert result.requests == 1
    assert len(calls) == 1
    assert result.screens["BCN"].out == {"2026-11-13": 50.0}


def _seed_out_key_payload(cache, payload, window):
    key = batch_key(
        ("FRA",),
        ("BCN",),
        date(2026, 11, 13),
        "out",
        SearchSettings(),
        window.restrictions(),
    )
    cache.put(key, payload)
    return key


def test_discovery_treats_undecodable_cached_list_as_miss(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(fli_api, "detail_results", _two_flight_detail(calls))
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    window = DepartureWindow(after=time(17, 0))
    key = _seed_out_key_payload(cache, [{"price": 1}], window)

    result = _discover(cache, depart_window=window, return_window=ReturnWindow())

    assert result.failures == []
    assert result.requests == 1
    assert len(calls) == 1
    assert result.screens["BCN"].out == {"2026-11-13": 50.0}
    stored = cache.get(key)
    assert isinstance(stored, list)
    assert len(stored) == 2
    assert stored != [{"price": 1}]


def test_discovery_counts_old_format_entry_without_version_as_miss(
    monkeypatch, tmp_path
):
    calls = []
    monkeypatch.setattr(fli_api, "detail_results", _two_flight_detail(calls))
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    window = DepartureWindow(after=time(17, 0))
    old_key = {
        "phase": "discover",
        "home": ["FRA"],
        "batch": ["BCN"],
        "date": "2026-11-13",
        "direction": "out",
        "restrictions": {"earliest_departure": 17},
        "settings": {
            "cabin": "ECONOMY",
            "max_stops": "ANY",
            "adults": 1,
            "currency": "EUR",
            "country": "DE",
            "language": "de-DE",
        },
    }
    cache.put(old_key, {"BCN": 999.0})
    cache.stats.hits = 0
    cache.stats.misses = 0

    result = _discover(cache, depart_window=window, return_window=ReturnWindow())

    assert result.failures == []
    assert cache.stats.hits == 0
    assert cache.stats.misses == 1


# Characterization of the cached fetch flow inside the discovery worker (slice K1).


def _failing_transport(monkeypatch, calls, error):
    def fake_fetch_leg(home, codes, day, direction, restrictions, settings):
        calls.append((tuple(home), tuple(codes), day, direction))
        raise error

    monkeypatch.setattr(fli_api, "fetch_leg", fake_fetch_leg)


def _discover_with_budget(cache, budget):
    return run_discovery(
        destinations=("BCN",),
        home=("FRA",),
        depart_dates=[date(2026, 11, 13)],
        return_dates=[],
        depart_window=DepartureWindow(),
        return_window=ReturnWindow(),
        settings=SearchSettings(),
        cache=cache,
        budget=budget,
        batch_size=10,
        concurrency=1,
    )


def test_discovery_warm_cache_charges_no_budget(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(fli_api, "detail_results", _two_flight_detail(calls))
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)

    first = _discover_with_budget(cache, budget)
    second = _discover_with_budget(cache, budget)

    assert len(calls) == 1
    assert budget.used == 1
    assert (first.requests, second.requests) == (1, 0)
    assert second.screens["BCN"].out == first.screens["BCN"].out


def test_discovery_cached_empty_list_is_a_hit(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(fli_api, "detail_results", _two_flight_detail(calls))
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)
    _seed_out_key_payload(cache, [], DepartureWindow())

    result = _discover_with_budget(cache, budget)

    assert calls == []
    assert budget.used == 0
    assert result.requests == 0
    assert result.failures == []
    assert result.screens["BCN"].out == {}


def test_discovery_budget_error_skips_transport(monkeypatch, tmp_path, caplog):
    calls = []
    _failing_transport(monkeypatch, calls, RuntimeError("unreachable"))
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    caplog.set_level(logging.DEBUG, logger="flight_search.discover")

    result = _discover_with_budget(cache, RequestBudget(0))

    assert calls == []
    assert result.requests == 0
    budget_message = (
        "Request budget of 0 exhausted. "
        "Narrow the date range, region or destinations, or raise --max-requests."
    )
    assert result.failures == [f"out 2026-11-13 BCN: {budget_message}"]
    assert result.screens["BCN"].errors == [budget_message]
    assert list(tmp_path.glob("*.json")) == []
    assert any(
        record.getMessage().startswith(
            "Outbound 2026-11-13 · BCN · request budget failed after "
        )
        for record in caplog.records
    )


def test_discovery_transport_error_is_counted_and_reported(
    monkeypatch, tmp_path, caplog
):
    calls = []
    _failing_transport(monkeypatch, calls, RuntimeError("boom"))
    cache = Cache(directory=tmp_path, ttl=timedelta(hours=1))
    budget = RequestBudget(10)
    caplog.set_level(logging.DEBUG, logger="flight_search.discover")

    result = _discover_with_budget(cache, budget)

    assert len(calls) == 1
    assert budget.used == 1
    assert result.requests == 1
    assert result.failures == ["out 2026-11-13 BCN: RuntimeError: boom"]
    assert result.screens["BCN"].errors == ["RuntimeError: boom"]
    assert result.failed == {("BCN", date(2026, 11, 13), "out")}
    assert list(tmp_path.glob("*.json")) == []
    assert any(
        record.getMessage().startswith(
            "Outbound 2026-11-13 · BCN · Google failed after "
        )
        and record.getMessage().endswith(" ms · RuntimeError: boom")
        for record in caplog.records
    )


def _interrupted_discovery(monkeypatch, tmp_path, gate, transport, progress=None):
    monkeypatch.setattr(discover, "ThreadPoolExecutor", gate.pool())
    depart_dates = [date(2026, 11, 2) + timedelta(days=n) for n in range(12)]
    with pytest.raises(KeyboardInterrupt):
        run_discovery(
            destinations=("BCN",),
            home=("FRA",),
            depart_dates=depart_dates,
            return_dates=[],
            depart_window=DepartureWindow(),
            return_window=ReturnWindow(),
            settings=SearchSettings(),
            cache=Cache(directory=tmp_path, ttl=timedelta(0)),
            budget=RequestBudget(None),
            concurrency=2,
            progress=progress,
            transport=transport,
        )


def test_ctrl_c_during_parallel_discovery_cancels_the_queued_requests(
    monkeypatch, tmp_path
):
    """Ctrl-C while two workers price destinations sends no queued request.

    Ctrl-C reaches the main thread while it records the first answer. Every
    later request is held until the pool is shut down, so at most the two
    requests running by then end, while the queued ones are dropped.
    """
    gate = Gate()
    lock = Lock()
    calls = []

    def transport(home, codes, day, direction, restrictions, settings):
        with lock:
            calls.append((direction, day))
            first = len(calls) == 1
        if not first:
            gate.hold()
        return []

    def ctrl_c(done):
        raise KeyboardInterrupt

    _interrupted_discovery(monkeypatch, tmp_path, gate, transport, ctrl_c)

    assert 1 <= len(calls) <= 3


def test_ctrl_c_while_the_discovery_submits_its_jobs_cancels_the_queued_ones(
    monkeypatch, tmp_path
):
    """Ctrl-C before every job is submitted still drops the queued requests.

    Two workers hold the first two requests, the third waits in the queue,
    and Ctrl-C arrives at the fourth submit: only the two running requests run.
    """
    gate = Gate(interrupt_at=4, running=2)
    lock = Lock()
    calls = []

    def transport(home, codes, day, direction, restrictions, settings):
        with lock:
            calls.append((direction, day))
        gate.hold()
        return []

    _interrupted_discovery(monkeypatch, tmp_path, gate, transport)

    assert len(calls) == 2
