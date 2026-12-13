"""The one factory of the paid fallbacks of a job (ADR 0018).

``search_setup.build_fallbacks`` makes the ``Fallbacks`` of one run or deep
search from the provider settings: a provider is active with an API key, its
switch on, a limit above 0 and an active store. Without an active store there are no
fallbacks, and a run warns once. The transports are fakes in place of
``make_transport``; no request leaves the test.
"""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest
from fake_paid import KEY

from flight_search import search_setup, searchapi_api, serpapi_api
from flight_search.settings_file import ProviderSettings
from flight_search.store import open_store


@pytest.fixture
def made(monkeypatch):
    """The API key each fake ``make_transport`` was called with."""
    keys: dict[str, str] = {}
    for name, module in (("serpapi", serpapi_api), ("searchapi", searchapi_api)):

        def make(api_key, _stops, name=name):
            keys[name] = api_key
            return lambda *args: []

        monkeypatch.setattr(module, "make_transport", make)
    return keys


def _providers(serpapi=None, searchapi=None):
    return {
        "serpapi": serpapi or ProviderSettings(),
        "searchapi": searchapi or ProviderSettings(),
    }


@pytest.mark.parametrize(
    "serpapi, searchapi, active",
    [
        (ProviderSettings(), ProviderSettings(), ()),
        (
            ProviderSettings(api_key=KEY, max_requests=3),
            ProviderSettings(),
            (("serpapi", 3),),
        ),
        (
            ProviderSettings(api_key=KEY, fallback=False),
            ProviderSettings(api_key=KEY + "2", max_requests=4),
            (("searchapi", 4),),
        ),
        (
            ProviderSettings(api_key=KEY, max_requests=1),
            ProviderSettings(api_key=KEY + "2", max_requests=2),
            (("serpapi", 1), ("searchapi", 2)),
        ),
        (
            ProviderSettings(api_key=KEY, max_requests=0),
            ProviderSettings(api_key=KEY + "2", max_requests=2),
            (("searchapi", 2),),
        ),
    ],
    ids=["no-key", "serpapi", "serpapi-switched-off", "both-in-order", "limit-0"],
)
def test_a_provider_is_active_with_a_key_its_switch_on_and_a_limit(
    tmp_path, made, serpapi, searchapi, active
):
    store = open_store(tmp_path, ttl=timedelta(days=1))

    fallbacks = search_setup.build_fallbacks(_providers(serpapi, searchapi), store)

    if not active:
        assert fallbacks is None or fallbacks.providers == ()
        return
    assert fallbacks is not None
    assert [(p.name, p.max_requests) for p in fallbacks.providers] == list(active)
    expected_keys = {"serpapi": KEY, "searchapi": KEY + "2"}
    assert made == {name: expected_keys[name] for name, _ in active}


@pytest.mark.parametrize(
    "enabled, ttl",
    [(False, timedelta(days=1)), (True, timedelta(0))],
    ids=["no-cache", "ttl-0"],
)
def test_an_inactive_store_has_no_fallbacks_and_warns(
    tmp_path, made, caplog, enabled, ttl
):
    store = open_store(tmp_path, ttl=ttl, enabled=enabled)
    providers = _providers(ProviderSettings(api_key=KEY))

    with caplog.at_level(logging.DEBUG):
        fallbacks = search_setup.build_fallbacks(providers, store)

    assert fallbacks is None
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert KEY not in caplog.text
