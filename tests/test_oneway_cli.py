"""The ``oneway`` command of the CLI.

Of the config file, the destination keys, ``airlines``, ``exclude_countries``,
``allow_codeshare``, ``max_requests``, the cache keys and the market keys apply;
the JSON keeps the envelope of ``roundtrip`` with
one-way hits; ``--top`` limits cities; ``--verbose`` shows further flights of the
shown cities.

Every test is offline: a recording fake stands behind
``fake_flights.use_provider``, the airports are fixed and "today" is frozen.
Approved output lies under ``tests/golden/oneway_*``; record it once with
``GOLDEN_UPDATE=1``.
"""

from __future__ import annotations

import _thread
import json
import re
import time
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from airport_factory import airport
from cache_db import age, fetch_count
from fake_flights import (
    empty_detail_results,
    fake_detail_results,
    flight_leg,
    flight_option,
    use_provider,
)
from test_cli_golden import AIRPORTS as ROUNDTRIP_AIRPORTS
from test_cli_golden import BASE_ARGS as ROUNDTRIP_BASE
from test_cli_golden import FrozenDate, _check_golden, freeze_clock

from flight_search import cli

# The airports of the round-trip goldens plus a small Spanish airport, which
# counts only with --include-small.
AIRPORTS = (
    *ROUNDTRIP_AIRPORTS,
    airport(
        "REU",
        "ES",
        "EU",
        municipality="Reus",
        lat=41.15,
        lon=1.17,
        type="small_airport",
    ),
)
SPAIN_AND_ITALY = {"BCN", "CIA", "FCO", "GRO", "PMI"}
FRI, SAT, SUN = date(2027, 3, 5), date(2027, 3, 6), date(2027, 3, 7)

# Friday to Sunday, so three departure days without --depart-days.
BASE = ("oneway", "--origin", "FRA,STR", "--start", "2027-03-05", "--end", "2027-03-07")


class Transport:
    """Records every provider search (``fake_flights.use_provider``) and answers it."""

    def __init__(self, answer=fake_detail_results):
        self.answer = answer
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...], date]] = []

    def __call__(
        self, origins, destinations, travel_date, restrictions, settings, **kw
    ):
        self.calls.append((tuple(origins), tuple(destinations), travel_date))
        return self.answer(
            origins, destinations, travel_date, restrictions, settings, **kw
        )

    @property
    def destinations(self) -> set[str]:
        return {code for _, codes, _ in self.calls for code in codes}

    @property
    def days(self) -> set[date]:
        return {day for _, _, day in self.calls}


@pytest.fixture
def transport(monkeypatch):
    recorder = Transport()
    use_provider(monkeypatch, recorder)
    return recorder


