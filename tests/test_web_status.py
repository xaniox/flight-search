"""The request status of the browser menu: ``GET /api/status``.

It reports the version, the read-only settings the server started with and
the paid providers in chain order, each with its state and the balance its
free account endpoint reports on this call. Every test is offline: the
account endpoints answer through ``fake_paid.FakeHttp`` in place of
``urllib.request.urlopen``.
"""

from __future__ import annotations

import importlib.metadata
import logging
import urllib.error
import urllib.request
from datetime import datetime
from http.client import IncompleteRead
from pathlib import Path

import pytest
from fake_paid import (
    KEY,
    OTHER_KEY,
    SEARCHAPI_HOST,
    SERPAPI_HOST,
    FakeHttp,
    assert_no_secret,
    paid_client,
    searchapi_me,
    serpapi_account,
)

from flight_search.settings_file import ProviderSettings


@pytest.fixture
def accounts(monkeypatch) -> FakeHttp:
    fake = FakeHttp()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return fake


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    directory = tmp_path / "home"
    directory.mkdir()
    monkeypatch.setenv("HOME", str(directory))
    return directory


def _status(client) -> dict:
    response = client.get("/api/status")
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def _both_keys(*, serpapi_max: int = 10, searchapi_max: int = 10, **changes):
    return {
        "serpapi": ProviderSettings(api_key=KEY, max_requests=serpapi_max, **changes),
        "searchapi": ProviderSettings(
            api_key=OTHER_KEY, max_requests=searchapi_max, **changes
        ),
    }


def test_the_status_reports_version_settings_and_the_providers_in_chain_order(
    tmp_path, home, accounts
):
    accounts.outcomes = {
        SERPAPI_HOST: serpapi_account(KEY, 238),
        SEARCHAPI_HOST: searchapi_me(96),
    }
    config = home / ".config" / "flight-search" / "config.toml"
    client = paid_client(
        tmp_path / "cache", _both_keys(serpapi_max=3), config_file=config
    )

    response = client.get("/api/status")
    status = response.get_json()

    assert status["version"] == importlib.metadata.version("flight-search")
    assert status["settings"] == {
        "cache_enabled": True,
        "cache_ttl_seconds": 30 * 24 * 3600,
        "stale_after_seconds": 24 * 3600,
        "config_file": "~/.config/flight-search/config.toml",
    }
    providers = status["providers"]
    checked = [provider.pop("checked_at") for provider in providers]
    assert providers == [
        {
            "name": "serpapi",
            "label": "SerpApi",
            "state": "on",
            "off_reason": None,
            "max_requests": 3,
            "balance": 238,
            "balance_error": None,
        },
        {
            "name": "searchapi",
            "label": "SearchApi",
            "state": "on",
            "off_reason": None,
            "max_requests": 10,
            "balance": 96,
            "balance_error": None,
        },
    ]
    for value in checked:
        assert isinstance(value, str)
        datetime.fromisoformat(value)
    # SerpApi's account answer echoes the key; the status does not.
    assert_no_secret(response.get_data(as_text=True), accounts, hosts=True)


@pytest.mark.parametrize(
    ("options", "where", "cache_enabled", "ttl"),
    [
        ({"cache_enabled": False}, "home", False, None),
        ({"cache_ttl": "0"}, "home", False, None),
        ({"cache_ttl": "7d", "stale_after": "90m"}, "home", True, 7 * 24 * 3600),
        ({}, "elsewhere", True, 30 * 24 * 3600),
        ({}, None, True, 30 * 24 * 3600),
    ],
    ids=["cache-off", "ttl-0", "own-durations", "outside-home", "no-config-file"],
)
def test_the_settings_are_those_the_server_started_with(
    tmp_path, home, accounts, options, where, cache_enabled, ttl
):
    if where == "home":
        config = home / "flight-search.toml"
        shown = "~/flight-search.toml"
    elif where == "elsewhere":
        config = tmp_path / "elsewhere" / "config.toml"
        shown = str(config)
    else:
        config = shown = None
    client = paid_client(tmp_path / "cache", {}, config_file=config, **options)

    settings = _status(client)["settings"]

    assert settings == {
        "cache_enabled": cache_enabled,
        "cache_ttl_seconds": ttl,
        "stale_after_seconds": 90 * 60 if "stale_after" in options else 24 * 3600,
        "config_file": shown,
    }


