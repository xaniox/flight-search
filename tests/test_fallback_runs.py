"""Which fetch of a run path may buy from a paid provider (ADR 0018).

A fetch for one airport may buy: an explicit destination in discovery, an
explicit one-way airport, the confirmation of a city with one airport and
each airport of a deep search of either mode. A batch never buys, also not a
one-way batch with one destination, and neither does a fetch of a city with
several airports in a round trip. An airport whose fallback stayed open is
not fetched alone in one-way and not confirmed in a round trip, so the deep
search of either mode offers it again.

Every test goes through the public ``prepare_*``, ``run_*`` and deep-search
functions. It is offline: Google is a recording fake behind
``fake_flights.use_provider``, each provider a ``fake_paid.Paid``.
"""

from __future__ import annotations

import threading
from datetime import date, timedelta

import pytest
from airport_factory import airport
from fake_flights import empty_detail_results, fake_detail_results, use_provider
from fake_paid import Paid, chain
from search_inputs import TODAY, roundtrip_query

from flight_search import search
from flight_search.airports import build_city_groups
from flight_search.config import Region
from flight_search.deep_search import plan_deep_search
from flight_search.destinations import DestinationChoice
from flight_search.fli_api import RequestBudget
from flight_search.oneway import OnewayQuery, prepare_oneway, run_oneway
from flight_search.roundtrip import prepare_roundtrip
from flight_search.search import run_search
from flight_search.store import open_store

FRI = date(2027, 4, 16)
CATALOGUE = (
    airport("LCA", "CY", "AS", municipality="Larnaca"),
    airport("PFO", "CY", "AS", municipality="Paphos"),
    airport("BEY", "LB", "AS", municipality="Beirut"),
    airport("RHO", "GR", "AS", municipality="Rhodes"),
    airport("SKG", "GR", "EU", municipality="Thessaloniki"),
    airport("BCN", "ES", municipality="Barcelona"),
    airport("GRO", "ES", municipality="Girona"),
    airport("PMI", "ES", municipality="Palma"),
    airport("FCO", "IT", municipality="Rome"),
    airport("CIA", "IT", municipality="Rome"),
)


class Google:
    """Records each fetch; answers empty where ``empty`` says so."""

    def __init__(self, empty=lambda origins, destinations: True):
        self.empty = empty
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
        self._lock = threading.Lock()

    def __call__(self, origins, destinations, day, restrictions, settings, **kw):
        with self._lock:
            self.calls.append((tuple(origins), tuple(destinations)))
        if kw.get("return_date") is None and self.empty(origins, destinations):
            return []
        return fake_detail_results(
            origins, destinations, day, restrictions, settings, **kw
        )


def _alone_empty(origins, destinations) -> bool:
    """Google answers a batch, but nothing when asked for one airport alone."""
    return len(destinations) == 1 or len(origins) == 1


def _loader(*, include_small: bool):
    return CATALOGUE


def _store(tmp_path):
    return open_store(tmp_path / "cache", ttl=timedelta(days=1))


def _city_key(destinations, name: str) -> str:
    return {c.display: c.key for c in build_city_groups(destinations)}[name]


def _deep_search(result, plan, destinations, name, store, fallbacks):
    job = plan_deep_search(result, plan, _city_key(destinations, name), "all")
    fetched = job.run(
        result,
        cache=store,
        budget=RequestBudget(None),
        fallbacks=fallbacks,
        cancel=threading.Event(),
        progress=lambda _done: None,
    )
    return job.merge(result, fetched)


# --- Round trip ---------------------------------------------------------------


def _roundtrip(destination: DestinationChoice, **changes):
    query = roundtrip_query(
        origins=("FRA", "STR"),
        destination=destination,
        max_candidates=60,
        **changes,
    )
    return prepare_roundtrip(query, today=TODAY, airport_loader=_loader)


@pytest.mark.parametrize(
    "destination, bought",
    [
        # An explicit airport, named directly or through an own region.
        (DestinationChoice(codes=("BCN",)), {"BCN"}),
        (DestinationChoice(regions={"mine": Region(airports=("BCN",))}), {"BCN"}),
        # Barcelona, Girona and Palma have one airport each: a confirmation
        # asks one airport alone (some of them, by the shortlist).
        (DestinationChoice(countries=frozenset({"ES"})), {"BCN", "GRO", "PMI"}),
        # Rome has two airports: its confirmation asks both and never buys.
        (DestinationChoice(countries=frozenset({"IT"})), set()),
    ],
    ids=["dest", "own-region-airports", "confirm-one-airport-city", "two-airport-city"],
)
def test_a_roundtrip_run_buys_only_for_single_airport_fetches(
    monkeypatch, tmp_path, destination, bought
):
    use_provider(monkeypatch, Google(_alone_empty))
    serpapi = Paid("serpapi")
    plan = _roundtrip(destination)

    run_search(
        plan.request,
        cache=_store(tmp_path),
        budget=RequestBudget(None),
        fallbacks=chain(serpapi, max_requests=100),
    )

    # Every airport bought for is allowed, and a run that may buy does.
    assert set(serpapi.airports) <= bought
    assert bool(serpapi.calls) == bool(bought)
    if len(bought) == 1:
        assert set(serpapi.airports) == bought


