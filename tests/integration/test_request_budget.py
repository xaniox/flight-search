"""How many requests a search sends: its estimate, its limit and its early end.

Google throttles too many requests (ADR 0005), so a run says before it starts
what it will send, sends no more than ``--max-requests`` allows and stops when
requests fail in a row or the user presses Ctrl-C. Each rule holds for round
trip and one-way; every test counts the requests at a fake provider.
"""

from __future__ import annotations

import re
import threading
from datetime import timedelta

import pytest
from airport_factory import airport
from cli_runs import (
    BASE_ARGS,
    ONEWAY_ARGS,
    REGION_ARGS,
    json_run,
    run_quiet,
    write_config,
)
from fake_flights import fake_detail_results
from gated_pool import Gate
from search_inputs import next_friday
from web_client import finished_search, web_client

from flight_search import cli, discover, oneway
from flight_search.transport import ProviderError

BOTH_MODES = pytest.mark.parametrize(
    "base", [BASE_ARGS, ONEWAY_ARGS], ids=["roundtrip", "oneway"]
)


def dry_run(cache_dir, capsys, *args, base) -> tuple[int, str]:
    """The estimate ``--dry-run`` prints, and all it prints."""
    capsys.readouterr()
    assert run_quiet(cache_dir, *args, "--dry-run", base=base) == 0
    out = capsys.readouterr().out
    found = re.search(r"~(\d+) requests", out)
    assert found, out
    return int(found[1]), out


# --- The size of a request ---------------------------------------------------

EIGHT_ORIGINS = ("BER", "CGN", "DUS", "FRA", "HAM", "LHR", "MUC", "STR")


@pytest.mark.parametrize(
    ("base", "origins", "most"),
    [
        (BASE_ARGS, EIGHT_ORIGINS[:2], 10),
        (BASE_ARGS, EIGHT_ORIGINS, 6),
        (ONEWAY_ARGS, EIGHT_ORIGINS[:2], 10),
        (ONEWAY_ARGS, ("AMS", "ATH", *EIGHT_ORIGINS), 4),
    ],
    ids=["roundtrip-2", "roundtrip-8", "oneway-2", "oneway-10"],
)
def test_every_request_holds_all_origins_and_at_most_ten_of_fourteen_airports(
    cache_dir, transport, monkeypatch, base, origins, most
):
    """Google answers at most 10 destinations and 14 airports per request, out
    and back alike (ADR 0018)."""
    greek = tuple(airport(f"Z{a}{b}", "GR") for a in "ABC" for b in "ABCDEFGHIJ")
    monkeypatch.setattr(cli, "load_airports", lambda: greek)
    selection = ("--countries", "GR", "--origin", ",".join(reversed(origins)))

    code = run_quiet(cache_dir, *selection, "--max-requests", "1000", base=base)

    assert code == 0
    asked = []
    for start, end, _ in transport.calls:
        assert origins in (start, end)
        asked.append(end if start == origins else start)
    assert max(len(codes) for codes in asked) == most
    assert {code for codes in asked for code in codes} == {a.iata for a in greek}


# --- The estimate ------------------------------------------------------------


@pytest.mark.parametrize(
    ("base", "first", "whole", "requests"),
    [
        # Three days; the whole adds Lisbon to a batch that is cached by then.
        (
            ONEWAY_ARGS,
            ("--countries", "ES"),
            ("--countries", "ES", "--add-dest", "LIS"),
            (3, 3),
        ),
        # Here the batch still lacks Girona and Palma.
        (ONEWAY_ARGS, ("--dest", "BCN"), ("--countries", "ES"), (3, 3)),
        # Three days out and three back.
        (BASE_ARGS, ("--dest", "PMI"), ("--dest", "PMI,LIS,BCN"), (6, 12)),
    ],
    ids=["oneway-batch", "oneway-rest-of-a-batch", "roundtrip"],
)
def test_a_run_sends_what_its_estimate_says_and_nothing_once_all_is_cached(
    cache_dir, capsys, transport, base, first, whole, requests
):
    """The estimate counts only what the cache cannot answer."""
    for args, expected in zip((first, whole, whole), (*requests, 0), strict=True):
        transport.calls.clear()
        estimate, text = dry_run(cache_dir, capsys, *args, base=base)
        assert transport.calls == []
        # The plan is named only where the cache answers a part of it.
        assert args is whole or "planned" not in text

        payload = json_run(cache_dir, capsys, *args, base=base)

        assert len(transport.calls) == estimate == expected
        assert payload["stats"]["requests"] == expected