NO_KEYS = {"serpapi": ProviderSettings(), "searchapi": ProviderSettings()}


@pytest.mark.parametrize(
    ("configured", "options", "shown", "asked"),
    [
        (NO_KEYS, {}, [("off", "no_key", None)] * 2, []),
        (_both_keys(fallback=False), {}, [("off", "switched_off", None)] * 2, []),
        (
            _both_keys(serpapi_max=0, searchapi_max=0),
            {},
            [("off", "no_requests", None)] * 2,
            [],
        ),
        (_both_keys(), {"cache_enabled": False}, [("off", "no_cache", None)] * 2, []),
        (_both_keys(), {"cache_ttl": "0"}, [("off", "no_cache", None)] * 2, []),
        (
            {"serpapi": ProviderSettings(api_key=KEY), "searchapi": ProviderSettings()},
            {},
            [("on", None, 238), ("off", "no_key", None)],
            [SERPAPI_HOST],
        ),
    ],
    ids=["no-key", "switched-off", "limit-0", "cache-off", "ttl-0", "one-key"],
)
def test_only_an_active_provider_is_asked_and_an_inactive_one_shows_its_reason(
    tmp_path, accounts, configured, options, shown, asked
):
    accounts.outcomes = {
        SERPAPI_HOST: serpapi_account(KEY, 238),
        SEARCHAPI_HOST: searchapi_me(96),
    }
    client = paid_client(tmp_path / "cache", configured, **options)

    providers = _status(client)["providers"]

    assert [p["name"] for p in providers] == ["serpapi", "searchapi"]
    assert [(p["state"], p["off_reason"], p["balance"]) for p in providers] == shown
    assert [p["max_requests"] for p in providers] == [
        settings.max_requests for settings in configured.values()
    ]
    assert accounts.hosts() == asked


def test_each_status_call_asks_the_accounts_again(tmp_path, accounts):
    client = paid_client(tmp_path / "cache", _both_keys())
    accounts.outcomes = {
        SERPAPI_HOST: serpapi_account(KEY, 238),
        SEARCHAPI_HOST: searchapi_me(96),
    }
    first = [p["balance"] for p in _status(client)["providers"]]
    accounts.outcomes = {
        SERPAPI_HOST: serpapi_account(KEY, 236),
        SEARCHAPI_HOST: searchapi_me(95),
    }
    second = [p["balance"] for p in _status(client)["providers"]]

    assert first == [238, 96]
    assert second == [236, 95]
    assert sorted(accounts.hosts()) == sorted([SERPAPI_HOST, SEARCHAPI_HOST] * 2)


@pytest.mark.parametrize(
    ("outcome", "error"),
    [
        ((401, {"error": f"Invalid API key {KEY} {OTHER_KEY}"}), "key_rejected"),
        ((403, {"error": "Forbidden"}), "key_rejected"),
        # Any other HTTP status is no rejected key.
        ((429, {"error": "Your account has run out of searches."}), "unavailable"),
        # The clients' tests hold how each other failure becomes a
        # ProviderError; one that is no ProviderError at first stands for them.
        (IncompleteRead(b'{"account'), "unavailable"),
    ],
    ids=["http-401", "http-403", "http-429", "cut-answer"],
)
def test_a_failed_balance_is_reported_without_naming_key_or_url(
    tmp_path, accounts, caplog, outcome, error
):
    accounts.outcomes = {SERPAPI_HOST: outcome, SEARCHAPI_HOST: outcome}
    client = paid_client(tmp_path / "cache", _both_keys())

    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/status")

    assert response.status_code == 200
    providers = response.get_json()["providers"]
    assert [(p["state"], p["balance"], p["balance_error"]) for p in providers] == [
        ("on", None, error),
        ("on", None, error),
    ]
    assert_no_secret(
        response.get_data(as_text=True) + caplog.text, accounts, hosts=True
    )
