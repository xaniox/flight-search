from datetime import date, datetime, timedelta

import pytest
from fake_flights import SegmentLeg, SegmentResult

from flight_search import fli_api
from flight_search.cache import Cache
from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.detail import fetch_options
from flight_search.fli_api import RequestBudget

DAY = date(2026, 11, 13)
ROW = SegmentResult(
    [SegmentLeg("FRA", "BCN", datetime(2026, 11, 13, 7, 10), ("LH", "Lufthansa"))]
)


def _record_detail_results(monkeypatch, results=None):
    calls = []

    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return results if results is not None else []

    monkeypatch.setattr(fli_api, "_search_results", fake)
    return calls


def test_fetch_leg_out_searches_home_to_codes(monkeypatch):
    calls = _record_detail_results(monkeypatch, results=[ROW, (ROW, ROW)])
    settings = SearchSettings()
    restrictions = object()

    result = fli_api.fetch_leg(
        ("FRA", "STR"), ("BCN", "PMI"), DAY, "out", restrictions, settings
    )

    assert result == fli_api.options_from_results([ROW])
    assert all(isinstance(option, FlightOption) for option in result)
    ((args, _),) = calls
    assert args == (["FRA", "STR"], ["BCN", "PMI"], DAY, restrictions, settings)


def test_fetch_leg_ret_searches_codes_to_home(monkeypatch):
    calls = _record_detail_results(monkeypatch)
    settings = SearchSettings()
    restrictions = object()

    result = fli_api.fetch_leg(
        ("FRA", "STR"), ("BCN", "PMI"), DAY, "ret", restrictions, settings
    )

    assert result == []
    ((args, _),) = calls
    assert args == (["BCN", "PMI"], ["FRA", "STR"], DAY, restrictions, settings)


def test_fetch_leg_passes_none_restrictions_through(monkeypatch):
    calls = _record_detail_results(monkeypatch)

    fli_api.fetch_leg(("FRA",), ("BCN",), DAY, "out", None, SearchSettings())

    ((args, _),) = calls
    assert args[3] is None


def test_detail_fetch_options_routes_through_fetch_leg(monkeypatch, tmp_path):
    seen = []

    def fake_fetch_leg(home, codes, day, direction, restrictions, settings):
        seen.append((home, codes, day, direction, restrictions, settings))
        return []

    monkeypatch.setattr(fli_api, "fetch_leg", fake_fetch_leg, raising=False)
    monkeypatch.setattr(fli_api, "_search_results", lambda *a, **k: [])
    settings = SearchSettings()

    fetch_options(
        home=("FRA",),
        city_codes=("BCN",),
        day=DAY,
        direction="ret",
        restrictions=None,
        settings=settings,
        cache=Cache(directory=tmp_path, ttl=timedelta(0)),
        budget=RequestBudget(),
    )

    assert seen == [(("FRA",), ("BCN",), DAY, "ret", None, settings)]


def test_discovery_worker_routes_through_fetch_leg(monkeypatch, tmp_path):
    from flight_search.discover import run_discovery
    from flight_search.windows import DepartureWindow, ReturnWindow

    seen = []

    def fake_fetch_leg(home, codes, day, direction, restrictions, settings):
        seen.append((tuple(home), tuple(codes), day, direction))
        return []

    monkeypatch.setattr(fli_api, "fetch_leg", fake_fetch_leg, raising=False)
    monkeypatch.setattr(fli_api, "_search_results", lambda *a, **k: [])

    run_discovery(
        destinations=("BCN",),
        home=("FRA",),
        depart_dates=[DAY],
        return_dates=[DAY + timedelta(days=2)],
        depart_window=DepartureWindow(),
        return_window=ReturnWindow(),
        settings=SearchSettings(),
        cache=Cache(directory=tmp_path, ttl=timedelta(0)),
        budget=RequestBudget(100),
        batch_size=2,
        concurrency=1,
    )

    assert sorted(seen) == [
        (("FRA",), ("BCN",), DAY, "out"),
        (("FRA",), ("BCN",), DAY + timedelta(days=2), "ret"),
    ]


def test_resolve_airport_returns_the_upper_case_code():
    assert fli_api.resolve_airport("fra") == "FRA"
    with pytest.raises(ValueError, match="Unknown airport"):
        fli_api.resolve_airport("XXQ")


@pytest.mark.parametrize(
    ("call", "status_code"),
    [
        (
            lambda: fli_api.fetch_leg(
                ("FRA",), ("BCN",), DAY, "out", None, SearchSettings()
            ),
            429,
        ),
        (
            lambda: fli_api.roundtrip_price(
                ["FRA"], ["BCN"], DAY, DAY, SearchSettings()
            ),
            429,
        ),
        (
            lambda: fli_api.fetch_leg(
                ("FRA",), ("BCN",), DAY, "out", None, SearchSettings()
            ),
            None,
        ),
    ],
    ids=["fetch-http", "roundtrip-http", "fetch-other"],
)
def test_provider_failures_leave_as_provider_error(monkeypatch, call, status_code):
    # The provider's own errors, reached through the adapter's namespace.
    def fail(*args, **kwargs):
        if status_code is None:
            raise fli_api.SearchClientError("no payload")
        raise fli_api.SearchHTTPError("Rate limited", status_code=status_code)

    monkeypatch.setattr(fli_api, "_search_results", fail)

    with pytest.raises(fli_api.ProviderError) as caught:
        call()

    assert caught.value.status_code == status_code
    assert caught.value.kind == (
        "SearchClientError" if status_code is None else "SearchHTTPError"
    )
