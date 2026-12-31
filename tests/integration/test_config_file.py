"""The config file (docs/behaviour.md, Configuration).

``$XDG_CONFIG_HOME/flight-search/config.toml`` sets the defaults of the command
line and of the browser server. What its destinations, airlines, search
settings and paid providers do to a run is tested with their topics; here is
that the file is found, wins over the built-in default, loses to the command
line and stops a run when it cannot be used.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from cache_db import fetch_count
from cli_runs import (
    MODES,
    FrozenDate,
    config_file,
    fix_console,
    load_golden_airports,
    run_json,
    run_printed,
    weekend_args,
    write_config,
)
from search_inputs import KARLSRUHE

from flight_search import cli, store
from flight_search.config import DEFAULT_HOME_AIRPORTS

MUC_LAT, MUC_LON = 48.354, 11.786
KA_HOME = f"home = {{ lat = {KARLSRUHE.lat}, lon = {KARLSRUHE.lon} }}\n"
LEVANT = '[regions.levant]\ncountries = ["IL", "LB", "JO"]\n'
WEEKEND = weekend_args("roundtrip", "--dest", "PMI")
NO_ORIGIN = (WEEKEND[0], *WEEKEND[3:])


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(cli, "load_airports", load_golden_airports)
    monkeypatch.setattr(cli, "date", FrozenDate)
    monkeypatch.setattr("waitress.serve", lambda *_a, **_k: pytest.fail("served"))
    # Wide, so a long file path stays on one line.
    fix_console(monkeypatch, columns=1000)


# --- Built-in default, file, command line -------------------------------------


def test_the_file_wins_over_the_built_in_default_and_the_command_line_over_both(
    cache_dir, capsys, xdg_config_home
):
    def query(*options):
        found = run_json(capsys, cache_dir, *NO_ORIGIN, *options)["query"]
        return found["origins"], found["settings"]["currency"]

    assert query() == (list(DEFAULT_HOME_AIRPORTS), "EUR")

    write_config(xdg_config_home, 'home_airports = ["MUC", "FRA"]\ncurrency = "USD"\n')
    assert query() == (["MUC", "FRA"], "USD")
    assert query("--origin", "STR") == (["STR"], "USD")


def test_oneway_takes_no_origin_from_the_file(capsys, transport, xdg_config_home):
    """Its other keys that stay with roundtrip show in the help below."""
    write_config(xdg_config_home, 'home_airports = ["FRA"]\n')

    code, _, err = run_printed(capsys, "oneway", *NO_ORIGIN[1:])

    assert code == 2
    assert "--origin" in err
    assert transport.calls == []


def test_without_xdg_config_home_the_file_is_read_from_dot_config(
    cache_dir, capsys, monkeypatch, tmp_path
):
    """A path in the file may start with the home directory as well."""
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    write_config(tmp_path / ".config", 'output = "~/flights.json"\n')

    run_json(capsys, cache_dir, *WEEKEND)

    assert json.loads((tmp_path / "flights.json").read_text("utf-8"))["results"]


@pytest.mark.parametrize(
    ("config", "options", "cached"),
    [
        ("", (), True),
        ("cache = false\n", (), False),
        ("cache = false\n", ("--cache",), True),
        ("", ("--no-cache",), False),
    ],
    ids=["default", "file-off", "option-on", "option-off"],
)
def test_the_file_and_the_option_switch_the_cache(
    cache_dir, capsys, transport, xdg_config_home, config, options, cached
):
    """With the cache a second equal search sends no request."""
    write_config(xdg_config_home, config)
    run_json(capsys, cache_dir, *WEEKEND, *options)
    first = len(transport.calls)
    assert first > 0

    run_json(capsys, cache_dir, *WEEKEND, *options)

    assert len(transport.calls) == (first if cached else 2 * first)


@pytest.mark.parametrize("mode", MODES)
def test_the_file_names_the_cache_folder(
    capsys, tmp_path, transport, xdg_config_home, mode
):
    write_config(xdg_config_home, f'cache_dir = "{tmp_path / "prices"}"\n')

    code, _, err = run_printed(capsys, *weekend_args(mode, "--dest", "PMI"))

    assert code == 0, err
    assert fetch_count(tmp_path / "prices") == len(transport.calls) > 0


def test_home_is_where_the_km_column_of_the_airports_counts_from(
    capsys, xdg_config_home
):
    """Without ``home`` there is no centre and so no column."""

    def table():
        _, out, _ = run_printed(capsys, "airports", "--dest", "STR,FRA")
        return [line.split() for line in out.splitlines() if line.strip()][1:]

    header, *_ = table()
    assert header == ["IATA", "City", "Country", "Airport"]

    write_config(xdg_config_home, "home = { lat = 48.69, lon = 9.22 }\n")
    header, frankfurt, stuttgart = table()
    assert header[-1] == "km"
    assert stuttgart[-1] == "0"
    assert 150 < int(frankfurt[-1]) < 165


# --- A file that cannot be used -----------------------------------------------

FAKE_KEY = "sk-test-secret"
SERPAPI = f'[serpapi]\napi_key = "{FAKE_KEY}"\n'


def _region(line: str, name: str = "near") -> str:
    """A region table with ``line``, below a home so ``within_km`` may be used."""
    return f"{KA_HOME}[regions.{name}]\n{line}\n"


# The file's text and what the message names beside the file.
UNUSABLE = {
    "not-utf-8": (b'currency = "\xff\xfe"\n', ()),
    "not-toml": ("currency = \n", ()),
    "unknown-key": ('colour = "blue"\n', ("unknown key 'colour'",)),
    "required-option": ('start = "2027-03-05"\n', ("unknown key 'start'",)),
    "text-for-a-switch": ('include_small = "yes"\n', ("'include_small'",)),
    "true-for-a-number": ("adults = true\n", ("'adults'",)),
    "home-without-lat": (f"home = {{ lon = {MUC_LON} }}\n", ("'home'",)),
    "home-without-lon": (f"home = {{ lat = {MUC_LAT} }}\n", ("'home'",)),
    "home-with-text": (f'home = {{ lat = "north", lon = {MUC_LON} }}\n', ("'home'",)),
    "home-too-far-north": ("home = { lat = 91, lon = 8 }\n", ("'home'",)),
    "home-too-far-south": ("home = { lat = -90.5, lon = 8 }\n", ("'home'",)),
    "home-too-far-east": ("home = { lat = 49, lon = 181 }\n", ("'home'",)),
    "home-too-far-west": ("home = { lat = 49, lon = -180.5 }\n", ("'home'",)),
    "home-unknown-key": (
        "home = { lat = 49, lon = 8, alt = 500 }\n",
        ("unknown key 'alt'", "'home'"),
    ),
    "within-km-without-home": (
        "[regions.near]\nwithin_km = 100\n",
        ("'near'", "within_km", "'home'"),
    ),
    "region-built-in": (_region('countries = ["DE"]', "europe"), ("'europe'",)),
    "region-empty-table": (_region(""), ("'near'",)),
    "region-name-comma": (_region('countries = ["MT"]', '"sun,sea"'), ("'sun,sea'",)),
    "region-name-space": (_region('countries = ["MT"]', '" sun"'), ("' sun'",)),
    "region-name-empty": (_region('countries = ["MT"]', '""'), ("''",)),
    # With countries, so the region would be complete without the wrong value.
    "region-within-zero": (
        _region('countries = ["DE"]\nwithin_km = 0'),
        ("'near'", "within_km"),
    ),
    "region-within-nan": (_region("within_km = nan"), ("'near'", "within_km")),
    "region-within-text": (_region('within_km = "far"'), ("'near'", "within_km")),
    "region-text-for-list": (_region('airports = "FAO"'), ("'near'", "airports")),
    "region-number-in-list": (_region("continents = [1]"), ("'near'", "continents")),
    "region-empty-code": (
        _region('countries = ["DE", " "]'),
        ("'near'", "empty code in countries"),
    ),
    "region-unknown-key": (
        _region('countries = ["DE"]\nradius = 500'),
        ("unknown key 'radius'", "[regions.near]"),
    ),
    "provider-negative-limit": (
        SERPAPI + "max_requests = -1\n",
        ("max_requests", "[serpapi]"),
    ),
    "provider-limit-as-text": (
        SERPAPI + 'max_requests = "3"\n',
        ("max_requests", "[serpapi]"),
    ),
    "provider-limit-as-bool": (
        SERPAPI + "max_requests = true\n",
        ("max_requests", "[serpapi]"),
    ),
    "provider-switch-as-text": (
        SERPAPI + 'fallback = "no"\n',
        ("fallback", "[serpapi]"),
    ),
    "provider-empty-key": ('[serpapi]\napi_key = ""\n', ("api_key", "[serpapi]")),
    "provider-blank-key": ('[serpapi]\napi_key = "  "\n', ("api_key", "[serpapi]")),
    "provider-unknown-key": (
        SERPAPI + "max_request = 3\n",
        ("unknown key 'max_request'", "[serpapi]"),
    ),
    "provider-not-a-table": (f'serpapi = "{FAKE_KEY}"\n', ("[serpapi]",)),
    "provider-key-outside-its-table": (
        "searchapi_fallback = false\n",
        ("'searchapi_fallback'", "[searchapi]"),
    ),
}


@pytest.mark.parametrize(("content", "named"), UNUSABLE.values(), ids=UNUSABLE)
def test_an_unusable_file_ends_with_exit_2_naming_file_and_key(
    capsys, xdg_config_home, content, named
):
    """The message never shows a provider's API key."""
    path = config_file(xdg_config_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())

    code, _, err = run_printed(capsys, "airports", "--region", "europe")

    assert code == 2
    for text in (str(path), *named):
        assert text in err
    assert FAKE_KEY not in err