@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
def test_the_browser_warns_above_the_limit_runs_in_full_and_then_estimates_less(
    tmp_path, transport, mode
):
    """``max_requests`` only warns in the browser (docs/behaviour.md). What
    stays in a round trip's estimate are its confirmations, an upper bound."""
    client = web_client(
        cache_dir=tmp_path, query={"max_requests": 3, "max_candidates": 1}
    )
    fields = {"mode": mode, "end": (next_friday() + timedelta(days=9)).isoformat()}

    def estimate():
        sent = len(transport.calls)
        answer = client.post("/api/estimate", json=fields).get_json()
        assert len(transport.calls) == sent
        return answer["requests"], answer["over_limit"]

    planned, over_limit = estimate()
    assert planned > 3
    assert over_limit is True

    finished_search(client, **fields)

    assert len(transport.calls) == planned
    assert estimate() == (2 if mode == "roundtrip" else 0, False)


# --- The limit ---------------------------------------------------------------


@BOTH_MODES
def test_a_run_above_max_requests_ends_before_its_first_request(
    cache_dir, capsys, transport, tmp_path, base
):
    """Only what the cache cannot answer counts, so a warm run passes a limit
    that stops the same run with ``--no-cache`` or on an empty cache."""
    planned, text = dry_run(cache_dir, capsys, *REGION_ARGS, base=base)
    assert "planned" not in text
    assert run_quiet(cache_dir, *REGION_ARGS, base=base) == 0
    left, text = dry_run(cache_dir, capsys, *REGION_ARGS, base=base)
    assert left < planned
    assert f"~{left} requests, {planned} planned, the rest cached (" in text
    transport.calls.clear()
    limited = (*REGION_ARGS, "--max-requests", str(planned - 1))

    assert run_quiet(cache_dir, *limited, base=base) == 0
    capsys.readouterr()
    for directory, extra in ((cache_dir, ("--no-cache",)), (tmp_path / "empty", ())):
        assert run_quiet(directory, *limited, *extra, base=base) == 2
        assert capsys.readouterr().err == (
            f"Error: this run needs ~{planned} requests, above --max-requests "
            f"{planned - 1}. Narrow the destinations or the dates, or raise the "
            "limit.\n"
        )
    assert transport.calls == []


def test_the_limit_of_the_config_file_holds_until_the_option_replaces_it(
    cache_dir, capsys, transport, xdg_config_home
):
    write_config(xdg_config_home, "max_requests = 2\n")

    assert run_quiet(cache_dir, "--countries", "ES") == 2
    assert "--max-requests 2" in capsys.readouterr().err
    assert transport.calls == []

    assert run_quiet(cache_dir, "--countries", "ES", "--max-requests", "3") == 0
    assert len(transport.calls) == 3


def test_a_roundtrip_comparison_stops_at_max_requests(cache_dir, capsys, transport):
    """The comparison is not in the estimate, so the run starts and meets the
    limit during it; what was priced by then stays."""
    trip = ("--dest", "PMI", "--no-cache")
    estimate, _ = dry_run(cache_dir, capsys, *trip, base=BASE_ARGS)
    # One fare lookup costs two requests.
    limit = ("--max-requests", str(estimate + 2))

    code = run_quiet(cache_dir, *trip, "--compare-roundtrip", *limit, base=BASE_ARGS)

    captured = capsys.readouterr()
    assert code == 0
    assert "Request budget reached; round-trip comparison incomplete." in captured.err
    assert len(transport.calls) == estimate + 1
    assert f"{estimate + 2} requests" in captured.out
    assert re.search(r"vs RT [+−]€\d+", captured.out)
    assert "vs RT n/a" in captured.out


