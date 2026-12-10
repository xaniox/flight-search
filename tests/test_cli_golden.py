"""Approved output of the roundtrip command.

A safety net for refactoring the search core: ``cli.main`` runs offline
against a fake provider (``fake_flights.use_provider``), a fixed airport list, a frozen
"today" and a tmp cache, and its stdout, stderr and exit code must equal the
approved files under ``tests/golden/`` (``<case>.txt`` and
``<case>.stderr.txt``). The fakes make the output deterministic, so the files
are committed and every change of the output shows as a diff in review. A run
without ``GOLDEN_UPDATE=1`` only compares and fails on a missing file, so no
test rewrites them by accident; record them with ``GOLDEN_UPDATE=1`` only for
an intended output change and review the diff.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from airport_factory import airport
from cache_db import age
from fake_flights import (
    empty_detail_results,
    failing_batch_detail_results,
    fake_detail_results,
    use_provider,
)

from flight_search import cli, fli_api, store
from flight_search.config import EUROPE

GOLDEN_DIR = Path(__file__).parent / "golden"

# Origins FRA and STR; Barcelona (BCN, GRO) and Rome (FCO, CIA) are
# metros with two airports each, so open jaws occur; TLV lies outside the
# region europe and must never show up.
AIRPORTS = (
    airport("BCN", "ES", "EU", municipality="Barcelona", lat=41.30, lon=2.08),
    airport("CIA", "IT", "EU", municipality="Rome", lat=41.80, lon=12.59),
    airport("FCO", "IT", "EU", municipality="Rome", lat=41.80, lon=12.25),
    airport("FRA", "DE", "EU", municipality="Frankfurt", lat=50.03, lon=8.56),
    airport("GRO", "ES", "EU", municipality="Girona", lat=41.90, lon=2.76),
    airport("LIS", "PT", "EU", municipality="Lisbon", lat=38.77, lon=-9.13),
    airport("PMI", "ES", "EU", municipality="Palma", lat=39.55, lon=2.73),
    airport("STR", "DE", "EU", municipality="Stuttgart", lat=48.69, lon=9.22),
    airport("TLV", "IL", "AS", municipality="Tel Aviv", lat=32.01, lon=34.89),
)
# The real snapshot knows every country of europe; else each run would warn
# about the missing ones (ADR 0016). One small airport per country, outside
# every selection here, stands in for them.
KNOWN_COUNTRIES = tuple(
    airport(f"X{country}", country, type="small_airport")
    for country in sorted(EUROPE.countries)
)


def load_golden_airports(include_small=False):
    """The stand-in for ``cli.load_airports``: AIRPORTS and KNOWN_COUNTRIES."""
    return AIRPORTS + KNOWN_COUNTRIES


# Fridays 5, 12 and 19 March 2027 to the Sundays after them; "today" is fixed
# well before, so the start date is never in the past.
TODAY = date(2027, 1, 15)
BASE_ARGS = (
    "roundtrip",
    "--origin",
    "FRA,STR",
    "--start",
    "2027-03-05",
    "--end",
    "2027-03-21",
    "--depart-after",
    "15",
    "--top",
    "6",
)
# The destination of the calls that name none of their own.
REGION_ARGS = ("--region", "europe")


class FrozenDate(date):
    @classmethod
    def today(cls):
        return TODAY


# The moment of every fetch and of every age check of a golden run, on the
# frozen "today"; the JSON output dates each price with it.
FIXED_NOW = datetime(2027, 1, 15, 9, 0, tzinfo=UTC)


def freeze_clock(monkeypatch) -> None:
    """Fix the clock of the store and of the stale mark at ``FIXED_NOW``."""
    monkeypatch.setattr(store, "now_utc", lambda: FIXED_NOW)


@pytest.fixture
def offline(monkeypatch, tmp_path):
    use_provider(monkeypatch, fake_detail_results)
    monkeypatch.setattr(cli, "load_airports", load_golden_airports)
    # cli looks today up as ``date.today()`` on its module-level ``date``.
    monkeypatch.setattr(cli, "date", FrozenDate)
    # A fixed, colourless, non-interactive console.
    monkeypatch.setenv("COLUMNS", "120")
    monkeypatch.setenv("LINES", "40")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")
    for name in ("FORCE_COLOR", "TTY_COMPATIBLE", "TTY_INTERACTIVE", "CLICOLOR_FORCE"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "cache"


CASES = {
    "text": REGION_ARGS,
    "json": (*REGION_ARGS, "--format", "json"),
    "best_per_city": (*REGION_ARGS, "--best-per-city"),
    "compare_roundtrip": (*REGION_ARGS, "--compare-roundtrip"),
    "dry_run": (*REGION_ARGS, "--dry-run"),
    "no_cache": (*REGION_ARGS, "--no-cache"),
    "no_destinations": ("--countries", "ZZ"),
    # An unknown --dest code warns on stderr, the known one is searched.
    "dest_warning": ("--dest", "PMI,ZZZ"),
    # Batches of two sorted codes: (BCN, CIA), (FCO, GRO), (LIS, PMI); the fake
    # fails only the outbound LIS/PMI batch of 12 March, 1 of 18 requests.
    "discovery_failures": (*REGION_ARGS, "--batch-size", "2"),
    "no_candidates": REGION_ARGS,
}
EXPECTED_EXIT = {"dry_run": 0, "no_destinations": 2, "no_candidates": 1}
FAKES = {
    "discovery_failures": failing_batch_detail_results,
    "no_candidates": empty_detail_results,
}


def _check_golden(filename: str, out: str) -> None:
    path = GOLDEN_DIR / filename
    if os.environ.get("GOLDEN_UPDATE") == "1":
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(out, encoding="utf-8")
    assert path.exists(), f"missing golden file {path}; record with GOLDEN_UPDATE=1"
    assert out == path.read_text(encoding="utf-8")


@pytest.mark.parametrize("case", sorted(CASES))
def test_roundtrip_output_matches_golden(case, offline, capsys, monkeypatch):
    freeze_clock(monkeypatch)
    if case in FAKES:
        use_provider(monkeypatch, FAKES[case])
    code = cli.main([*BASE_ARGS, "--cache-dir", str(offline), *CASES[case]])
    captured = capsys.readouterr()
    assert code == EXPECTED_EXIT.get(case, 0)
    if case == "no_destinations":
        assert "No destination airports selected." in captured.err
    _check_golden(f"{case}.txt", captured.out)
    _check_golden(f"{case}.stderr.txt", captured.err)


# The outbound fetches of Friday 19 March are moved back by 25 hours, beyond
# the default stale_after of 24 hours; every other fetch stays fresh.
STALE_DAY = "2027-03-19"
STALE_FETCH = FIXED_NOW - timedelta(hours=25)


def _warm_cache(offline, capsys) -> list[str]:
    args = [*BASE_ARGS, *REGION_ARGS, "--cache-dir", str(offline)]
    assert cli.main([*args, "--format", "json", "--quiet"]) == 0
    capsys.readouterr()
    return args


def test_a_stale_price_is_marked_in_the_table_and_dated_in_the_json(
    offline, capsys, monkeypatch
):
    freeze_clock(monkeypatch)
    args = _warm_cache(offline, capsys)
    age(
        offline,
        "direction = 'out' AND day = ?",
        (STALE_DAY,),
        by=timedelta(hours=25),
    )

    assert cli.main(args) == 0
    captured = capsys.readouterr()
    _check_golden("stale.txt", captured.out)
    _check_golden("stale.stderr.txt", captured.err)

    assert cli.main([*args, "--format", "json", "--quiet"]) == 0
    results = json.loads(capsys.readouterr().out)["results"]
    assert {result["depart_date"] for result in results} >= {STALE_DAY, "2027-03-05"}
    for result in results:
        outbound = datetime.fromisoformat(result["outbound"]["fetched_at"])
        inbound = datetime.fromisoformat(result["return"]["fetched_at"])
        expected = STALE_FETCH if result["depart_date"] == STALE_DAY else FIXED_NOW
        assert outbound == expected
        assert inbound == FIXED_NOW
        assert datetime.fromisoformat(result["fetched_at"]) == min(outbound, inbound)


def test_stale_after_moves_the_age_from_which_the_table_marks_a_price(
    offline, capsys, monkeypatch
):
    freeze_clock(monkeypatch)
    args = _warm_cache(offline, capsys)
    age(offline, by=timedelta(hours=2))

    def table(*extra) -> str:
        assert cli.main([*args, "--quiet", *extra]) == 0
        return capsys.readouterr().out

    default = table()
    assert table("--stale-after", "48h") == default
    assert table("--stale-after", "1h") != default


def test_discovery_abort_reports_the_causes(offline, capsys, monkeypatch):
    def fail(origins, destinations, day, *args):
        if list(destinations) == ["GRO"]:
            raise fli_api.ProviderError(
                "Search page carried no ds:1 payload",
                status_code=None,
                kind="SearchParseError",
            )
        raise fli_api.ProviderError(
            "Rate limited", status_code=429, kind="SearchHTTPError"
        )

    monkeypatch.setattr(fli_api, "fetch_leg", fail)
    code = cli.main(
        [
            *BASE_ARGS,
            *REGION_ARGS,
            "--cache-dir",
            str(offline),
            "--batch-size",
            "1",
            "--concurrency",
            "1",
            "--format",
            "json",
            "--quiet",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "8 of 8 processed discovery batches failed" in captured.err
    assert "HTTP 429: 7" in captured.err
    assert "SearchParseError: 1" in captured.err
    assert "out 2027-03-05 GRO" in captured.err
    assert "Search page carried no ds:1 payload" in captured.err


def test_debug_logs_discovery_requests_and_cache_hits_to_stderr(offline, capsys):
    args = [
        *BASE_ARGS,
        *REGION_ARGS,
        "--cache-dir",
        str(offline),
        "--format",
        "json",
        "--quiet",
    ]
    assert cli.main(args) == 0
    first = capsys.readouterr()
    assert first.err == ""

    assert cli.main([*args, "--debug"]) == 0
    second = capsys.readouterr()
    assert '"results"' in second.out
    assert "| Outbound 2027-03-05" not in second.out
    assert re.search(
        r"Discovery.* \| Outbound 2027-03-05 .* · cache in \d+ ms", second.err
    )
    assert re.search(r"options: \d+ → \d+ \(time\) → \d+ \(airline\)", second.err)

    assert cli.main([*args, "--no-cache", "--debug"]) == 0
    third = capsys.readouterr()
    assert re.search(
        r"Discovery.* \| Outbound 2027-03-05 .* · Google in \d+ ms", third.err
    )


def test_debug_logs_and_interactive_progress_use_separate_lines(
    offline, capsys, monkeypatch
):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    terminal = Terminal()
    monkeypatch.setattr(sys, "stderr", terminal)
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("NO_COLOR")

    assert (
        cli.main(
            [
                *BASE_ARGS,
                *REGION_ARGS,
                "--cache-dir",
                str(offline),
                "--format",
                "json",
                "--debug",
                "--concurrency",
                "1",
            ]
        )
        == 0
    )

    assert json.loads(capsys.readouterr().out)["results"]
    raw = terminal.getvalue()
    assert "\x1b[2K" in raw
    assert "Pricing destinations" in raw
    plain = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", raw)
    debug_lines = [line for line in plain.splitlines() if " DEBUG " in line]
    assert any(re.search(r"Discovery +\| Starting", line) for line in debug_lines)
    assert all(re.match(r"\d{4}-\d{2}-\d{2} ", line) for line in debug_lines)


def test_debug_logs_confirmation_roundtrip_and_upstream_to_stderr(
    offline, capsys, monkeypatch
):
    def log_detail_results(*args, **kwargs):
        logging.getLogger("fli.search._tfs").debug("fli debug marker")
        return fake_detail_results(*args, **kwargs)

    use_provider(monkeypatch, log_detail_results)
    args = [
        *BASE_ARGS,
        *REGION_ARGS,
        "--cache-dir",
        str(offline),
        "--format",
        "json",
        "--quiet",
        "--debug",
        "--compare-roundtrip",
    ]

    assert cli.main(args) == 0
    cold = capsys.readouterr()
    assert json.loads(cold.out)["results"]
    assert re.search(r"Transport.* \| fli debug marker", cold.err)
    assert re.search(r"Search +\| Finished", cold.err)
    assert re.search(r"Confirmation +\| .* · Google in \d+ ms", cold.err)
    assert re.search(r"Round-trip +\| .* · Google in \d+ ms", cold.err)

    unexpected_request = Mock(side_effect=AssertionError("unexpected upstream request"))
    use_provider(monkeypatch, unexpected_request)
    assert cli.main(args) == 0
    warm = capsys.readouterr()
    unexpected_request.assert_not_called()
    assert json.loads(warm.out)["results"]
    assert re.search(r"Search +\| Finished", warm.err)
    assert re.search(r"Confirmation +\| .* · cache in \d+ ms", warm.err)
    assert re.search(r"Round-trip +\| .* · cache in \d+ ms", warm.err)


def _interrupt(*args, **kwargs):
    raise KeyboardInterrupt


@pytest.mark.parametrize(
    "step",
    [
        pytest.param("run_search", id="discovery"),
        pytest.param("add_roundtrip_comparison", id="round-trip comparison"),
    ],
)
def test_roundtrip_ctrl_c_prints_cancelled_and_exits_130(
    offline, capsys, monkeypatch, step
):
    """Ctrl-C during the search or the round-trip pricing ends the run cleanly."""
    monkeypatch.setattr(cli, step, _interrupt)

    try:
        code = cli.main(
            [
                *BASE_ARGS,
                *REGION_ARGS,
                "--cache-dir",
                str(offline),
                "--compare-roundtrip",
            ]
        )
    except KeyboardInterrupt:
        code = "KeyboardInterrupt escaped cli.main"

    assert code == 130
    assert "Cancelled." in capsys.readouterr().err


def test_too_many_date_pairs_exit_2_without_expanding_them(
    offline, capsys, monkeypatch
):
    from flight_search import roundtrip

    def unexpected_expansion(*args, **kwargs):
        pytest.fail("CLI expanded date pairs before the pair limit check")

    monkeypatch.setattr(roundtrip, "expand_date_pairs", unexpected_expansion)
    code = cli.main(
        [
            "roundtrip",
            "--origin",
            "FRA",
            *REGION_ARGS,
            "--start",
            "2027-03-05",
            "--end",
            "2035-03-05",
            "--depart-days",
            "mon,tue,wed,thu,fri,sat,sun",
            "--return-days",
            "mon,tue,wed,thu,fri,sat,sun",
            "--min-nights",
            "0",
            "--max-nights",
            "3000",
            "--max-requests",
            "100000000",
            "--cache-dir",
            str(offline),
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "exceed the limit" in (captured.out + captured.err)
    assert "date pairs" in (captured.out + captured.err).lower()


@pytest.mark.parametrize("command", ["roundtrip", "oneway"])
def test_cli_enforces_max_requests_before_fetching(
    command, offline, capsys, monkeypatch
):
    fetch = Mock(side_effect=AssertionError("Over-budget CLI run must not fetch"))
    use_provider(monkeypatch, fetch)
    _, *shared_args = BASE_ARGS

    code = cli.main(
        [
            command,
            *shared_args,
            "--region",
            "europe",
            "--max-requests",
            "1",
            "--cache-dir",
            str(offline),
        ]
    )

    assert code == 2
    assert re.fullmatch(
        r"Error: this run needs ~[0-9]+ requests, above --max-requests 1\. "
        r"Narrow the destinations or the dates, or raise the limit\.\n",
        capsys.readouterr().err,
    )
    fetch.assert_not_called()


def _roundtrip_estimate(cache_dir, capsys) -> tuple[int, str]:
    _, *shared_args = BASE_ARGS
    assert (
        cli.main(
            [
                "roundtrip",
                *shared_args,
                *REGION_ARGS,
                "--cache-dir",
                str(cache_dir),
                "--dry-run",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    found = re.search(r"~(\d+) requests", out)
    assert found, out
    return int(found.group(1)), out


def test_cli_budget_counts_only_the_requests_the_cache_cannot_answer(
    offline, capsys, tmp_path
):
    """A warm cache lets a run pass a --max-requests its cold estimate exceeds.

    Like the browser, the CLI checks the discovery requests not fresh in the
    cache; the confirmations stay an upper bound. --no-cache and a cold cache
    keep the full estimate and exit 2. A warm header names the planned count.
    """
    _, *shared_args = BASE_ARGS
    cold, cold_out = _roundtrip_estimate(offline, capsys)
    assert "planned" not in cold_out
    assert (
        cli.main(["roundtrip", *shared_args, *REGION_ARGS, "--cache-dir", str(offline)])
        == 0
    )
    capsys.readouterr()
    warm, warm_out = _roundtrip_estimate(offline, capsys)
    assert warm < cold
    assert f"~{warm} requests, {cold} planned, the rest cached (" in warm_out
    limit = ("--max-requests", str(cold - 1))

    def run(cache_dir, *extra):
        code = cli.main(
            [
                "roundtrip",
                *shared_args,
                *REGION_ARGS,
                "--cache-dir",
                str(cache_dir),
                *limit,
                *extra,
            ]
        )
        return code, capsys.readouterr().err

    assert run(offline)[0] == 0
    code, err = run(offline, "--no-cache")
    assert code == 2
    assert f"~{cold} requests" in err
    code, err = run(tmp_path / "cold")
    assert code == 2
    assert f"~{cold} requests" in err


def _tighten_budget_after_the_search(monkeypatch):
    # The --max-requests pre-check estimates only discovery and confirmation, so
    # the budget is tightened after the search: one comparison search (two
    # requests) fits.
    search = cli.run_search

    def search_then_tighten(request, *, budget, **kwargs):
        result = search(request, budget=budget, **kwargs)
        budget.limit = budget.used + 2
        return result

    monkeypatch.setattr(cli, "run_search", search_then_tighten)


def _fail_the_second_comparison(monkeypatch):
    price = fli_api.roundtrip_price
    calls = []

    def price_then_fail(*args, **kwargs):
        calls.append(args)
        if len(calls) > 1:
            raise fli_api.ProviderError(
                "Too Many Requests [429]", status_code=429, kind="HTTPError"
            )
        return price(*args, **kwargs)

    monkeypatch.setattr(fli_api, "roundtrip_price", price_then_fail)


@pytest.mark.parametrize(
    ("fail", "warning"),
    [
        (
            _tighten_budget_after_the_search,
            "Request budget reached; round-trip comparison incomplete.",
        ),
        (
            _fail_the_second_comparison,
            (
                "Round-trip comparison failed: Too Many Requests [429]; "
                "prices incomplete."
            ),
        ),
    ],
    ids=["budget", "provider-error"],
)
def test_roundtrip_comparison_that_cannot_complete_ends_with_a_warning(
    offline, capsys, monkeypatch, fail, warning
):
    """The confirmed results still print; prices obtained before the end stay."""
    fail(monkeypatch)

    code = cli.main(
        [*BASE_ARGS, *REGION_ARGS, "--cache-dir", str(offline), "--compare-roundtrip"]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert warning in captured.err
    assert re.search(r"vs RT [+−]€\d+", captured.out)
    assert "vs RT n/a" in captured.out