@pytest.mark.parametrize(
    "city, buys", [("Palma", True), ("Rome", False)], ids=["one", "two"]
)
def test_a_roundtrip_deep_search_may_buy_only_for_a_city_with_one_airport(
    monkeypatch, tmp_path, city, buys
):
    use_provider(monkeypatch, Google(_alone_empty))
    plan = _roundtrip(DestinationChoice(countries=frozenset({"ES", "IT"})), per_city=1)
    store = _store(tmp_path)
    result = run_search(plan.request, cache=store, budget=RequestBudget(None))
    # A city's fetch may lose some airports to the cache; what is left of a
    # city with several airports must not buy, even for one airport alone.
    asked: list[bool] = []

    def recording_fetch(**kwargs):
        asked.append(kwargs["fallbacks"].may_buy)
        return []

    monkeypatch.setattr(search, "fetch_options", recording_fetch)

    _deep_search(
        result, plan, plan.request.destinations, city, store, chain(Paid("serpapi"))
    )

    assert asked
    assert set(asked) == {buys}


@pytest.mark.parametrize(
    "destination, empty",
    [
        (DestinationChoice(codes=("PMI",)), lambda origins, destinations: True),
        (DestinationChoice(countries=frozenset({"ES"})), _alone_empty),
    ],
    ids=["dest", "confirm-one-airport-city"],
)
def test_a_roundtrip_airport_skipped_at_the_limit_stays_open_for_the_deep_search(
    monkeypatch, tmp_path, destination, empty
):
    google = Google(empty)
    use_provider(monkeypatch, google)
    serpapi = Paid("serpapi")
    plan = _roundtrip(destination)
    store = _store(tmp_path)

    result = run_search(
        plan.request,
        cache=store,
        budget=RequestBudget(None),
        fallbacks=chain(serpapi, max_requests=0),
    )

    assert serpapi.calls == []
    key = _city_key(plan.request.destinations, "Palma")
    assert [c for c in result.shortlist if c.city.key == key] == []
    # Two Fridays out, two Sundays back: each day and direction is open.
    assert plan_deep_search(result, plan, key, "all").requests == 4

    # A deep search with free requests buys them, without asking Google again.
    asked_google = len(google.calls)
    bought = _deep_search(
        result, plan, plan.request.destinations, "Palma", store, chain(serpapi)
    )
    assert serpapi.airports == ["PMI"] * 4
    assert len(google.calls) == asked_google
    assert len([c for c in bought.shortlist if c.city.key == key]) == 2


# --- One-way ------------------------------------------------------------------


def _oneway(destination: DestinationChoice):
    query = OnewayQuery(
        origins=("LCA", "PFO"),
        start=FRI.isoformat(),
        end=FRI.isoformat(),
        destination=destination,
    )
    return prepare_oneway(query, today=date(2027, 4, 1), airport_loader=_loader)


def _run_oneway(monkeypatch, tmp_path, plan, fallbacks, google=None):
    use_provider(monkeypatch, google or empty_detail_results)
    store = _store(tmp_path)
    result = run_oneway(
        plan, cache=store, budget=RequestBudget(None), fallbacks=fallbacks
    )
    return result, store


def test_oneway_buys_for_an_explicit_airport_but_not_for_a_batch_of_one(
    monkeypatch, tmp_path
):
    # Lebanon has one airport, so its batch holds one destination.
    plan = _oneway(DestinationChoice(countries=frozenset({"LB"}), codes=("RHO",)))
    assert plan.batches == (("BEY",),)
    serpapi = Paid("serpapi")

    _run_oneway(monkeypatch, tmp_path, plan, chain(serpapi))

    assert serpapi.airports == ["RHO"]


def test_the_oneway_deep_search_buys_for_each_airport_of_a_city_with_several(
    monkeypatch, tmp_path
):
    # Rome has two airports; the batch of the run never buys.
    plan = _oneway(DestinationChoice(countries=frozenset({"IT"})))
    serpapi = Paid("serpapi")
    result, store = _run_oneway(monkeypatch, tmp_path, plan, chain(serpapi))
    assert serpapi.calls == []

    merged = _deep_search(
        result, plan, plan.destinations, "Rome", store, chain(serpapi)
    )

    assert serpapi.airports == ["CIA", "FCO"]
    assert {(FRI, "CIA"), (FRI, "FCO")} <= merged.alone


def test_an_airport_skipped_at_the_limit_stays_open_for_the_deep_search(
    monkeypatch, tmp_path
):
    plan = _oneway(DestinationChoice(codes=("SKG",)))
    serpapi = Paid("serpapi")
    google = Google()

    result, store = _run_oneway(
        monkeypatch, tmp_path, plan, chain(serpapi, max_requests=0), google
    )

    assert serpapi.calls == []
    assert (FRI, "SKG") not in result.alone
    key = _city_key(plan.destinations, "Thessaloniki")
    assert plan_deep_search(result, plan, key, "all").fetches == ((FRI, "SKG"),)

    # A deep search at the limit again keeps it open ...
    still = _deep_search(
        result,
        plan,
        plan.destinations,
        "Thessaloniki",
        store,
        chain(serpapi, max_requests=0),
    )
    assert (FRI, "SKG") not in still.alone
    # ... and one with a free request buys it, without asking Google again.
    asked_google = len(google.calls)
    bought = _deep_search(
        still, plan, plan.destinations, "Thessaloniki", store, chain(serpapi)
    )
    assert serpapi.airports == ["SKG"]
    assert len(google.calls) == asked_google
    assert (FRI, "SKG") in bought.alone
    assert [c.city.display for c in bought.cities] == ["Thessaloniki"]
