"""Airports named by code are used even when small, on the shipped data.

The selection receives the airport list including small airports; only codes
reach a small airport without ``include_small`` (the pool rules are in
``test_destinations``).
"""

from __future__ import annotations

from flight_search import cli
from flight_search.airports import load_airports
from flight_search.roundtrip import resolve_roundtrip_destinations


def _roundtrip_args(*extra):
    return cli._build_parser().parse_args(  # noqa: SLF001 - runs private cli steps
        [
            "roundtrip",
            "--start",
            "2026-12-04",
            "--end",
            "2026-12-20",
            *extra,
        ]
    )


def _search(*extra):
    query = cli._roundtrip_query(_roundtrip_args(*extra))  # noqa: SLF001 - runs private cli steps
    selection = resolve_roundtrip_destinations(
        query.origins,
        query.destination,
        center=query.center,
        airport_loader=load_airports,
        warn_unknown_origins=True,
    )
    return selection.destinations, selection.warnings


def test_roundtrip_dest_selects_naxos_without_include_small():
    destinations, warnings = _search("--origin", "FRA", "--dest", "JNX")
    assert [a.iata for a in destinations] == ["JNX"]
    assert not any("JNX" in w for w in warnings)


def test_roundtrip_countries_without_include_small_contain_no_small_airport():
    # Guard: without --include-small a country selection has no small airport.
    types = {a.iata: a.type for a in load_airports(include_small=True)}
    destinations, _ = _search("--origin", "FRA", "--countries", "GR")
    assert destinations
    assert all(types[a.iata] != "small_airport" for a in destinations)


def test_roundtrip_small_origin_airport_raises_no_unknown_code_warning():
    _, warnings = _search("--origin", "JNX", "--dest", "ATH")
    assert not any("JNX" in w for w in warnings)


def test_airports_command_lists_a_small_airport_given_by_dest(capsys):
    args = cli._build_parser().parse_args(["airports", "--dest", "JNX"])  # noqa: SLF001 - runs private cli steps
    assert cli._run_airports(args) == 0  # noqa: SLF001 - runs private cli steps
    out = capsys.readouterr().out
    assert "JNX" in out.split()
    assert "1 airports" in out