def test_a_file_without_read_permission_ends_with_exit_2_naming_it(
    capsys, xdg_config_home
):
    path = write_config(xdg_config_home, 'currency = "USD"\n')
    path.chmod(0)
    try:
        code, _, err = run_printed(capsys, "airports", "--region", "europe")
    finally:
        path.chmod(0o644)

    assert code == 2
    assert str(path) in err


@pytest.mark.parametrize("command", ["roundtrip", "oneway", "airports", "web"])
def test_every_command_that_reads_the_file_stops_at_an_unusable_one(
    capsys, xdg_config_home, command
):
    path = write_config(xdg_config_home, 'colour = "blue"\n')

    code, _, err = run_printed(capsys, command)

    assert code == 2
    assert f"{path}: unknown key 'colour'" in err


# Which values are invalid is tested in ``test_input_errors.py``.
@pytest.mark.parametrize(
    ("key", "value"), [("stale_after", "0"), ("cache_ttl", "bogus")]
)
def test_the_browser_server_does_not_start_with_an_invalid_duration(
    capsys, xdg_config_home, key, value
):
    write_config(xdg_config_home, f'{key} = "{value}"\n')

    code, _, err = run_printed(capsys, "web")

    assert code == 2
    assert f"{key} '{value}'" in err


@pytest.mark.parametrize("argv", [["--version"], ["--help"]], ids=["version", "help"])
def test_version_and_help_need_no_usable_file(capsys, xdg_config_home, argv):
    write_config(xdg_config_home, "currency = \n")

    code, _, err = run_printed(capsys, *argv)

    assert code == 0, err


