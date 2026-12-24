"""Offline runs of the command line: airports, dates, arguments and the console.

The fixture ``cache_dir`` (conftest) puts these stand-ins behind ``cli.main``;
``transport`` records what such a run asks the fake provider.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from pathlib import Path

from airport_factory import airport

from flight_search import cli, store
from flight_search.config import EUROPE

GOLDEN_DIR = Path(__file__).parents[1] / "integration/golden"

# Origins FRA and STR; Barcelona (BCN, GRO) and Rome (FCO, CIA) are
# metros with two airports each, so open jaws occur; TLV lies outside the
# region europe and must never show up; the small REU counts only with
# --include-small.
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
# The real snapshot knows every country of europe; else each run would warn
# about the missing ones (ADR 0016). One small airport per missing country
# stands in for them.
KNOWN_COUNTRIES = tuple(
    airport(f"X{country}", country, type="small_airport")
    for country in sorted(EUROPE.countries - {known.country for known in AIRPORTS})
)


def load_golden_airports():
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
# Friday to Sunday, so three departure days without --depart-days.
ONEWAY_ARGS = (
    "oneway",
    "--origin",
    "FRA,STR",
    "--start",
    "2027-03-05",
    "--end",
    "2027-03-07",
)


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


def fix_console(monkeypatch, columns: int = 120) -> None:
    """A colourless, non-interactive console of a fixed size."""
    monkeypatch.setenv("COLUMNS", str(columns))
    monkeypatch.setenv("LINES", "40")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")
    for name in ("FORCE_COLOR", "TTY_COMPATIBLE", "TTY_INTERACTIVE", "CLICOLOR_FORCE"):
        monkeypatch.delenv(name, raising=False)


def config_file(config_home: Path) -> Path:
    """The config file below ``config_home`` (fixture ``xdg_config_home``)."""
    return config_home / "flight-search" / "config.toml"


def write_config(config_home: Path, text: str) -> Path:
    path = config_file(config_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def run_cli(argv) -> int | str | None:
    """The exit code of ``cli.main``, also when argparse ends the run."""
    try:
        return cli.main(list(argv))
    except SystemExit as exc:
        return exc.code


def run_quiet(cache_dir, *extra, base=ONEWAY_ARGS) -> int | str | None:
    """Run ``base`` with ``extra`` on ``cache_dir`` without progress output."""
    return run_cli([*base, "--cache-dir", str(cache_dir), "--quiet", *extra])


def check_golden(filename: str, out: str) -> None:
    """Compare ``out`` with its approved file; ``GOLDEN_UPDATE=1`` records it."""
    path = GOLDEN_DIR / filename
    if os.environ.get("GOLDEN_UPDATE") == "1":
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(out, encoding="utf-8")
    assert path.exists(), f"missing golden file {path}; record with GOLDEN_UPDATE=1"
    assert out == path.read_text(encoding="utf-8")


def json_run(cache_dir, capsys, *extra, base=ONEWAY_ARGS) -> dict:
    """The JSON a successful run prints; arguments as in ``run_quiet``."""
    capsys.readouterr()
    code = run_quiet(cache_dir, "--format", "json", *extra, base=base)
    captured = capsys.readouterr()
    assert code == 0, captured.err
    return json.loads(captured.out)


# --- Searches of both modes ---------------------------------------------------

MODES = ("roundtrip", "oneway")


def weekend_args(mode: str, *extra: str, origin: str = "FRA") -> tuple[str, ...]:
    """A search of ``mode`` from Friday 5 March 2027: back on Sunday, or one-way."""
    dates = ("--start", "2027-03-05", "--end", "2027-03-07", "--depart-days", "fri")
    return (mode, "--origin", origin, *dates, *extra)


def run_printed(capsys, *argv) -> tuple[int | str | None, str, str]:
    """The exit code of a run and what it wrote to stdout and to stderr."""
    capsys.readouterr()
    code = run_cli(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def run_json(capsys, cache_dir, *argv) -> dict:
    """The JSON result of a search that ended well."""
    options = ("--cache-dir", str(cache_dir), "--format", "json", "--quiet")
    code, out, err = run_printed(capsys, *argv, *options)
    assert code == 0, err
    return json.loads(out)


def timetable(*options, whole_trips=()):
    """A provider that sells only ``options``, and ``whole_trips`` as round trips."""

    def answer(origins, destinations, day, *_args, return_date=None, **_kwargs):
        return [
            option
            for option in (options if return_date is None else whole_trips)
            if option.origin in origins
            and option.destination in destinations
            and option.departure.startswith(day.isoformat())
        ]

    return answer
