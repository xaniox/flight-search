"""A new search loads the pairs and legs whose fetches are all cached, without
a request, and the estimates count only uncached fetches.

Every test is offline: a transport behind ``fake_flights.use_provider`` records
each fetch that reaches it, and the cache lives in ``tmp_path``.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from threading import Event
from typing import Any

import pytest
from airport_factory import airport
from cache_db import age
from fake_flights import fake_detail_results, use_provider
from search_inputs import KARLSRUHE
from test_cli_golden import BASE_ARGS, REGION_ARGS, offline  # noqa: F401
from test_confirm_more import (
    BARCELONA,
    LISBON,
    PALMA,
    SHARED_PAIRS,
    city_pairs,
    deep_search,
)
from test_oneway import FRI, Transport, _city, _greece, _oneway, _prepare, _run
from test_search import _request
from test_web import start_search, wait_for_final_state
from test_web_deep_search import deep_url, launch_all, wait_for_completion

from flight_search import cli, detail, leg_options, roundtrip
from flight_search.airports import build_city_groups
from flight_search.config import BUILT_IN_REGIONS, EUROPE, SearchSettings
from flight_search.deep_search import deep_search_choices, plan_deep_search
from flight_search.destinations import DestinationChoice
from flight_search.discover import run_discovery
from flight_search.fli_api import RequestBudget
from flight_search.roundtrip import RoundtripQuery, prepare_roundtrip
from flight_search.search import load_known, run_search
from flight_search.store import LegQuery, open_store
from flight_search.web import create_app

HOUR = timedelta(hours=1)
FIFTH, SEVENTH, TWELFTH, FOURTEENTH = (date(2027, 3, day) for day in (5, 7, 12, 14))


class Recorder:
    """Stands in for the provider (``fake_flights.use_provider``) and records every call."""

    def __init__(self, rows=fake_detail_results):
        self.rows = rows
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...], date]] = []

    def __call__(self, origins, destinations, travel_date, *args, **kwargs):
        self.calls.append((tuple(origins), tuple(destinations), travel_date))
        return self.rows(origins, destinations, travel_date, *args, **kwargs)


def recording(monkeypatch, rows=fake_detail_results) -> Recorder:
    recorder = Recorder(rows)
    use_provider(monkeypatch, recorder)
    return recorder


def confirmed(result) -> set:
    return {(c.city.key, c.pair) for c in result.shortlist}


def expire(directory, where="1", params=()):
    """Make the cache fetches whose query matches older than any TTL used here.

    ``where`` is a condition on the columns of ``leg_query``.
    """
    age(directory, where, params)


def leg_entry(codes, day, direction):
    """The condition for the fetches of ``codes`` alone on ``day``, as a trip leg."""
    side = "destinations" if direction == "out" else "origins"
    return (
        f"{side} = ? AND day = ? AND direction = ?",
        (",".join(sorted(codes)), day.isoformat(), direction),
    )


# --- A pure cache lookup ---------------------------------------------------


def test_cached_leg_options_answers_from_the_cache_only(monkeypatch, tmp_path):
    recorder = recording(monkeypatch)
    cache = open_store(tmp_path, ttl=HOUR)
    query = LegQuery(
        trip_origins=("FRA",),
        trip_destinations=("PMI",),
        day=FIFTH,
        direction="out",
        restrictions=None,
        settings=SearchSettings(),
    )

    assert leg_options.cached_leg_options(query, cache) is None
    fetched = leg_options.fetch_leg_options(query, store=cache, budget=RequestBudget(1))
    assert leg_options.cached_leg_options(query, cache) == list(fetched.options)
    assert len(recorder.calls) == 1

    expire(tmp_path)
    assert leg_options.cached_leg_options(query, cache) is None
    assert len(recorder.calls) == 1


def test_cached_options_of_a_city_day_and_direction_send_no_request(
    monkeypatch, tmp_path
):
    recorder = recording(monkeypatch)
    cache = open_store(tmp_path, ttl=HOUR)
    leg: dict[str, Any] = {
        "origins": ("FRA", "STR"),
        "airports": ("BCN", "GRO", "REU"),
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
    use_provider(monkeypatch, transport)
    cache = open_store(tmp_path, ttl=HOUR)

    assert oneway.cached_oneway(plan, FRI, ("ATH",), cache) is None
    fetched = oneway.fetch_oneway(
        plan, FRI, ("ATH",), cache=cache, budget=RequestBudget(None)
    )
    cached = oneway.cached_oneway(plan, FRI, ("ATH",), cache)

    assert cached.flights == fetched.flights
    assert cached.failure is None
    assert not cached.requested
    assert len(transport.calls) == 1


# --- The round trip --------------------------------------------------------


def searched(monkeypatch, tmp_path, **changes):
    """A per_city=1 search with an active cache in ``tmp_path``."""
    recording(monkeypatch)
    cache = open_store(tmp_path, ttl=HOUR)
    request = _request(**{"per_city": 1, "pairs": SHARED_PAIRS, **changes})
    return run_search(request, cache=cache, budget=RequestBudget(1000)), cache


def test_a_new_search_loads_what_a_deep_search_of_a_city_cached(monkeypatch, tmp_path):
    first, cache = searched(monkeypatch, tmp_path)
    _, deep = deep_search(first, PALMA, "all", cache=cache, budget=RequestBudget(1000))
    recorder = recording(monkeypatch)
    budget = RequestBudget(1000)

    again = run_search(
        _request(per_city=1, pairs=SHARED_PAIRS),
        cache=open_store(tmp_path, ttl=HOUR),
        budget=budget,
    )

    assert recorder.calls == []
    assert budget.used == 0
    assert set(city_pairs(again, PALMA)) == set(SHARED_PAIRS)
    assert confirmed(again) == confirmed(deep)
    assert deep_search_choices(again, None, PALMA) == [
        {"kind": "all", "requests": 0, "pairs": 0}
    ]


def test_a_cached_leg_of_a_half_cached_pair_costs_no_request(monkeypatch, tmp_path):
    # Palma 5->7 alone caches the Palma outbound of 5 March and return of 7 March.
    first, cache = searched(
        monkeypatch, tmp_path, pairs=(SHARED_PAIRS[0],), max_candidates=1
    )
    assert confirmed(first) == {(PALMA, SHARED_PAIRS[0])}
    later = _request(per_city=1, pairs=SHARED_PAIRS[1:], max_candidates=1)

    again = run_search(later, cache=cache, budget=RequestBudget(1000))

    assert confirmed(again) == {(BARCELONA, SHARED_PAIRS[1])}
    assert (PALMA, FIFTH, "out") in again.options
    # Left: the return of 14 March for 5->14, plus the outbound of 12 March.
    assert deep_search_choices(again, None, PALMA) == [
        {"kind": "next", "requests": 1, "pairs": 1},
        {"kind": "all", "requests": 2, "pairs": 2},
    ]
    budget = RequestBudget(1000)
    job, done = deep_search(again, PALMA, "all", cache=cache, budget=budget)
    assert budget.used == job.requests == 2
    assert set(city_pairs(done, PALMA)) == set(SHARED_PAIRS[1:])


def test_an_expired_leg_counts_as_uncached(monkeypatch, tmp_path):
    first, cache = searched(monkeypatch, tmp_path)
    deep_search(first, PALMA, "all", cache=cache, budget=RequestBudget(1000))
    expire(tmp_path, *leg_entry(("PMI",), FOURTEENTH, "ret"))

    again = run_search(
        _request(per_city=1, pairs=SHARED_PAIRS),
        cache=cache,
        budget=RequestBudget(1000),
    )

    assert city_pairs(again, PALMA) == [SHARED_PAIRS[0]]
    assert (PALMA, TWELFTH, "out") in again.options
    assert (PALMA, FOURTEENTH, "ret") not in again.options
    assert deep_search_choices(again, None, PALMA) == [
        {"kind": "next", "requests": 1, "pairs": 1},
        {"kind": "all", "requests": 1, "pairs": 2},
    ]
    budget = RequestBudget(1000)
    job, _ = deep_search(again, PALMA, "all", cache=cache, budget=budget)
    assert budget.used == job.requests == 1


def without_lisbon(origins, destinations, travel_date, *args, **kwargs):
    """Discovery rows for every destination but Lisbon."""
    origins = [code for code in origins if code != "LIS"]
    destinations = [code for code in destinations if code != "LIS"]
    return fake_detail_results(origins, destinations, travel_date, *args, **kwargs)


def test_a_city_without_a_phase_one_candidate_gets_nothing_from_the_cache(
    monkeypatch, tmp_path
):
    first, cache = searched(monkeypatch, tmp_path)
    deep_search(first, LISBON, "all", cache=cache, budget=RequestBudget(1000))
    # A search on a cache of its own, so discovery cannot read the single
    # Lisbon fetches of the deep search: Lisbon has no price there.
    recording(monkeypatch, without_lisbon)
    again = run_search(
        _request(per_city=1, pairs=SHARED_PAIRS, batch_size=2),
        cache=open_store(tmp_path / "other", ttl=HOUR),
        budget=RequestBudget(1000),
    )
    assert not any(c.city.key == LISBON for c in again.candidates)

    loaded = load_known(again, cache)

    assert city_pairs(loaded, LISBON) == []
    assert [key for key in loaded.options if key[0] == LISBON] == []


def test_a_city_of_explicit_airports_only_confirms_every_pair_without_a_fetch(
    monkeypatch, tmp_path
):
    result, _ = searched(monkeypatch, tmp_path, explicit=frozenset({"PMI"}))

    assert set(city_pairs(result, PALMA)) == set(SHARED_PAIRS)
    assert deep_search_choices(result, None, PALMA) == [
        {"kind": "all", "requests": 0, "pairs": 0}
    ]


# --- One-way ---------------------------------------------------------------


def deep_oneway(result, plan, city_key, cache):
    job = plan_deep_search(result, plan, city_key, "all")
    fetched = job.run(
        result,
        cache=cache,
        budget=RequestBudget(None),
        cancel=Event(),
        progress=lambda done: None,
    )
    return job.merge(result, fetched)


def city_key(plan, name):
    return {c.display: c.key for c in build_city_groups(plan.destinations)}[name]


def test_a_new_oneway_search_loads_the_single_fetches_a_deep_search_cached(
    monkeypatch, tmp_path
):
    plan = _prepare(concurrency=1)
    cache = open_store(tmp_path / "cache", ttl=HOUR)
    first = _run(monkeypatch, tmp_path, plan, Transport(), cache=cache)
    athens = city_key(plan, "Athens")
    deep = deep_oneway(first, plan, athens, cache)
    transport = Transport()

    again = _run(monkeypatch, tmp_path, plan, transport, cache=cache)

    assert transport.calls == []
    assert again.requests == 0
    assert {(day, "ATH") for day in plan.days} <= again.alone
    assert set(_city(again, "Athens").flights) == set(_city(deep, "Athens").flights)
    assert plan_deep_search(again, plan, athens, "all").requests == 0


def test_a_oneway_city_missing_from_the_result_is_not_loaded(monkeypatch, tmp_path):
    plan = _prepare(concurrency=1)
    cache = open_store(tmp_path / "cache", ttl=HOUR)
    first = _run(monkeypatch, tmp_path, plan, Transport(), cache=cache)
    deep_oneway(first, plan, city_key(plan, "Rhodes"), cache)
    # A search on a cache of its own, so discovery cannot read the single
    # Rhodes fetches of the deep search: Rhodes has no rows there.
    smaller = _prepare(concurrency=1, batch_size=2)
    no_rhodes = Transport(rows={("RHO", day): () for day in plan.days})
    other = open_store(tmp_path / "other", ttl=HOUR)
    again = _run(monkeypatch, tmp_path, smaller, no_rhodes, cache=other)
    assert "Rhodes" not in [entry.city.display for entry in again.cities]

    loaded = _oneway().load_cached(smaller, again, cache)

    assert "Rhodes" not in [entry.city.display for entry in loaded.cities]
    assert not any(code == "RHO" for _, code in loaded.alone)


def test_oneway_estimate_counts_only_uncached_fetches(monkeypatch, tmp_path):
    oneway = _oneway()
    plan = _prepare(destination=_greece(codes=("SKG",)), concurrency=1)
    directory = tmp_path / "cache"
    cache = open_store(directory, ttl=HOUR)

    assert oneway.uncached_requests(plan, cache) == plan.estimated_requests
    _run(monkeypatch, tmp_path, plan, Transport(), cache=cache)

    assert oneway.uncached_requests(plan, cache) == 0
    reordered = _prepare(destination=_greece(codes=("SKG",)), origins=("PFO", "LCA"))
    assert oneway.uncached_requests(reordered, cache) == 0
    off = open_store(directory, ttl=HOUR, enabled=False)
    assert oneway.uncached_requests(plan, off) == plan.estimated_requests

    expire(directory, "day = ?", (FRI.isoformat(),))
    # Friday's batch and Friday's single fetch of SKG.
    assert oneway.uncached_requests(plan, cache) == 2


def test_oneway_estimate_equals_the_requests_of_the_run(monkeypatch, tmp_path):
    oneway = _oneway()
    plan = _prepare(destination=_greece(codes=("SKG",)), concurrency=1)
    assert plan.batches == (("ATH", "HER", "RHO"),)
    sat, sun = plan.days[1], plan.days[2]
    cache = open_store(tmp_path / "cache", ttl=HOUR)
    window = plan.window.restrictions()

    def own(code, day, options=()):
        query = LegQuery(plan.origins, (code,), day, "out", window, plan.settings)
        cache.put_leg(query, list(options))

    # Friday's batch has an own entry for each destination, one of them empty;
    # Saturday's batch keeps a rest of two; Sunday's single SKG is cached.
    flight = fake_detail_results(["LCA"], ["ATH"], FRI, None, plan.settings)
    own("ATH", FRI, flight)
    own("HER", FRI, flight)
    own("RHO", FRI)
    own("ATH", sat, flight)
    own("SKG", sun)
    transport = Transport()

    estimated = oneway.uncached_requests(plan, cache)
    result = _run(monkeypatch, tmp_path, plan, transport, cache=cache)

    assert estimated == len(transport.calls) == result.requests
    assert estimated == plan.estimated_requests - 2


# --- K10: the round-trip estimate ------------------------------------------

AIRPORTS = (
    airport("FRA", municipality="Frankfurt"),
    airport("BCN", "ES", municipality="Barcelona"),
    airport("LIS", "PT", municipality="Lisbon"),
    airport("PMI", "ES", municipality="Palma"),
)


def roundtrip_query(start: date, **changes) -> RoundtripQuery:
    values: dict[str, Any] = {
        "start": start.isoformat(),
        "end": (start + timedelta(days=16)).isoformat(),
        "depart_days": ("fri",),
        "return_days": ("sun",),
        "min_nights": 2,
        "max_nights": 2,
        "origins": ("FRA",),
        "destination": DestinationChoice(regions={"europe": EUROPE}),
        "center": KARLSRUHE,
        "settings": SearchSettings(currency="EUR"),
        "max_requests": 1,
        "per_city": 1,
        "concurrency": 1,
    }
    values.update(changes)
    return RoundtripQuery(**values)


def test_roundtrip_estimate_counts_only_uncached_discovery_fetches(
    monkeypatch, tmp_path
):
    recording(monkeypatch)
    plan = prepare_roundtrip(
        roundtrip_query(date(2027, 3, 5)),
        today=date(2027, 1, 15),
        airport_loader=lambda *, include_small: AIRPORTS,
    )
    cache = open_store(tmp_path, ttl=HOUR)
    confirmations = plan.request.max_candidates * 2
    days = len(plan.depart_dates) + len(plan.return_dates)
    per_day = (plan.estimated_requests - confirmations) // days
    assert per_day > 0

    assert roundtrip.uncached_requests(plan, cache) == plan.estimated_requests
    run_search(plan.request, cache=cache, budget=RequestBudget(1000))

    assert roundtrip.uncached_requests(plan, cache) == confirmations
    first_day = plan.depart_dates[0].isoformat()
    # The discovery batch of that day, not the confirmations.
    expire(tmp_path, "day = ? AND direction = 'out' AND single = 0", (first_day,))
    assert roundtrip.uncached_requests(plan, cache) == confirmations + per_day


def test_roundtrip_estimate_equals_the_discovery_requests_of_the_run(
    monkeypatch, tmp_path
):
    plan = prepare_roundtrip(
        roundtrip_query(date(2027, 3, 5)),
        today=date(2027, 1, 15),
        airport_loader=lambda *, include_small: AIRPORTS,
    )
    request = plan.request
    cache = open_store(tmp_path, ttl=HOUR)
    first_out, first_ret = plan.depart_dates[0], plan.return_dates[0]

    def own(code, day, direction, window):
        query = LegQuery(
            request.origins,
            (code,),
            day,
            direction,
            window.restrictions(),
            request.settings,
        )
        origins, destinations = query.origins, query.destinations
        cache.put_leg(
            query, fake_detail_results(origins, destinations, day, None, None)
        )

    # The first outbound batch has an own entry for each destination; the
    # first return batch keeps a rest of two.
    for code in ("BCN", "LIS", "PMI"):
        own(code, first_out, "out", request.depart_window)
    own("BCN", first_ret, "ret", request.return_window)
    confirmations = request.max_candidates * 2
    days = len(plan.depart_dates) + len(plan.return_dates)
    assert plan.estimated_requests == confirmations + days
    recorder = recording(monkeypatch)

    estimated = roundtrip.uncached_requests(plan, cache)
    discovery = run_discovery(
        destinations=tuple(a.iata for a in request.destinations),
        origins=request.origins,
        depart_dates=list(plan.depart_dates),
        return_dates=list(plan.return_dates),
        depart_window=request.depart_window,
        return_window=request.return_window,
        settings=request.settings,
        cache=cache,
        budget=RequestBudget(1000),
        batch_size=request.batch_size,
        concurrency=1,
        explicit=request.explicit,
    )

    assert estimated - confirmations == len(recorder.calls) == discovery.requests
    assert len(recorder.calls) == days - 1


def single_legs(kind):
    """A plan whose only fetches are single, with the own query of each."""
    if kind == "oneway":
        plan = _prepare(
            destination=DestinationChoice(codes=("SKG",)),
            start="2027-04-16",
            end="2027-04-16",
        )
        window = plan.window.restrictions()
        legs = [
            LegQuery(plan.origins, codes, day, "out", window, plan.settings)
            for day, codes in plan.fetches
        ]
        return plan, _oneway().uncached_requests, legs
    plan = prepare_roundtrip(
        roundtrip_query(
            date(2027, 3, 5), destination=DestinationChoice(codes=("LIS",))
        ),
        today=date(2027, 1, 15),
        airport_loader=lambda *, include_small: AIRPORTS,
    )
    request = plan.request
    sides = (
        ("out", plan.depart_dates, request.depart_window),
        ("ret", plan.return_dates, request.return_window),
    )
    legs = [
        LegQuery(
            request.origins,
            ("LIS",),
            day,
            direction,
            window.restrictions(),
            request.settings,
        )
        for direction, days, window in sides
        for day in days
    ]
    return plan, roundtrip.uncached_requests, legs


@pytest.mark.parametrize("kind", ["oneway", "roundtrip"])
@pytest.mark.parametrize(
    "provider, flights, needs_google",
    [
        ("serpapi", True, False),
        ("fli", False, False),
        ("serpapi", False, True),
    ],
    ids=["serpapi-flights", "fli-empty", "serpapi-empty"],
)
def test_the_estimate_counts_no_request_for_a_stored_answer_without_fallbacks(
    tmp_path, kind, provider, flights, needs_google
):
    plan, uncached, legs = single_legs(kind)
    cache = open_store(tmp_path, ttl=HOUR)
    for query in legs:
        options = (
            fake_detail_results(
                query.origins, query.destinations, query.day, None, None
            )
            if flights
            else []
        )
        own = query if provider == "fli" else query.for_fallback(provider)
        cache.put_leg(own, options)

    # The estimate takes no fallbacks: a stored paid answer counts whichever
    # provider is active now (ADR 0018).
    expected = plan.estimated_requests if needs_google else 0
    assert uncached(plan, cache) == expected


# --- K11: the browser server ------------------------------------------------


def cached_client(tmp_path):
    start = date.today() + timedelta(days=14)
    start += timedelta(days=(4 - start.weekday()) % 7)
    app = create_app(
        roundtrip_query(start),
        known_regions=BUILT_IN_REGIONS,
        airport_loader=lambda *, include_small: AIRPORTS,
        cache_dir=tmp_path,
        cache_enabled=True,
    )
    return app.test_client(), start


def test_web_search_after_a_deep_search_shows_its_pairs_without_a_request(
    monkeypatch, tmp_path
):
    recorder = recording(monkeypatch)
    client, _ = cached_client(tmp_path)
    path = start_search(client, mode="roundtrip")
    assert wait_for_final_state(client, path)["status"] == "done"
    launch_all(client, path, LISBON)
    deep = wait_for_completion(client, path, LISBON, "done")
    lisbon = sorted(p["id"] for p in deep["pairs"] if p["city_key"] == LISBON)
    fetched = len(recorder.calls)

    again = start_search(client, mode="roundtrip")
    state = wait_for_final_state(client, again)

    assert state["status"] == "done", state
    assert len(recorder.calls) == fetched
    pairs = state["result"]["pairs"]
    assert sorted(p["id"] for p in pairs if p["city_key"] == LISBON) == lisbon
    choices = client.get(deep_url(again, LISBON))
    assert choices.status_code == 200, choices.get_json()
    assert choices.get_json()["choices"] == [{"kind": "all", "requests": 0, "pairs": 0}]


def test_web_estimate_drops_the_fetches_a_search_cached(monkeypatch, tmp_path):
    recording(monkeypatch)
    client, start = cached_client(tmp_path)
    oneway = {"mode": "oneway", "end": (start + timedelta(days=3)).isoformat()}
    before = client.post("/api/estimate", json=oneway).get_json()
    assert before["requests"] > 0

    path = start_search(client, **oneway)
    assert wait_for_final_state(client, path)["status"] == "done"

    assert client.post("/api/estimate", json=oneway).get_json()["requests"] == 0

    path = start_search(client, mode="roundtrip")
    assert wait_for_final_state(client, path)["status"] == "done"
    after = client.post("/api/estimate", json={"mode": "roundtrip"}).get_json()
    assert after["requests"] == roundtrip_query(start).max_candidates * 2


# --- K12: the command line --------------------------------------------------


def cli_results(capsys, *args):
    code = cli.main(
        [*BASE_ARGS, *REGION_ARGS, "--format", "json", "--top", "100", *args]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    return json.loads(captured.out)


def test_cli_search_loads_the_pairs_an_earlier_search_cached(offline, capsys):  # noqa: F811
    cache = ("--cache-dir", str(offline))
    everything = cli_results(
        capsys, *cache, "--per-city", "10", "--max-candidates", "100"
    )
    assert everything["stats"]["requests"] > 0

    again = cli_results(capsys, *cache, "--per-city", "1", "--max-candidates", "1")

    assert again["stats"]["requests"] == 0
    shown = {json.dumps(item, sort_keys=True) for item in again["results"]}
    earlier = {json.dumps(item, sort_keys=True) for item in everything["results"]}
    assert earlier <= shown
