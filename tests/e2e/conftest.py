"""Browser tests of the local searches against simulated flights.

How to install the browsers and run these tests is in docs/development.md; a
few tests also run in WebKit. The default ``uv run pytest`` deselects them,
and without Playwright they are skipped.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from threading import Thread
from typing import Any

import pytest

pytest.importorskip("playwright")
sys.path.insert(0, str(Path(__file__).parents[1]))

from airport_factory import airport
from fake_flights import fake_detail_results, use_provider
from local_test_server import FlightGates, local_server
from search_inputs import KARLSRUHE

from flight_search import web
from flight_search.config import Region, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.roundtrip import RoundtripQuery
from flight_search.web import create_app

AIRPORTS = (
    airport("BCN", "ES", "EU", municipality="Barcelona", lat=41.30, lon=2.08),
    airport("CIA", "IT", "EU", municipality="Rome", lat=41.80, lon=12.59),
    airport("FCO", "IT", "EU", municipality="Rome", lat=41.80, lon=12.25),
    airport("FRA", "DE", "EU", municipality="Frankfurt", lat=50.03, lon=8.56),
    airport("LIS", "PT", "EU", municipality="Lisbon", lat=38.77, lon=-9.13),
    airport("PMI", "ES", "EU", municipality="Palma", lat=39.55, lon=2.73),
)
# The region europe of these few airports: their continent. The built-in one
# would warn about each of its countries this snapshot lacks (ADR 0016).
REGIONS = {"europe": Region(continents=frozenset({"EU"}))}


def pytest_collection_modifyitems(items):
    for item in items:
        if Path(item.fspath).is_relative_to(Path(__file__).parent):
            item.add_marker(pytest.mark.e2e)


def _defaults(**changes) -> RoundtripQuery:
    start = date.today() + timedelta(days=14)
    start += timedelta(days=(4 - start.weekday()) % 7)
    query = RoundtripQuery(
        start=start.isoformat(),
        end=(start + timedelta(days=16)).isoformat(),
        depart_days=("fri",),
        return_days=("sun",),
        min_nights=2,
        max_nights=2,
        origins=("FRA",),
        destination=DestinationChoice(regions=REGIONS),
        center=KARLSRUHE,
        settings=SearchSettings(currency="EUR"),
        max_requests=200,
    )
    return replace(query, **changes)


@pytest.fixture(autouse=True)
def start_server_before_browser(request):
    """Close pages and their pending routes before draining the test server."""
    for name in ("app_url", "restartable_server"):
        if name in request.fixturenames:
            request.getfixturevalue(name)


@pytest.fixture
def flight_gates() -> FlightGates:
    return FlightGates()


@pytest.fixture
def app_options() -> dict[str, Any]:
    """Further ``create_app`` arguments of ``app_url``; a test module overrides
    this fixture, e.g. to turn the cache on in a directory of its own."""
    return {}


@pytest.fixture
def app_url(monkeypatch, request, flight_gates, app_options):
    """A local server whose searches run the real core against fake flights.

    Parametrise it indirectly with a dict to change RoundtripQuery defaults, e.g.
    ``@pytest.mark.parametrize("app_url", [{"per_city": 1}], indirect=True)``.
    Without ``app_options`` the cache is off.
    """
    workers: list[Thread] = []

    def tracked_thread(*args, **kwargs):
        worker = Thread(*args, **kwargs)
        workers.append(worker)
        return worker

    def gated_detail_results(origins, destinations, *args, **kwargs):
        if kwargs.get("return_date") is None:
            flight_gates.wait_for_fetch(destinations)
        return fake_detail_results(origins, destinations, *args, **kwargs)

    monkeypatch.setattr(web, "Thread", tracked_thread)
    use_provider(monkeypatch, gated_detail_results)
    options: dict[str, Any] = {"cache_enabled": False, **app_options}
    app = create_app(
        _defaults(**getattr(request, "param", {})),
        known_regions=REGIONS,
        airport_loader=lambda *, include_small: AIRPORTS,
        **options,
    )
    with local_server(
        app, workers=workers, release_workers=flight_gates.release_all
    ) as url:
        yield url


@pytest.fixture
def restartable_server():
    def no_search(*args, cancel=None, **kwargs):
        raise AssertionError("The form must not start a search")

    def build_app(**changes):
        return create_app(
            _defaults(**changes),
            known_regions=REGIONS,
            search_runner=no_search,
            airport_loader=lambda *, include_small: AIRPORTS,
            cache_enabled=False,
        )

    def replace_app(**changes):
        nonlocal app
        app = build_app(**changes)

    app = build_app()
    with local_server(lambda env, start: app(env, start)) as url:
        yield url, replace_app