@pytest.fixture
def cache_dir(monkeypatch, tmp_path, transport):
    monkeypatch.setattr(cli, "load_airports", lambda include_small=False: AIRPORTS)
    monkeypatch.setattr(cli, "date", FrozenDate)
    monkeypatch.setenv("COLUMNS", "120")
    monkeypatch.setenv("LINES", "40")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")
    for name in ("FORCE_COLOR", "TTY_COMPATIBLE", "TTY_INTERACTIVE", "CLICOLOR_FORCE"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "cache"


def _run(cache_dir, *extra, base=BASE) -> int | str | None:
    try:
        return cli.main([*base, "--cache-dir", str(cache_dir), "--quiet", *extra])
    except SystemExit as exc:
        return exc.code


def _json(cache_dir, capsys, *extra) -> dict:
    assert _run(cache_dir, "--format", "json", *extra) == 0
    return json.loads(capsys.readouterr().out)


def _write_config(config_home, text: str) -> None:
    path = config_home / "flight-search" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# --- The command is called oneway --------------------------------------------


def test_oneway_is_a_command_of_the_cli(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["oneway", "--help"])

    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "usage: flight-search oneway" in out
    assert "--add-dest" in out


# --- Required inputs, weekdays, options --------------------------------------


def test_origin_is_required(cache_dir, capsys):
    code = _run(
        cache_dir,
        "--countries",
        "IT",
        base=("oneway", "--start", "2027-03-05", "--end", "2027-03-07"),
    )

    assert code == 2
    assert "--origin" in capsys.readouterr().err


def test_every_day_of_the_range_is_searched_without_depart_days(cache_dir, transport):
    assert _run(cache_dir, "--countries", "IT,ES") == 0

    assert transport.days == {FRI, SAT, SUN}


def test_depart_days_narrow_the_days(cache_dir, transport):
    assert _run(cache_dir, "--countries", "IT,ES", "--depart-days", "sat,sun") == 0

    assert transport.days == {SAT, SUN}


def test_a_one_day_range_searches_that_day(cache_dir, transport):
    base = ("oneway", "--origin", "FRA", "--start", "2027-03-06", "--end", "2027-03-06")
    assert _run(cache_dir, "--countries", "IT", base=base) == 0

    assert transport.days == {SAT}


@pytest.mark.parametrize(
    "option",
    [
        ("--return-days", "sun"),
        ("--min-nights", "1"),
        ("--max-nights", "3"),
        ("--return-depart-after", "10"),
        ("--return-arrive-before", "20"),
        ("--max-candidates", "5"),
        ("--per-city", "2"),
        ("--compare-roundtrip",),
    ],
)
def test_round_trip_options_are_not_offered(cache_dir, capsys, transport, option):
    code = _run(cache_dir, "--countries", "IT", *option)

    assert code == 2
    assert "unrecognized arguments" in capsys.readouterr().err
    assert transport.calls == []


def test_the_shared_options_are_accepted(cache_dir, capsys, tmp_path, transport):
    code = _run(
        cache_dir,
        "--countries",
        "IT,ES",
        "--exclude",
        "GRO",
        "--exclude-countries",
        "PT",
        "--include-small",
        "--depart-days",
        "fri,sat,sun",
        "--depart-after",
        "6",
        "--depart-before",
        "22:30",
        "--airlines",
        "LH,FR,VY",
        "--allow-codeshare",
        "--max-stops",
        "ANY",
        "--cabin",
        "ECONOMY",
        "--adults",
        "1",
        "--currency",
        "EUR",
        "--country",
        "DE",
        "--language",
        "de",
        "--top",
        "5",
        "--cache-ttl",
        "1h",
        "--no-cache",
        "--concurrency",
        "2",
        "--max-requests",
        "50",
        "--batch-size",
        "3",
        "--verbose",
        "--debug",
        "--dry-run",
    )

    assert code == 0, capsys.readouterr().err
    assert transport.calls == []


def test_json_keeps_the_envelope_of_roundtrip_with_one_way_hits(
    cache_dir, capsys, transport
):
    payload = _json(cache_dir, capsys, "--countries", "IT,ES")

    assert set(payload) == {
        "query",
        "windows",
        "stats",
        "count",
        "results",
        "best_per_city",
        "failed",
    }
    assert payload["query"]["origins"] == ["FRA", "STR"]
    assert payload["query"]["start"] == "2027-03-05"
    assert payload["query"]["end"] == "2027-03-07"
    assert payload["count"] == len(payload["results"])
    assert payload["stats"]["requests"] == len(transport.calls)
    assert payload["failed"] == []

    best = payload["best_per_city"]
    assert {hit["city"] for hit in best} == {"Barcelona", "Palma", "Rome"}
    assert [hit["total"] for hit in best] == sorted(hit["total"] for hit in best)
    for hit in payload["results"]:
        assert {
            "city",
            "country",
            "depart_date",
            "total",
            "currency",
            "outbound",
            "booking_url",
        } <= set(hit)
        assert {"segments", "layovers", "legs", "departure", "arrival"} <= set(
            hit["outbound"]
        )
        assert hit["outbound"]["legs"][0]["origin"] in {"FRA", "STR"}
        assert hit["booking_url"]


# The query keys only round trip has; every other key both modes share.
ROUNDTRIP_ONLY_QUERY = {"return_days", "min_nights", "max_nights", "roundtrip_airlines"}


@pytest.mark.parametrize(
    "selection",
    [
        ("--countries", "IT,ES", "--add-dest", "LIS"),
        (
            "--dest",
            "PMI",
        ),
    ],
    ids=["broad-and-added", "dest"],
)
def test_both_modes_write_the_shared_query_keys_alike(cache_dir, capsys, selection):
    """ADR 0007: an output field has the same name in both modes."""
    shared = ("--start", "2027-03-05", "--end", "2027-03-07", "--depart-days", "fri")
    queries = []
    for command in ("roundtrip", "oneway"):
        base = (command, "--origin", "FRA,STR", *shared)
        assert _run(cache_dir, "--format", "json", *selection, base=base) == 0
        queries.append(json.loads(capsys.readouterr().out)["query"])
    roundtrip, oneway = queries

    assert [
        (key, value)
        for key, value in roundtrip.items()
        if key not in ROUNDTRIP_ONLY_QUERY
    ] == list(oneway.items())


@pytest.mark.parametrize(
    ("config", "selection", "regions"),
    [
        ("", ("--countries", "IL"), None),
        (
            '[regions.levant]\ncountries = ["IL", "LB", "JO"]\n',
            ("--region", "europe,levant", "--countries", "IL"),
            ["europe", "levant"],
        ),
        ("", ("--dest", "TLV"), None),
        ('region = "iberia"\n[regions.iberia]\ncountries = ["ES"]\n', (), ["iberia"]),
    ],
    ids=["countries", "regions-and-countries", "dest", "config-region"],
)
def test_roundtrip_json_names_the_chosen_regions(
    cache_dir, capsys, xdg_config_home, config, selection, regions
):
    """The chosen regions, in their order, or null without a region."""
    _write_config(xdg_config_home, config)
    base = ("roundtrip", "--origin", "FRA,STR", "--start", "2027-03-05")
    shared = ("--end", "2027-03-07", "--depart-days", "fri", "--format", "json")

    assert _run(cache_dir, *shared, *selection, base=base) == 0

    assert json.loads(capsys.readouterr().out)["query"]["regions"] == regions


def test_json_lists_every_flight_of_the_shown_cities(cache_dir, capsys):
    payload = _json(cache_dir, capsys, "--countries", "IT,ES")

    cities = {hit["city"] for hit in payload["best_per_city"]}
    assert {hit["city"] for hit in payload["results"]} == cities
    assert len(payload["results"]) > len(cities)
    for best in payload["best_per_city"]:
        prices = [h["total"] for h in payload["results"] if h["city"] == best["city"]]
        assert best["total"] == min(prices)


def test_output_writes_the_json_payload(cache_dir, capsys, tmp_path):
    target = tmp_path / "out" / "oneway.json"

    assert _run(cache_dir, "--countries", "IT,ES", "--output", str(target)) == 0

    written = json.loads(target.read_text(encoding="utf-8"))
    assert written["query"]["origins"] == ["FRA", "STR"]
    assert {hit["city"] for hit in written["best_per_city"]} == {
        "Barcelona",
        "Palma",
        "Rome",
    }
    assert f"Wrote {target}" in capsys.readouterr().err


# Roundtrip shares the --output writer and its exit 2.
@pytest.mark.parametrize("base", [BASE, ROUNDTRIP_BASE], ids=["oneway", "roundtrip"])
def test_output_below_a_regular_file_reports_an_error(
    cache_dir, capsys, tmp_path, base
):
    parent = tmp_path / "file"
    parent.write_text("existing data", encoding="utf-8")
    target = parent / "oneway.json"

    assert _run(cache_dir, "--dest", "PMI", "--output", str(target), base=base) == 2

    err = capsys.readouterr().err
    assert "--output" in err
    assert str(target) in err
    assert parent.read_text(encoding="utf-8") == "existing data"


ROUNDTRIP = ("roundtrip", *BASE[1:])


INVALID_DURATIONS = [
    *(("--cache-ttl", value) for value in ("1e100h", "bogus", "-1h", "800000d")),
    # Only a positive age marks prices; 0, off and none turn nothing off.
    *(("--stale-after", value) for value in ("bogus", "0", "off", "none")),
]


# Every value on the run of oneway; one value per option on each other command
# and mode, since each command parses both options at its own call site.
@pytest.mark.parametrize(
    ("command", "mode", "option", "value"),
    [
        *(("oneway", "run", option, value) for option, value in INVALID_DURATIONS),
        *(
            (command, mode, option, "bogus")
            for option in ("--cache-ttl", "--stale-after")
            for command, mode in (
                ("oneway", "dry-run"),
                ("roundtrip", "run"),
                ("roundtrip", "dry-run"),
            )
        ),
    ],
)
def test_an_invalid_duration_reports_an_error(
    cache_dir, capsys, transport, command, mode, option, value
):
    base = {"oneway": BASE, "roundtrip": ROUNDTRIP}[command]
    dry_run = ("--dry-run",) if mode == "dry-run" else ()
    code = _run(cache_dir, "--dest", "PMI", f"{option}={value}", *dry_run, base=base)

    assert code == 2
    err = capsys.readouterr().err
    assert f"Error: {option} '{value}'" in err
    assert transport.calls == []


@pytest.mark.parametrize(
    ("base", "extra", "aged_day"),
    [
        (BASE, ("--countries", "IT", "--verbose"), SAT),
        (ROUNDTRIP, ("--countries", "IT"), None),
    ],
    ids=["oneway-verbose", "roundtrip"],
)
@pytest.mark.parametrize("stale_after", ["1h", "48h"])
def test_a_price_older_than_stale_after_is_marked(
    cache_dir, capsys, base, extra, aged_day, stale_after
):
    """The fetches of ``aged_day``, or all of them for None, lie two hours back.
    Each result's head line, in one-way ``--verbose`` also each further flight
    of a city, ends with the mark exactly when its own flights include an aged
    one and ``--stale-after`` is shorter. The round trip's mixed table is the
    golden ``stale.txt``."""
    assert _run(cache_dir, *extra, base=base) == 0
    capsys.readouterr()
    if aged_day is None:
        age(cache_dir, by=timedelta(hours=2))
    else:
        age(cache_dir, "day = ?", (aged_day.isoformat(),), by=timedelta(hours=2))

    assert _run(cache_dir, *extra, f"--stale-after={stale_after}", base=base) == 0

    # Each price line with the flight rows below it, up to the next price line.
    blocks: list[tuple[str, list[str]]] = []
    for line in capsys.readouterr().out.splitlines():
        if re.match(r"\s*(\d+\s+)?€\d", line):
            blocks.append((line, []))
        elif blocks:
            blocks[-1][1].append(line)
    assert len(blocks) > 1
    shown_day = aged_day and f"{aged_day:%a %d.%m.}"
    expected = [
        stale_after == "1h"
        and (shown_day is None or any(shown_day in row for row in rows))
        for _, rows in blocks
    ]
    assert [line.endswith(" · stale price") for line, _ in blocks] == expected
    mixed = stale_after == "1h" and aged_day is not None
    assert set(expected) == ({True, False} if mixed else {stale_after == "1h"})


def test_the_cheapest_flight_of_each_city_is_shown_with_local_times(cache_dir, capsys):
    assert _run(cache_dir, "--countries", "IT,ES") == 0

    out = capsys.readouterr().out
    for city in ("Barcelona (ES)", "Palma (ES)", "Rome (IT)"):
        assert out.count(city) == 1
    # The fake's cheap outbound leaves at 07:10 local time, the dearer at 18:40.
    assert "07:10" in out
    assert "18:40" not in out


def test_best_per_city_explicitly_requests_the_default_summary(cache_dir, capsys):
    args = ("--countries", "IT,ES", "--no-cache")
    assert _run(cache_dir, *args) == 0
    default_output = capsys.readouterr().out

    assert _run(cache_dir, *args, "--best-per-city") == 0

    assert capsys.readouterr().out == default_output


# --- Budget and dry run like roundtrip (max_requests) ------------------------


def test_cold_cache_sends_the_estimate_and_warm_cache_none(
    cache_dir, capsys, transport
):
    # 3 days × (1 batch of BCN, CIA, FCO, GRO + PMI alone + LIS alone) = 9.
    args = ("--countries", "IT,ES", "--add-dest", "PMI,LIS")
    assert _run(cache_dir, *args, "--dry-run") == 0
    assert "~9 requests" in capsys.readouterr().out
    assert transport.calls == []

    payload = _json(cache_dir, capsys, *args)
    assert len(transport.calls) == 9
    assert payload["stats"]["requests"] == 9

    transport.calls.clear()
    payload = _json(cache_dir, capsys, *args)
    assert transport.calls == []
    assert payload["stats"]["requests"] == 0
    assert payload["stats"]["cache_hits"] == 9


def test_budget_above_max_requests_aborts_before_any_request(
    cache_dir, capsys, transport
):
    code = _run(cache_dir, "--countries", "IT,ES", "--max-requests", "2")

    assert code == 2
    err = capsys.readouterr().err
    assert "~3 requests" in err
    assert "--max-requests 2" in err
    assert transport.calls == []


def test_dry_run_shows_the_plan_and_sends_nothing(cache_dir, capsys, transport):
    assert _run(cache_dir, "--countries", "IT,ES", "--dry-run") == 0

    captured = capsys.readouterr()
    assert "Dry run" in captured.err
    assert "5 destination airports in 3 cities" in captured.out
    assert transport.calls == []


def test_json_dry_run_reports_estimated_requests_without_transport(
    cache_dir, capsys, transport
):
    payload = _json(
        cache_dir, capsys, "--countries", "IT,ES", "--add-dest", "PMI,LIS", "--dry-run"
    )

    # Three days, each with one batch and two individual airports.
    assert payload["estimated_requests"] == 9
    assert transport.calls == []


def test_failed_requests_are_reported_and_the_rest_shown(
    cache_dir, capsys, monkeypatch, transport
):
    def answer(origins, destinations, travel_date, *args, **kw):
        if travel_date == SAT:
            raise RuntimeError("fake outage")
        return fake_detail_results(origins, destinations, travel_date, *args, **kw)

    transport.answer = answer
    payload = _json(cache_dir, capsys, "--countries", "IT,ES", "--no-cache")

    assert len(payload["failed"]) == 1
    assert "fake outage" in payload["failed"][0]
    assert {hit["depart_date"] for hit in payload["results"]} == {
        FRI.isoformat(),
        SUN.isoformat(),
    }

    assert _run(cache_dir, "--countries", "IT,ES", "--no-cache") == 0
    err = capsys.readouterr().err
    assert "warning" in err
    assert "fake outage" in err


def test_no_flight_found_exits_1(cache_dir, capsys, transport):
    transport.answer = empty_detail_results

    assert _run(cache_dir, "--countries", "IT,ES") == 1
    assert "No one-way flights" in capsys.readouterr().err


def test_more_than_ten_origins_abort(cache_dir, capsys, transport):
    origins = "FRA,STR,MUC,BER,HAM,CGN,DUS,NUE,LEJ,HAJ,BRE"
    base = (
        "oneway",
        "--origin",
        origins,
        "--start",
        "2027-03-05",
        "--end",
        "2027-03-07",
    )

    assert _run(cache_dir, "--countries", "IT", base=base) == 2
    assert (
        "At most 10 origin airports can be searched at once." in capsys.readouterr().err
    )
    assert transport.calls == []


# --- --add-dest unites, --dest is exclusive ----------------------------------


def test_add_dest_unites_airports_with_countries_and_fetches_them_alone(
    cache_dir, transport
):
    assert _run(cache_dir, "--countries", "IT", "--add-dest", "LIS,PMI") == 0

    assert transport.destinations == {"CIA", "FCO", "LIS", "PMI"}
    for _, codes, _ in transport.calls:
        assert codes in {("CIA", "FCO"), ("LIS",), ("PMI",)}


def test_dest_alone_is_a_destination(cache_dir, transport):
    assert _run(cache_dir, "--dest", "PMI,LIS") == 0

    assert sorted(codes for _, codes, _ in transport.calls) == sorted(
        [("LIS",), ("PMI",)] * 3
    )


def test_unknown_dest_code_warns(cache_dir, capsys, transport):
    assert _run(cache_dir, "--dest", "PMI,ZZZ") == 0

    assert "ZZZ" in capsys.readouterr().err
    assert transport.destinations == {"PMI"}


# --- --exclude, --include-small, upper-case codes ----------------------------


def test_explicit_codes_are_upper_cased(cache_dir, capsys, transport):
    base = (
        "oneway",
        "--origin",
        "fra,str",
        "--start",
        "2027-03-05",
        "--end",
        "2027-03-05",
    )
    assert _run(cache_dir, "--dest", "pmi", "--format", "json", base=base) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["query"]["origins"] == ["FRA", "STR"]
    assert transport.calls == [(("FRA", "STR"), ("PMI",), FRI)]


def test_exclude_removes_broad_and_explicit_airports(cache_dir, transport):
    code = _run(
        cache_dir, "--countries", "IT,ES", "--add-dest", "LIS", "--exclude", "gro,LIS"
    )

    assert code == 0
    assert transport.destinations == SPAIN_AND_ITALY - {"GRO"}


def test_small_airports_count_only_with_include_small(cache_dir, transport):
    assert _run(cache_dir, "--countries", "ES") == 0
    assert "REU" not in transport.destinations

    transport.calls.clear()
    assert _run(cache_dir, "--countries", "ES", "--include-small") == 0
    assert "REU" in transport.destinations


# --- Config, regions, --top, --verbose ---------------------------------------

CONFIG = """
home_airports = "FRA"
countries = ["PT"]
currency = "USD"
min_nights = 2
airlines = ["LH", "VY", "FR"]
allow_codeshare = true
exclude_countries = ["IT"]

[regions.iberia]
countries = ["ES", "PT"]
"""


def test_command_line_destination_drops_the_files_and_config_gives_filters_and_market(
    cache_dir, capsys, transport, xdg_config_home
):
    _write_config(xdg_config_home, CONFIG)
    base = ("oneway", "--origin", "STR", "--start", "2027-03-05", "--end", "2027-03-07")

    assert _run(cache_dir, "--countries", "IT,ES", "--format", "json", base=base) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["query"]["origins"] == ["STR"]
    assert payload["query"]["airlines"] == ["FR", "LH", "VY"]
    assert payload["query"]["allow_codeshare"] is True
    assert payload["query"]["settings"]["currency"] == "USD"
    # exclude_countries = IT applies; --countries drops the file's countries = PT.
    assert transport.destinations == {"BCN", "GRO", "PMI"}


def test_config_destination_is_oneways_destination_but_gives_no_origin(
    cache_dir, capsys, transport, xdg_config_home
):
    _write_config(xdg_config_home, CONFIG)

    assert _run(cache_dir) == 0
    assert transport.destinations == {"LIS"}

    transport.calls.clear()
    code = _run(
        cache_dir, base=("oneway", "--start", "2027-03-05", "--end", "2027-03-07")
    )
    assert code == 2
    assert "--origin" in capsys.readouterr().err
    assert transport.calls == []


def test_config_exclude_and_include_small_apply(cache_dir, transport, xdg_config_home):
    _write_config(
        xdg_config_home, 'countries = ["ES"]\nexclude = ["GRO"]\ninclude_small = true\n'
    )

    assert _run(cache_dir) == 0
    assert transport.destinations == {"BCN", "PMI", "REU"}


def test_config_max_requests_is_the_budget(
    cache_dir, capsys, transport, xdg_config_home
):
    _write_config(xdg_config_home, "max_requests = 2\n")

    assert _run(cache_dir, "--countries", "IT,ES") == 2
    assert "--max-requests 2" in capsys.readouterr().err
    assert transport.calls == []

    assert _run(cache_dir, "--countries", "IT,ES", "--max-requests", "3") == 0
    assert len(transport.calls) == 3


def test_named_config_region_is_chosen_by_name(cache_dir, transport, xdg_config_home):
    _write_config(xdg_config_home, "[regions.iberia]\ncountries = ['ES', 'PT']\n")

    assert _run(cache_dir, "--region", "iberia") == 0

    assert transport.destinations == {"BCN", "GRO", "LIS", "PMI"}


MARKET_AND_CACHE_CONFIG = """
cache_dir = "{cache}"
cache_ttl = "2d"
stale_after = "6h"
cache = false
currency = "USD"
country = "US"
language = "en"
"""


def _parsed_oneway(*extra):
    dates = ("--start", "2027-03-05", "--end", "2027-03-07")
    return cli._build_parser(cli.load()).parse_args(  # noqa: SLF001 - parses arguments with cli._build_parser
        ["oneway", "--origin", "FRA", *dates, *extra]
    )


def test_config_gives_the_cache_and_market_keys(tmp_path, xdg_config_home):
    cache = tmp_path / "config-cache"
    _write_config(xdg_config_home, MARKET_AND_CACHE_CONFIG.format(cache=cache))

    args = _parsed_oneway()

    assert args.cache_dir == cache
    assert args.cache_ttl == "2d"
    assert args.stale_after == "6h"
    assert args.cache is False
    assert (args.currency, args.country, args.language) == ("USD", "US", "en")


def test_command_line_beats_the_cache_and_market_keys_of_the_config(
    tmp_path, xdg_config_home
):
    _write_config(
        xdg_config_home, MARKET_AND_CACHE_CONFIG.format(cache=tmp_path / "config")
    )

    args = _parsed_oneway(
        *("--cache-dir", str(tmp_path / "flag"), "--cache-ttl", "1h", "--cache"),
        *("--stale-after", "2h"),
        *("--currency", "CHF", "--country", "CH", "--language", "fr"),
    )

    assert args.cache_dir == tmp_path / "flag"
    assert args.cache_ttl == "1h"
    assert args.stale_after == "2h"
    assert args.cache is True
    assert (args.currency, args.country, args.language) == ("CHF", "CH", "fr")


def test_config_cache_dir_is_where_oneway_caches(
    capsys, monkeypatch, tmp_path, transport, xdg_config_home
):
    monkeypatch.setattr(cli, "load_airports", lambda include_small=False: AIRPORTS)
    monkeypatch.setattr(cli, "date", FrozenDate)
    cache = tmp_path / "config-cache"
    _write_config(xdg_config_home, f'cache_dir = "{cache}"\ncurrency = "USD"\n')

    assert cli.main([*BASE, "--dest", "PMI", "--format", "json", "--quiet"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["query"]["settings"]["currency"] == "USD"
    assert fetch_count(cache) > 0


def test_top_limits_the_cities(cache_dir, capsys):
    payload = _json(cache_dir, capsys, "--countries", "IT,ES", "--top", "2")
    assert len(payload["best_per_city"]) == 2
    shown = {hit["city"] for hit in payload["best_per_city"]}
    assert {hit["city"] for hit in payload["results"]} == shown

    assert _run(cache_dir, "--countries", "IT,ES", "--top", "2") == 0
    out = capsys.readouterr().out
    missing = {"Barcelona (ES)", "Palma (ES)", "Rome (IT)"} - {
        city for city in ("Barcelona (ES)", "Palma (ES)", "Rome (IT)") if city in out
    }
    assert len(missing) == 1


def _palma_flights(origins, destinations, travel_date, *args, **kw):
    """A direct and a dearer connecting flight to Palma on Friday from FRA."""
    if "FRA" not in origins or "PMI" not in destinations or travel_date != FRI:
        return []
    at = datetime(2027, 3, 5)
    vueling = ("VY", "Vueling")
    return [
        flight_option([flight_leg("FRA", "PMI", at.replace(hour=7, minute=10))], 40.0),
        flight_option(
            [
                flight_leg("FRA", "BCN", at.replace(hour=9), airline=vueling),
                flight_leg(
                    "BCN", "PMI", at.replace(hour=12, minute=30), airline=vueling
                ),
            ],
            60.0,
        ),
    ]


def test_verbose_shows_further_flights_with_segments_and_connections(
    cache_dir, capsys, transport
):
    transport.answer = _palma_flights

    assert _run(cache_dir, "--dest", "PMI") == 0
    plain = capsys.readouterr().out
    assert "07:10" in plain
    assert "connection" not in plain
    assert "12:30" not in plain

    assert _run(cache_dir, "--dest", "PMI", "--verbose") == 0
    verbose = capsys.readouterr().out
    assert "07:10" in verbose
    assert "FRA → BCN" in verbose
    assert "BCN → PMI" in verbose
    assert "connection BCN [1:30 h]" in verbose


@pytest.mark.parametrize("flags", [(), ("--verbose",)])
def test_text_shows_previous_local_arrival_day(cache_dir, capsys, transport, flags):
    def answer(origins, destinations, travel_date, *args, **kwargs):
        if travel_date != FRI:
            return []
        leg = flight_leg("FRA", "PMI", datetime(2027, 3, 5, 1))
        leg = replace(leg, arrival=datetime(2027, 3, 4, 23).isoformat())
        return [flight_option([leg])]

    transport.answer = answer

    assert _run(cache_dir, "--dest", "PMI", *flags) == 0

    assert "01:00 – 23:00 -1" in capsys.readouterr().out


def test_json_carries_segments_and_connections(cache_dir, capsys, transport):
    transport.answer = _palma_flights

    payload = _json(cache_dir, capsys, "--dest", "PMI")

    connecting = [h for h in payload["results"] if h["outbound"]["segments"] == 2]
    assert len(connecting) == 1
    assert connecting[0]["outbound"]["layovers"] == [{"airport": "BCN", "minutes": 90}]
    assert payload["best_per_city"][0]["total"] == 40.0


# --- Approved output ----------------------------------------------------------

GOLDEN_CASES = {
    "oneway_text": ("--countries", "IT,ES", "--add-dest", "LIS"),
    "oneway_json": ("--countries", "IT,ES", "--add-dest", "LIS", "--format", "json"),
    "oneway_verbose": ("--countries", "IT", "--depart-after", "15", "--verbose"),
    "oneway_dry_run": ("--countries", "IT,ES", "--add-dest", "LIS", "--dry-run"),
}


@pytest.mark.parametrize("case", sorted(GOLDEN_CASES))
def test_oneway_output_matches_golden(case, cache_dir, capsys, monkeypatch):
    freeze_clock(monkeypatch)
    code = cli.main([*BASE, "--cache-dir", str(cache_dir), *GOLDEN_CASES[case]])

    captured = capsys.readouterr()
    assert code == 0
    _check_golden(f"{case}.txt", captured.out)
    _check_golden(f"{case}.stderr.txt", captured.err)


# --- Usage, total failure, Ctrl-C ---------------------------------------------


def _offline(*_args, **_kwargs):
    raise ConnectionError("network is unreachable")


def test_every_request_failing_is_an_error_with_its_cause(cache_dir, capsys, transport):
    transport.answer = _offline

    assert _run(cache_dir, "--dest", "PMI") == 2

    err = capsys.readouterr().err
    assert "all 3 one-way requests failed" in err
    assert "network is unreachable" in err
    assert "Google returned no flights" not in err


def test_a_series_of_failures_aborts_with_its_cause(cache_dir, capsys, transport):
    transport.answer = _offline

    code = _run(cache_dir, "--dest", "PMI", "--end", "2027-03-31", "--concurrency", "1")

    err = capsys.readouterr().err
    assert code == 2
    assert "network is unreachable" in err
    assert len(transport.calls) == 8


def test_ctrl_c_cancels_the_queued_requests_and_exits_130(cache_dir, capsys, transport):
    def interrupted(*args, **kwargs):
        # Ctrl-C reaches the main thread once, while the first request runs;
        # the main thread sees it when that request ends. Every request takes
        # a while, so at most the one started meanwhile runs, too.
        if len(transport.calls) == 1:
            _thread.interrupt_main()
        time.sleep(0.2)
        return fake_detail_results(*args, **kwargs)

    transport.answer = interrupted

    code = _run(cache_dir, "--dest", "PMI", "--end", "2027-03-14", "--concurrency", "1")

    assert code == 130
    assert 1 <= len(transport.calls) <= 2
    assert "Cancelled" in capsys.readouterr().err


def test_warm_cache_passes_a_budget_the_cold_estimate_exceeds(
    cache_dir, capsys, transport, tmp_path
):
    """Like the browser, the CLI counts only the fetches the cache cannot answer."""
    args = ("--countries", "IT,ES")
    assert _run(cache_dir, *args) == 0
    capsys.readouterr()
    transport.calls.clear()

    assert _run(cache_dir, *args, "--dry-run") == 0
    assert "~0 requests, 3 planned, the rest cached (" in capsys.readouterr().out
    assert _json(cache_dir, capsys, *args, "--dry-run") == {"estimated_requests": 0}
    assert _json(cache_dir, capsys, *args)["stats"]["estimated_requests"] == 0
    assert _run(cache_dir, *args, "--max-requests", "2") == 0
    capsys.readouterr()
    assert transport.calls == []

    assert _run(cache_dir, *args, "--max-requests", "2", "--no-cache") == 2
    assert "~3 requests" in capsys.readouterr().err
    assert _run(tmp_path / "cold", *args, "--max-requests", "2") == 2
    assert "~3 requests" in capsys.readouterr().err
    assert transport.calls == []