# --- The early end -----------------------------------------------------------


@pytest.mark.parametrize(
    ("base", "causes"),
    [
        (
            BASE_ARGS,
            (
                "8 of 8 processed discovery batches failed",
                "HTTP 429: 7, SearchParseError: 1",
                "2027-03-05 GRO",
                "Search page carried no ds:1 payload",
            ),
        ),
        (ONEWAY_ARGS, ("8 of 8 processed one-way requests failed", "2027-03-05 BCN")),
    ],
    ids=["roundtrip", "oneway"],
)
def test_eight_failures_in_a_row_end_the_run_with_their_causes(
    cache_dir, capsys, transport, base, causes
):
    """A throttled address must not send more."""

    def fail(origins, destinations, *_args):
        if tuple(destinations) == ("GRO",):
            raise ProviderError(
                "Search page carried no ds:1 payload",
                status_code=None,
                kind="SearchParseError",
            )
        raise ProviderError("Rate limited", status_code=429, kind="SearchHTTPError")

    transport.answer = fail
    one_by_one = ("--batch-size", "1", "--concurrency", "1", "--end", "2027-03-21")
    args = (*REGION_ARGS, *one_by_one, "--format", "json")

    code = run_quiet(cache_dir, *args, base=base)

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    for cause in (*causes, "Rate limited"):
        assert cause in captured.err
    assert len(transport.calls) == 8


@BOTH_MODES
def test_more_than_a_tenth_of_failures_after_twenty_requests_end_the_run(
    cache_dir, capsys, transport, base
):
    def answer(origins, destinations, *args, **kwargs):
        if "LIS" in (*origins, *destinations):
            raise RuntimeError("fake outage")
        return fake_detail_results(origins, destinations, *args, **kwargs)

    transport.answer = answer
    # Two airports a day: every second request fails.
    selection = ("--dest", "LIS,PMI", "--end", "2027-06-30", "--concurrency", "2")

    assert run_quiet(cache_dir, *selection, base=base) == 2

    assert re.search(r"\d+ of 2\d processed", capsys.readouterr().err)
    planned, _ = dry_run(cache_dir, capsys, *selection, "--no-cache", base=base)
    assert planned > 20


@pytest.mark.parametrize(
    ("base", "module"),
    [(BASE_ARGS, discover), (ONEWAY_ARGS, oneway)],
    ids=["roundtrip", "oneway"],
)
@pytest.mark.parametrize("moment", ["submitting", "waiting"])
def test_ctrl_c_drops_the_queued_requests(
    cache_dir, capsys, transport, monkeypatch, base, module, moment
):
    """The two requests on their way end, no queued one follows.

    Ctrl-C reaches the main thread while it queues the fourth request or while
    it waits for the first answer.
    """
    gate = Gate(interrupt_at=4 if moment == "submitting" else None, running=2)
    monkeypatch.setattr(module, "ThreadPoolExecutor", gate.pool())
    first = threading.Lock()

    def answer(*_args, **_kwargs):
        if moment == "waiting" and first.acquire(blocking=False):
            # The pool hands it on to the main thread, as Ctrl-C would.
            raise KeyboardInterrupt
        gate.hold()
        return []

    transport.answer = answer
    selection = ("--dest", "PMI,LIS,BCN", "--concurrency", "2")

    assert run_quiet(cache_dir, *selection, base=base) == 130

    assert "Cancelled." in capsys.readouterr().err
    # While waiting, the worker of the first answer may take one more.
    assert len(transport.calls) <= (2 if moment == "submitting" else 3)