# --- --help shows the defaults in effect --------------------------------------

FULL_FILE = f"""
region = "levant"
countries = ["ES", "PT"]
exclude_countries = ["RU"]
include_small = true
cache_dir = "~/fs-cache"
cache_ttl = "2d"
stale_after = "6h"
cache = false
currency = "CHF"
country = "CH"
language = "fr"
max_candidates = 25
verbose = true
dry_run = true
{LEVANT}"""
DESTINATION_DEFAULTS = {
    "--region": "levant",
    "--countries": "ES,PT",
    "--exclude-countries": "RU",
    "--include-small": "True",
}
CACHE_AND_MARKET_DEFAULTS = {
    "--cache-dir": str(Path("~/fs-cache").expanduser()),
    "--cache-ttl": "2d",
    "--stale-after": "6h",
    "--cache": "False",
    "--currency": "CHF",
    "--country": "CH",
    "--language": "fr",
}


def help_options(capsys, command: str) -> dict[str, str]:
    """Option -> its entry in ``--help``, from the option's forms to the end."""
    code, out, _ = run_printed(capsys, command, "--help")
    assert code == 0
    entries: dict[str, str] = {}
    option = ""
    for line in out.splitlines():
        found = re.match(r"  (--[\w-]+)", line)
        if found:
            option = found[1]
            entries[option] = line
        elif option:
            entries[option] += line
    return entries


def help_defaults(capsys, command: str) -> dict[str, str]:
    """Option -> the default its help names, for every option that names one."""
    return {
        option: found[1]
        for option, entry in help_options(capsys, command).items()
        if (found := re.search(r"\(default: (.*?)\)", entry))
    }


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (
            "roundtrip",
            {
                **DESTINATION_DEFAULTS,
                **CACHE_AND_MARKET_DEFAULTS,
                "--max-candidates": "25",
                "--verbose": "True",
                "--dry-run": "True",
            },
        ),
        (
            "oneway",
            # The file's other keys stay with roundtrip.
            {
                **DESTINATION_DEFAULTS,
                **CACHE_AND_MARKET_DEFAULTS,
                "--verbose": "False",
                "--dry-run": "False",
            },
        ),
        ("airports", DESTINATION_DEFAULTS),
    ],
    ids=["roundtrip", "oneway", "airports"],
)
def test_help_shows_the_defaults_and_the_own_regions_of_the_file(
    capsys, xdg_config_home, command, expected
):
    write_config(xdg_config_home, FULL_FILE)
    shown = help_defaults(capsys, command)
    assert {option: shown.get(option) for option in expected} == expected
    assert "From the config file: levant." in help_options(capsys, command)["--region"]


@pytest.mark.parametrize("command", ["roundtrip", "oneway"])
def test_help_without_a_file_shows_the_built_in_defaults(capsys, command):
    shown = help_defaults(capsys, command)
    assert shown["--cache-dir"] == str(store.default_data_dir())
    assert shown["--cache-ttl"] == "30d"
    assert shown["--stale-after"] == "24h"
    # On without a file: the cache and both paid providers' fallbacks.
    on = sorted(option for option, default in shown.items() if default == "True")
    assert on == ["--cache", "--searchapi-fallback", "--serpapi-fallback"]


@pytest.mark.parametrize(
    ("command", "switch"),
    [("roundtrip", "--include-small"), ("compare-markets", "--stored")],
)
def test_every_switch_has_a_negative_form(capsys, command, switch):
    """So the command line can switch off what the file switched on."""
    entries = help_options(capsys, command)
    # An option with a value shows it one space after its name.
    switches = {
        option: entry
        for option, entry in entries.items()
        if not re.match(r"  --[\w-]+ \S", entry)
    }
    assert switch in switches
    for option, entry in switches.items():
        assert f"{option}, --no-{option.removeprefix('--')}" in entry
