"""The request status in the browser's menu: ``GET /api/status``.

It shows the settings the server started with and, per paid provider, whether it
is on, its limit and the searches its key has left (docs/behaviour.md, Paid
fallbacks). Every test starts the server like ``flight-search web`` with a config
file; the providers' free account endpoints answer through ``fake_paid.FakeHttp``.
"""

from __future__ import annotations

import importlib.metadata
import logging
import urllib.request
from datetime import datetime
from http.client import IncompleteRead
from urllib.parse import parse_qs, urlsplit

import pytest
from cache_db import cache_file
from cli_runs import write_config
from fake_paid import (
    KEY,
    OTHER_KEY,
    SEARCHAPI_HOST,
    SERPAPI_HOST,
    FakeHttp,
    assert_no_secret,
    paid_config,
    searchapi_me,
    serpapi_account,
)
from web_client import client_from_cli

HOUR = 3600


@pytest.fixture
def accounts(monkeypatch) -> FakeHttp:
    """The account endpoints; SerpApi has 238 searches left, SearchApi 96."""
    fake = FakeHttp(
        outcomes={
            SERPAPI_HOST: serpapi_account(KEY, 238),
            SEARCHAPI_HOST: searchapi_me(96),
        }
    )
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return fake


def status(client) -> dict:
    response = client.get("/api/status")
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def balances(client) -> list[int | None]:
    return [provider["balance"] for provider in status(client)["providers"]]


def test_the_menu_shows_the_searches_each_key_has_left_now(
    monkeypatch, xdg_config_home, accounts
):
    write_config(xdg_config_home, paid_config(serpapi="max_requests = 3", searchapi=""))
    client = client_from_cli(monkeypatch)

    shown = status(client)

    assert shown["version"] == importlib.metadata.version("flight-search")
    checked = [provider.pop("checked_at") for provider in shown["providers"]]
    assert all(datetime.fromisoformat(value) for value in checked)
    on = {"state": "on", "off_reason": None, "balance_error": None}
    assert shown["providers"] == [
        {
            "name": "serpapi",
            "label": "SerpApi",
            "max_requests": 3,
            "balance": 238,
            **on,
        },
        {
            "name": "searchapi",
            "label": "SearchApi",
            "max_requests": 10,
            "balance": 96,
            **on,
        },
    ]
    # Each provider was asked at its free endpoint, with its own key, and the
    # menu does not wait long. SerpApi's answer echoes the key; the menu does not.
    asked = {
        urlsplit(request.full_url).hostname: request for request in accounts.requests
    }
    serpapi = urlsplit(asked[SERPAPI_HOST].full_url)
    assert (serpapi.scheme, serpapi.path) == ("https", "/account.json")
    assert parse_qs(serpapi.query) == {"api_key": [KEY]}
    searchapi = asked[SEARCHAPI_HOST]
    assert searchapi.full_url == f"https://{SEARCHAPI_HOST}/api/v1/me"
    assert searchapi.get_header("Authorization") == f"Bearer {OTHER_KEY}"
    assert accounts.timeouts == [10, 10]
    assert_no_secret(str(shown), accounts, hosts=True)

    # The balance is asked again each time the menu asks.
    accounts.outcomes[SERPAPI_HOST] = serpapi_account(KEY, 236)
    assert balances(client) == [236, 96]


TABLES = paid_config(serpapi="max_requests = 3", searchapi="fallback = false")
CACHE = 'cache_dir = "{cache_dir}"\ncache_ttl = "2d"\nstale_after = "6h"\n'


@pytest.mark.parametrize(
    ("config", "settings", "providers", "asked"),
    [
        (None, (30 * 24, 24), [("no_key", 10, None)] * 2, []),
        (
            CACHE + TABLES,
            (2 * 24, 6),
            [(None, 3, 238), ("switched_off", 10, None)],
            [SERPAPI_HOST],
        ),
        (
            f"cache = false\n{CACHE}{TABLES}",
            (None, 6),
            [("no_cache", 3, None), ("switched_off", 10, None)],
            [],
        ),
        (
            f'cache_ttl = "0"\n{paid_config(serpapi="max_requests = 0", searchapi="")}',
            (None, 24),
            [("no_requests", 0, None), ("no_cache", 10, None)],
            [],
        ),
    ],
    ids=["no-file", "file", "cache-off", "cache-keeps-nothing"],
)
def test_the_menu_shows_the_config_file_and_why_a_provider_is_off(
    tmp_path, monkeypatch, xdg_config_home, accounts, config, settings, providers, asked
):
    """The browser has no field for them (docs/behaviour.md, Configuration). A
    provider that is off is not asked."""
    directory = tmp_path / "prices"
    path = None
    if config is not None:
        text = config.format(cache_dir=directory.as_posix())
        path = write_config(xdg_config_home, text)
        # A file below the home directory is shown from there.
        monkeypatch.setenv("HOME", str(xdg_config_home))
    client = client_from_cli(monkeypatch)

    shown = status(client)

    ttl_hours, stale_hours = settings
    assert shown["settings"] == {
        "cache_enabled": ttl_hours is not None,
        "cache_ttl_seconds": ttl_hours and ttl_hours * HOUR,
        "stale_after_seconds": stale_hours * HOUR,
        "config_file": path and f"~/{path.relative_to(xdg_config_home)}",
    }
    assert [
        (row["off_reason"], row["max_requests"], row["balance"])
        for row in shown["providers"]
    ] == providers
    assert [row["state"] for row in shown["providers"]] == [
        "off" if reason else "on" for reason, _, _ in providers
    ]
    assert accounts.hosts() == asked
    # Every job, an estimate too, opens the store in the directory of the file.
    estimate = client.post("/api/estimate", json={"dest": ["LIS"]})
    assert estimate.status_code == 200, estimate.get_json()
    assert cache_file(directory).exists() is (config == CACHE + TABLES)


@pytest.mark.parametrize(
    ("outcome", "error"),
    [
        ((401, {"error": f"Invalid API key {KEY} {OTHER_KEY}"}), "key_rejected"),
        ((429, {"error": "Your account has run out of searches."}), "unavailable"),
        (IncompleteRead(b'{"account'), "unavailable"),
        # SerpApi's other fields count only a part of what is left.
        ({"plan_searches_left": 5, "account": {"remaining_credits": 5}}, "unavailable"),
    ],
    ids=["http-401", "http-429", "cut-answer", "missing-field"],
)
def test_a_failed_balance_is_shown_as_such_and_names_neither_key_nor_url(
    monkeypatch, xdg_config_home, accounts, caplog, outcome, error
):
    accounts.outcomes = dict.fromkeys((SERPAPI_HOST, SEARCHAPI_HOST), outcome)
    write_config(xdg_config_home, paid_config(serpapi="", searchapi=""))
    client = client_from_cli(monkeypatch)

    with caplog.at_level(logging.DEBUG):
        shown = status(client)

    assert [
        (p["state"], p["balance"], p["balance_error"]) for p in shown["providers"]
    ] == [("on", None, error)] * 2
    assert_no_secret(str(shown) + caplog.text, accounts, hosts=True)
