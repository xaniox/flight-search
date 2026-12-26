"""The balance of the paid providers from their free account endpoints.

Each client module reads the searches an API key has left with
``balance(api_key) -> int``: SerpApi from ``account.json``, SearchApi from
``/api/v1/me`` (ADR 0019: the client is the stable interface that sees
request, mapping and failures). The request goes through the envelope the searches use, whose
failures ``test_paid_providers`` holds; here only what the balance adds.
``urllib.request.urlopen`` is ``fake_paid.FakeHttp`` in every test; no test
reaches a provider.
"""

from __future__ import annotations

import importlib
import logging
import urllib.request
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fake_paid import (
    HOST,
    KEY,
    PROVIDERS,
    FakeHttp,
    assert_no_secret,
    searchapi_me,
    serpapi_account,
)

from flight_search.transport import ProviderError


@pytest.fixture
def http(monkeypatch) -> FakeHttp:
    fake = FakeHttp()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return fake


def _account(provider: str, left: int) -> dict:
    return serpapi_account(KEY, left) if provider == "serpapi" else searchapi_me(left)


def _balance(provider: str, http: FakeHttp, outcome: Any) -> int:
    http.outcomes[HOST[provider]] = outcome
    return importlib.import_module(f"flight_search.{provider}_api").balance(KEY)


@pytest.mark.parametrize("provider", PROVIDERS)
def test_the_balance_is_the_searches_left_from_the_free_account_endpoint(
    provider, http
):
    assert _balance(provider, http, _account(provider, 238)) == 238

    (request,) = http.requests
    url = urlsplit(request.full_url)
    assert request.get_method() == "GET"
    assert url.scheme == "https"
    if provider == "serpapi":
        assert (url.hostname, url.path) == ("serpapi.com", "/account.json")
        assert parse_qs(url.query)["api_key"] == [KEY]
    else:
        assert (url.hostname, url.path) == ("www.searchapi.io", "/api/v1/me")
        assert request.get_header("Authorization") == f"Bearer {KEY}"
        assert KEY not in request.full_url
    assert http.timeouts == [10]


MISSING_FIELD = {
    "serpapi": {"plan_searches_left": 5, "api_key": KEY},
    "searchapi": {"account": {"remaining_credits": 5}},
}

FAILURES = {
    "http-401": lambda _provider: (401, {"error": f"Invalid API key {KEY}."}),
    "timeout": lambda _provider: TimeoutError("timed out"),
    "missing-field": lambda provider: MISSING_FIELD[provider],
}


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("failure", sorted(FAILURES))
def test_a_failed_balance_request_is_a_provider_error_naming_neither_key_nor_url(
    provider, failure, http, caplog
):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ProviderError) as raised:
        _balance(provider, http, FAILURES[failure](provider))
    assert http.requests
    assert_no_secret(str(raised.value) + caplog.text, http)
    if failure == "timeout":
        assert raised.value.kind == "timeout"
        assert "within 10 s" in str(raised.value)
