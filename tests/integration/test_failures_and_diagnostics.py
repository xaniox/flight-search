"""What a run says when requests fail, nothing is found or the user stops it,
and what ``--debug`` logs (docs/behaviour.md, Requests, failures and
diagnostics)."""

from __future__ import annotations

import io
import json
import logging
import re
import sys

import pytest
from cli_runs import (
    BASE_ARGS,
    MODES,
    REGION_ARGS,
    run_json,
    run_printed,
    weekend_args,
)
from fake_flights import empty_detail_results, fake_detail_results

from flight_search.transport import ProviderError

# --- Failed requests ----------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_a_failed_request_is_reported_and_the_rest_is_shown(
    cache_dir, capsys, transport, mode
):
    """Batches of two: (BCN, CIA), (FCO, GRO), (LIS, PMI); the last one fails."""

    def answer(origins, destinations, *args, **kwargs):
        if set(destinations) == {"LIS", "PMI"}:
            raise RuntimeError("fake outage")
        return fake_detail_results(origins, destinations, *args, **kwargs)

    transport.answer = answer
    options = (*REGION_ARGS, "--batch-size", "2", "--no-cache")
    search = weekend_args(mode, *options, origin="FRA,STR")

    found = run_json(capsys, cache_dir, *search)
    assert {hit["city"] for hit in found["best_per_city"]} == {"Barcelona", "Rome"}
    [failure] = found["failed"]
    assert "fake outage" in failure

    code, _, err = run_printed(capsys, *search, "--quiet")
    assert code == 0
    assert "warning" in err
    assert "fake outage" in err


@pytest.mark.parametrize("mode", MODES)
def test_a_run_whose_every_request_fails_ends_with_the_cause(
    cache_dir, capsys, transport, mode
):
    def offline(*_args, **_kwargs):
        raise ConnectionError("network is unreachable")

    transport.answer = offline

    code, out, err = run_printed(
        capsys, *weekend_args(mode, "--dest", "PMI"), "--quiet", "--format", "json"
    )

    assert (code, out) == (2, "")
    assert "network is unreachable" in err
    assert "Google returned no" not in err


def test_a_failed_comparison_keeps_the_results_and_the_prices_it_has(
    cache_dir, capsys, transport
):
    compared = []

    def answer(*args, return_date=None, **kwargs):
        if return_date is not None:
            compared.append(args)
            if len(compared) > 1:
                raise ProviderError("Too Many Requests", status_code=429, kind="HTTP")
        return fake_detail_results(*args, return_date=return_date, **kwargs)

    transport.answer = answer

    code, out, err = run_printed(
        capsys, *BASE_ARGS, *REGION_ARGS, "--compare-roundtrip"
    )

    assert code == 0
    assert "Round-trip comparison failed: Too Many Requests; prices incomplete." in err
    assert re.search(r"vs RT [+−]€\d+", out)
    assert "vs RT n/a" in out


# --- Nothing found, Ctrl-C ----------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("roundtrip", "No priced candidates. Google returned no rows"),
        ("oneway", "No one-way flights"),
    ],
)
def test_a_search_without_a_flight_says_so_and_exits_1(
    cache_dir, capsys, transport, mode, message
):
    transport.answer = empty_detail_results

    code, _, err = run_printed(capsys, *weekend_args(mode, *REGION_ARGS), "--quiet")

    assert code == 1
    assert message in err


@pytest.mark.parametrize(
    ("mode", "during_comparison"),
    [("roundtrip", False), ("roundtrip", True), ("oneway", False)],
    ids=["roundtrip", "comparison", "oneway"],
)
def test_ctrl_c_prints_cancelled_and_exits_130(
    cache_dir, capsys, transport, mode, during_comparison
):
    """That the queued requests are dropped is tested in
    ``test_request_budget.py``."""

    def answer(*args, return_date=None, **kwargs):
        if (return_date is not None) == during_comparison:
            raise KeyboardInterrupt
        return fake_detail_results(*args, return_date=return_date, **kwargs)

    transport.answer = answer
    compare = ("--compare-roundtrip",) if during_comparison else ()

    code, _, err = run_printed(
        capsys, *weekend_args(mode, "--dest", "PMI", *compare), "--quiet"
    )

    assert code == 130
    assert err.splitlines()[-1] == "Cancelled."


# --- --debug ------------------------------------------------------------------


def logged(err: str) -> dict[str, str]:
    """Phase -> its log lines; the thread behind the phase is left out."""
    phases: dict[str, str] = {}
    for line in err.splitlines():
        found = re.match(r"\S+ \S+ [A-Z]+ +([\w-]+)[^|]* \| (.*)", line)
        assert found, line
        phases[found[1]] = phases.get(found[1], "") + found[2] + "\n"
    return phases


def sources(lines: str) -> set[str]:
    """Where the logged flights came from."""
    return set(re.findall(r"\b(Google|cache) in ", lines))


def test_debug_logs_every_phase_and_the_source_of_the_flights_to_stderr(
    cache_dir, capsys, transport
):
    """The JSON on stdout stays whole; without --debug nothing is logged."""

    def logging_provider(*args, **kwargs):
        logging.getLogger("fli.search._tfs").debug("fli debug marker")
        return fake_detail_results(*args, **kwargs)

    transport.answer = logging_provider
    json_output = ("--cache-dir", str(cache_dir), "--format", "json", "--quiet")
    args = (*BASE_ARGS, *REGION_ARGS, "--compare-roundtrip", *json_output)
    fetching = {"Discovery", "Confirmation", "Round-trip"}

    for source in ("Google", "cache"):
        code, out, err = run_printed(capsys, *args, "--debug")
        assert code == 0
        assert json.loads(out)["results"]
        phases = logged(err)
        assert fetching <= phases.keys()
        for phase in fetching:
            assert source in sources(phases[phase]), phase
        if source == "Google":
            assert "Transport" in phases
            transport.calls.clear()
    assert transport.calls == []

    assert run_printed(capsys, *args)[2] == ""


def test_debug_logs_and_interactive_progress_use_separate_lines(
    cache_dir, capsys, monkeypatch
):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    terminal = Terminal()
    monkeypatch.setattr(sys, "stderr", terminal)
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("NO_COLOR")
    options = ("--format", "json", "--debug", "--concurrency", "1")

    code, out, _ = run_printed(capsys, *BASE_ARGS, *REGION_ARGS, *options)

    assert code == 0
    assert json.loads(out)["results"]
    raw = terminal.getvalue()
    assert "\x1b[2K" in raw
    assert "Pricing destinations" in raw
    plain = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", raw)
    debug_lines = [line for line in plain.splitlines() if " DEBUG " in line]
    assert any(re.search(r"Discovery +\| Starting", line) for line in debug_lines)
    assert all(re.match(r"\d{4}-\d{2}-\d{2} ", line) for line in debug_lines)
