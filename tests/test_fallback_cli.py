"""The paid fallbacks in the CLI (ADR 0018).

The key comes from ``[serpapi] api_key`` of the config file and the limit
from ``--serpapi-max-requests``. A run warns at the limit and without a
cache, names the paid requests per provider in its closing summary and never
shows the key or the provider's URL; which fetch may buy is guarded in
``test_fallback_runs``. Every test is offline: Google is the recording fake
of ``test_oneway_cli``; SerpApi is ``fake_paid.Paid`` in place of
``serpapi_api.make_transport``, or the real client over a failing
``fake_paid.FakeHttp``.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.request

import pytest
from fake_flights import empty_detail_results
from fake_paid import KEY, SERPAPI_HOST, FakeHttp, Paid
from test_oneway_cli import (  # noqa: F401
    BASE,
    _run,
    _write_config,
    cache_dir,
    transport,
)

from flight_search import serpapi_api


@pytest.fixture
def serpapi(monkeypatch, xdg_config_home):
    fake = Paid("serpapi")
    monkeypatch.setattr(serpapi_api, "make_transport", fake.make_transport)
    _write_config(xdg_config_home, f'[serpapi]\napi_key = "{KEY}"\n')
    return fake


def _fallback_warnings(caplog, err: str) -> list[str]:
    """Warning records and warning lines about the paid fallbacks."""
    texts = [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    ]
    texts += [line for line in err.splitlines() if "warning" in line.lower()]
    return [
        text
        for text in texts
        if "fallback" in text.lower() or "serpapi" in text.lower()
    ]


# --- Flags, warnings and summary ---------------------------------------------


ROUNDTRIP = ("roundtrip", *BASE[1:])


@pytest.mark.parametrize(
    "base, skipped",
    [(BASE, 4), (ROUNDTRIP, 2)],
    ids=["oneway", "roundtrip"],
)
def test_each_mode_buys_up_to_the_limit_warns_and_sums_up_per_provider(
    cache_dir,  # noqa: F811
    transport,  # noqa: F811
    serpapi,
    capsys,
    caplog,
    base,
    skipped,
):
    transport.answer = empty_detail_results

    with caplog.at_level(logging.DEBUG, logger="flight_search"):
        code = _run(
            cache_dir, "--dest", "PMI,LIS", "--serpapi-max-requests", "2", base=base
        )

    # Two airports alone: one-way six single fetches (three days), round trip
    # four (two legs); two bought each time.
    assert code in (0, 1)
    assert serpapi.keys == [KEY]
    assert len(serpapi.calls) == 2
    err = capsys.readouterr().err
    assert _fallback_warnings(caplog, err)
    summaries = [
        record.getMessage()
        for record in caplog.records
        if "SerpApi" in record.getMessage() and "skipped" in record.getMessage()
    ]
    assert summaries, [record.getMessage() for record in caplog.records]
    numbers = re.findall(r"\d+", summaries[-1].split("SerpApi", 1)[1])
    assert [int(number) for number in numbers[:2]] == [2, skipped]


# --- No fallbacks without a cache --------------------------------------------


@pytest.mark.parametrize(
    "extra, warnings",
    [((), 1), (("--dry-run",), 0)],
    ids=["run-warns-once", "estimate-warns-not"],
)
def test_without_a_cache_no_provider_is_asked_and_only_the_run_warns(
    cache_dir,  # noqa: F811
    transport,  # noqa: F811
    serpapi,
    capsys,
    caplog,
    extra,
    warnings,
):
    transport.answer = empty_detail_results

    with caplog.at_level(logging.DEBUG, logger="flight_search"):
        _run(cache_dir, "--dest", "PMI", "--no-cache", *extra)

    assert serpapi.calls == []
    assert len(_fallback_warnings(caplog, capsys.readouterr().err)) == warnings


def test_the_estimate_counts_a_paid_entry_like_the_run(
    cache_dir,  # noqa: F811
    transport,  # noqa: F811
    serpapi,
    capsys,
):
    transport.answer = empty_detail_results
    _run(cache_dir, "--dest", "PMI")
    assert len(serpapi.calls) == 3
    transport.calls.clear()

    # Another window: Google has no entry for it, the paid entries answer.
    args = ("--dest", "PMI", "--depart-after", "15", "--format", "json")
    capsys.readouterr()
    assert _run(cache_dir, *args, "--dry-run") == 0
    estimate = json.loads(capsys.readouterr().out)["estimated_requests"]
    _run(cache_dir, *args)

    assert estimate == len(transport.calls) == 0
    assert len(serpapi.calls) == 3


# --- The key never shows -----------------------------------------------------


@pytest.mark.parametrize("output", ["text", "json"])
def test_a_failing_provider_shows_neither_key_nor_url(
    cache_dir,  # noqa: F811
    transport,  # noqa: F811
    monkeypatch,
    xdg_config_home,
    capsys,
    caplog,
    output,
):
    transport.answer = empty_detail_results
    _write_config(xdg_config_home, f'[serpapi]\napi_key = "{KEY}"\n')
    rejected = (401, {"error": f"Invalid API key: {KEY}"})
    monkeypatch.setattr(
        urllib.request, "urlopen", FakeHttp(outcomes={SERPAPI_HOST: rejected})
    )

    with caplog.at_level(logging.DEBUG):
        _run(cache_dir, "--dest", "PMI", "--format", output)

    captured = capsys.readouterr()
    for text in (captured.out, captured.err, caplog.text):
        assert KEY not in text
        assert "serpapi.com" not in text
