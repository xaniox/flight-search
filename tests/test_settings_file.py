"""The optional config file.

``$XDG_CONFIG_HOME/flight-search/config.toml`` (else ``~/.config/...``) sets
the defaults of the ``roundtrip`` and ``airports`` options, the home coordinate
and named regions. Every test drives ``cli.main``; the round-trip search is
stopped at ``run_search``, whose ``SearchRequest`` shows what the run would
search. The conftest points ``XDG_CONFIG_HOME`` at an empty directory, and
each test writes its own file below it.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
from airport_factory import airport
from search_inputs import KARLSRUHE

from flight_search import cli, store

MUC_LAT, MUC_LON = 48.354, 11.786

# AGB lies ~64 km from Munich, FKB ~25 km from Karlsruhe and ~270 km from
# Munich; TLV, BEY and AMM form the Levant, HFA is a small Israeli airport,
# LED (RU) and MSQ (BY) lie in europe, SML is a small German one.
AIRPORTS = (
    airport("FRA", "DE", "EU", lat=50.03, lon=8.56),
    airport("FKB", "DE", "EU", lat=48.78, lon=8.08),
    airport("MUC", "DE", "EU", lat=MUC_LAT, lon=MUC_LON),
    airport("AGB", "DE", "EU", lat=48.425, lon=10.93),
    airport("SML", "DE", "EU", lat=49.2, lon=8.6, type="small_airport"),
    airport("LED", "RU", "EU", lat=59.80, lon=30.26),
    airport("MSQ", "BY", "EU", lat=53.88, lon=28.03),
    airport("TLV", "IL", "AS", lat=32.01, lon=34.89),
    airport("HFA", "IL", "AS", lat=32.81, lon=35.04, type="small_airport"),
    airport("BEY", "LB", "AS", lat=33.82, lon=35.49),
    airport("AMM", "JO", "AS", lat=31.72, lon=35.99),
)
ALL_MEDIUM = {a.iata for a in AIRPORTS if a.type != "small_airport"}

LEVANT = '[regions.levant]\ncountries = ["IL", "LB", "JO"]\n'
KA_HOME = f"home = {{ lat = {KARLSRUHE.lat}, lon = {KARLSRUHE.lon} }}\n"


class FrozenDate(date):
    @classmethod
    def today(cls):
        return date(2027, 1, 15)


class _Stop(Exception):
    """Raised by a fake search run once it has its request or plan."""


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(cli, "load_airports", lambda include_small=False: AIRPORTS)
    monkeypatch.setattr(cli, "date", FrozenDate)
    # A wide, colourless console, so a long file path stays on one line.
    monkeypatch.setenv("COLUMNS", "1000")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")


def _config_file(config_home: Path) -> Path:
    return config_home / "flight-search" / "config.toml"


def _write_config(config_home: Path, text: str) -> Path:
    path = _config_file(config_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _run(argv: list[str]) -> int | str | None:
    try:
        return cli.main(argv)
    except SystemExit as exc:
        return exc.code


def _roundtrip_args(*extra: str) -> list[str]:
    return ["roundtrip", "--start", "2027-03-05", "--end", "2027-03-21", *extra]


def _roundtrip_request(monkeypatch, *extra: str):
    captured = {}

    def fake_run_search(request, **_kwargs):
        captured["request"] = request
        raise _Stop

    monkeypatch.setattr(cli, "run_search", fake_run_search)
    code = _run(_roundtrip_args(*extra))
    assert "request" in captured, f"the search was not reached (exit {code})"
    return captured["request"]


def _destination_codes(monkeypatch, *extra: str) -> set[str]:
    return {a.iata for a in _roundtrip_request(monkeypatch, *extra).destinations}


def _listed(capsys, *extra: str) -> dict[str, str]:
    """IATA code -> km column of the ``airports`` command."""
    capsys.readouterr()
    assert _run(["airports", *extra]) == 0
    out = capsys.readouterr().out
    codes = {a.iata for a in AIRPORTS}
    rows = {}
    for line in out.splitlines():
        words = line.split()
        if words and words[0] in codes:
            rows[words[0]] = words[-1]
    return rows


def _error(capsys, argv: list[str]) -> tuple[int | str | None, str]:
    capsys.readouterr()
    code = _run(argv)
    captured = capsys.readouterr()
    return code, (captured.err + captured.out).replace("\n", "")


# --- Defaults from the file, the command line wins ---------------------------


def test_without_a_config_file_the_roundtrip_search_is_unchanged(monkeypatch):
    request = _roundtrip_request(monkeypatch, "--region", "europe")
    assert tuple(request.origins) == ("FKB", "STR", "SXB", "FRA")
    assert request.settings.currency == "EUR"


def test_config_home_airports_become_the_default_origins(monkeypatch, xdg_config_home):
    _write_config(xdg_config_home, 'home_airports = ["MUC"]\n')
    assert tuple(_roundtrip_request(monkeypatch, "--region", "europe").origins) == (
        "MUC",
    )


def test_config_home_airports_list_becomes_a_comma_separated_default(
    monkeypatch, xdg_config_home
):
    _write_config(xdg_config_home, 'home_airports = ["MUC", "FRA"]\n')
    assert tuple(_roundtrip_request(monkeypatch, "--region", "europe").origins) == (
        "MUC",
        "FRA",
    )


def test_origin_on_the_command_line_overrides_the_config(monkeypatch, xdg_config_home):
    _write_config(xdg_config_home, 'home_airports = ["MUC"]\ncurrency = "USD"\n')
    request = _roundtrip_request(monkeypatch, "--region", "europe", "--origin", "FRA")
    assert tuple(request.origins) == ("FRA",)
    # The other values of the file still apply.
    assert request.settings.currency == "USD"


def test_config_currency_becomes_the_default(monkeypatch, xdg_config_home):
    _write_config(xdg_config_home, 'currency = "USD"\n')
    assert (
        _roundtrip_request(monkeypatch, "--region", "europe").settings.currency == "USD"
    )


def test_currency_on_the_command_line_overrides_the_config(
    monkeypatch, xdg_config_home
):
    _write_config(xdg_config_home, 'currency = "USD"\nhome_airports = ["MUC"]\n')
    request = _roundtrip_request(monkeypatch, "--region", "europe", "--currency", "CHF")
    assert request.settings.currency == "CHF"
    assert tuple(request.origins) == ("MUC",)


def test_config_include_small_becomes_the_default(monkeypatch, xdg_config_home):
    _write_config(xdg_config_home, "include_small = true\n")
    assert "SML" in _destination_codes(
        monkeypatch, "--region", "europe", "--origin", "FRA"
    )


def test_config_exclude_countries_list_becomes_the_default(
    monkeypatch, xdg_config_home
):
    _write_config(xdg_config_home, 'exclude_countries = ["RU", "BY"]\n')
    codes = _destination_codes(monkeypatch, "--region", "europe", "--origin", "FRA")
    assert "LED" not in codes
    assert "MSQ" not in codes
    assert {"FKB", "MUC", "AGB"} <= codes


def test_config_region_becomes_the_default(monkeypatch, xdg_config_home):
    _write_config(
        xdg_config_home, KA_HOME + 'region = "near"\n[regions.near]\nwithin_km = 100\n'
    )
    assert _destination_codes(monkeypatch, "--origin", "FRA") == {"FKB"}


def test_the_files_region_and_countries_unite(monkeypatch, xdg_config_home):
    _write_config(
        xdg_config_home,
        KA_HOME
        + 'region = "near"\ncountries = ["JO"]\n[regions.near]\nwithin_km = 100\n',
    )
    assert _destination_codes(monkeypatch, "--origin", "FRA") == {"FKB", "AMM"}


def test_a_roundtrip_only_key_is_ignored_by_the_airports_command(
    capsys, xdg_config_home
):
    _write_config(
        xdg_config_home,
        'home_airports = ["MUC"]\ncurrency = "USD"\ninclude_small = true\n',
    )
    assert "SML" in _listed(capsys, "--region", "europe")


def test_an_unknown_key_ends_with_exit_2_naming_key_and_file(capsys, xdg_config_home):
    path = _write_config(xdg_config_home, 'colour = "blue"\n')
    code, message = _error(capsys, _roundtrip_args("--origin", "FRA"))
    assert code == 2
    assert "colour" in message
    assert str(path) in message


def test_an_unknown_key_also_ends_the_airports_command(capsys, xdg_config_home):
    path = _write_config(xdg_config_home, 'colour = "blue"\n')
    code, message = _error(capsys, ["airports"])
    assert code == 2
    assert "colour" in message
    assert str(path) in message


@pytest.mark.parametrize(
    ("key", "line"),
    [
        ("include_small", 'include_small = "yes"'),
    ],
)
def test_a_value_of_the_wrong_type_ends_with_exit_2_naming_the_key(
    capsys, xdg_config_home, key, line
):
    path = _write_config(xdg_config_home, line + "\n")
    code, message = _error(capsys, _roundtrip_args("--origin", "FRA"))
    assert code == 2
    assert key in message
    assert str(path) in message


def test_without_xdg_config_home_the_file_is_read_from_dot_config(
    monkeypatch, tmp_path
):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    _write_config(tmp_path / ".config", 'home_airports = ["MUC"]\n')
    assert tuple(_roundtrip_request(monkeypatch, "--region", "europe").origins) == (
        "MUC",
    )


# --- The home coordinate -----------------------------------------------------

MUC_HOME = f"home = {{ lat = {MUC_LAT}, lon = {MUC_LON} }}\n"


@pytest.mark.parametrize(
    ("config", "expected"),
    [(MUC_HOME, {"MUC", "AGB"}), (KA_HOME, {"FKB"})],
    ids=["munich", "karlsruhe"],
)
@pytest.mark.parametrize("command", ["roundtrip", "oneway", "airports"])
def test_within_km_is_measured_from_home(
    monkeypatch, capsys, xdg_config_home, config, expected, command
):
    _write_config(xdg_config_home, config + "[regions.weekend]\nwithin_km = 100\n")
    if command == "airports":
        assert set(_listed(capsys, "--region", "weekend")) == expected
        return
    searched = []

    def fake_run(plan_or_request, **_kwargs):
        searched.append({a.iata for a in plan_or_request.destinations})
        raise _Stop

    monkeypatch.setattr(cli, "run_search", fake_run)
    monkeypatch.setattr(cli, "run_oneway", fake_run)
    _run([command, *_roundtrip_args("--origin", "FRA")[1:], "--region", "weekend"])
    assert searched == [expected]


def test_config_home_moves_the_km_column_of_the_airports_command(
    capsys, xdg_config_home
):
    _write_config(xdg_config_home, MUC_HOME)
    rows = _listed(capsys, "--dest", "MUC,FKB")
    assert rows["MUC"] == "0"
    assert 250 < float(rows["FKB"]) < 300


def test_without_home_the_airports_command_leaves_out_the_km_column(
    capsys, xdg_config_home
):
    capsys.readouterr()
    assert _run(["airports", "--dest", "MUC,FKB"]) == 0
    header = next(
        line.split() for line in capsys.readouterr().out.splitlines() if "IATA" in line
    )
    assert header == ["IATA", "City", "Country", "Airport"]


@pytest.mark.parametrize("command", ["roundtrip", "oneway", "airports", "web"])
def test_within_km_without_home_ends_with_exit_2_naming_the_file(
    capsys, xdg_config_home, command
):
    path = _write_config(xdg_config_home, "[regions.near]\nwithin_km = 100\n")
    code, message = _error(capsys, [command])
    assert code == 2
    assert str(path) in message
    assert "within_km" in message
    assert "'home'" in message


@pytest.mark.parametrize(
    "line",
    [
        f"home = {{ lon = {MUC_LON} }}",
        f"home = {{ lat = {MUC_LAT} }}",
        f'home = {{ lat = "north", lon = {MUC_LON} }}',
    ],
)
def test_a_home_without_both_numbers_ends_with_exit_2_naming_home(
    capsys, xdg_config_home, line
):
    _write_config(xdg_config_home, line + "\n")
    code, message = _error(capsys, _roundtrip_args("--origin", "FRA"))
    assert code == 2
    assert "home" in message


# --- Named regions -----------------------------------------------------------


def test_a_named_region_selects_its_countries_without_a_radius(
    monkeypatch, xdg_config_home
):
    _write_config(xdg_config_home, LEVANT)
    codes = _destination_codes(monkeypatch, "--origin", "FRA", "--region", "levant")
    assert codes == {"TLV", "BEY", "AMM"}


def test_a_named_region_takes_continents_and_names_its_airports(
    monkeypatch, xdg_config_home
):
    """A region's airports come from the whole snapshot and are fetched alone."""
    _write_config(
        xdg_config_home,
        '[regions.sun]\ncontinents = ["as"]\nairports = ["hfa", "muc"]\n',
    )
    request = _roundtrip_request(monkeypatch, "--origin", "FRA", "--region", "sun")
    assert {a.iata for a in request.destinations} == {"TLV", "BEY", "AMM", "HFA", "MUC"}
    assert request.explicit == frozenset({"HFA", "MUC"})


@pytest.mark.parametrize("name", ["levant", "configured"])
def test_the_airports_command_lists_a_named_region(capsys, xdg_config_home, name):
    """Every name but ``europe`` is free for an own region."""
    _write_config(xdg_config_home, LEVANT.replace("levant", name))
    assert set(_listed(capsys, "--region", name)) == {"TLV", "BEY", "AMM"}


@pytest.mark.parametrize("command", ["roundtrip", "airports"])
def test_help_lists_a_named_region_among_the_choices(capsys, xdg_config_home, command):
    _write_config(xdg_config_home, LEVANT)
    capsys.readouterr()
    assert _run([command, "--help"]) == 0
    assert "levant" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("europe", '[regions.europe]\ncountries = ["DE"]\n'),
        ("nordics", "[regions.nordics]\n"),
        ("'sun,sea'", '[regions."sun,sea"]\ncountries = ["MT"]\n'),
        ("' sun'", '[regions." sun"]\ncountries = ["MT"]\n'),
        ("''", '[regions.""]\ncountries = ["MT"]\n'),
        ("near", "[regions.near]\nwithin_km = inf\n"),
        ("near", "[regions.near]\nwithin_km = nan\n"),
        ("near", "[regions.near]\nwithin_km = 0\n"),
        ("near", '[regions.near]\nwithin_km = "far"\n'),
        ("sun", '[regions.sun]\nairports = "FAO"\n'),
        ("sun", "[regions.sun]\ncontinents = [1]\n"),
        (
            "region 'sun' has an empty code in countries",
            '[regions.sun]\ncountries = [" "]\n',
        ),
    ],
    ids=[
        "built-in",
        "empty-table",
        "comma",
        "whitespace",
        "empty-name",
        "within-inf",
        "within-nan",
        "within-zero",
        "within-string",
        "airports-string",
        "continents-number",
        "empty-code",
    ],
)
def test_an_invalid_region_ends_with_exit_2_naming_the_region(
    capsys, xdg_config_home, name, text
):
    path = _write_config(xdg_config_home, text)
    code, message = _error(capsys, ["airports"])
    assert code == 2
    assert name in message
    assert str(path) in message


# --- Unknown keys inside home and region tables ------------------------------


def _error_or_crash(capsys, argv: list[str]) -> tuple[object, str]:
    """Like ``_error``, but an escaping exception becomes the code, not a crash."""
    capsys.readouterr()
    try:
        code = _run(argv)
    except Exception as exc:  # noqa: BLE001
        code = exc
    captured = capsys.readouterr()
    return code, (captured.err + captured.out).replace("\n", "")


def test_an_unknown_key_inside_home_ends_with_exit_2_naming_key_table_and_file(
    capsys, xdg_config_home
):
    path = _write_config(
        xdg_config_home, f"home = {{ lat = {MUC_LAT}, lon = {MUC_LON}, alt = 500 }}\n"
    )
    code, message = _error(capsys, ["airports"])
    assert code == 2
    assert "alt" in message
    assert "home" in message
    assert str(path) in message


def test_an_unknown_key_inside_a_region_ends_with_exit_2_naming_key_table_and_file(
    capsys, xdg_config_home
):
    path = _write_config(xdg_config_home, LEVANT + "radius = 500\n")
    code, message = _error(capsys, ["airports"])
    assert code == 2
    assert "radius" in message
    assert "levant" in message
    assert str(path) in message


@pytest.mark.parametrize(
    "line",
    [
        f"home = {{ lat = 91, lon = {MUC_LON} }}",
        f"home = {{ lat = -90.5, lon = {MUC_LON} }}",
        f"home = {{ lat = {MUC_LAT}, lon = 181 }}",
        f"home = {{ lat = {MUC_LAT}, lon = -180.5 }}",
        f"home = {{ lat = inf, lon = {MUC_LON} }}",
    ],
)
def test_a_home_outside_the_coordinate_range_ends_with_exit_2_naming_home(
    capsys, xdg_config_home, line
):
    path = _write_config(xdg_config_home, line + "\n")
    code, message = _error_or_crash(capsys, ["airports"])
    assert code == 2
    assert "home" in message
    assert str(path) in message


# --- An unreadable file is an input error; --help and --version skip it -----


@pytest.mark.parametrize("command", ["roundtrip", "airports"])
def test_a_config_file_that_is_not_utf8_ends_with_exit_2_naming_the_file(
    capsys, xdg_config_home, command
):
    path = _config_file(xdg_config_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'currency = "\xff\xfe"\n')
    argv = (
        _roundtrip_args("--origin", "FRA") if command == "roundtrip" else ["airports"]
    )
    code, message = _error_or_crash(capsys, argv)
    assert code == 2
    assert str(path) in message
    assert "Traceback" not in message


@pytest.mark.parametrize("command", ["roundtrip", "airports"])
def test_a_config_file_that_cannot_be_read_ends_with_exit_2_naming_the_file(
    capsys, xdg_config_home, command
):
    path = _write_config(xdg_config_home, 'currency = "USD"\n')
    path.chmod(0)
    try:
        argv = (
            _roundtrip_args("--origin", "FRA")
            if command == "roundtrip"
            else ["airports"]
        )
        code, message = _error_or_crash(capsys, argv)
    finally:
        path.chmod(0o644)
    assert code == 2
    assert str(path) in message
    assert "Traceback" not in message


BROKEN_CONFIGS = {
    "unknown key": b'colour = "blue"\n',
    "invalid toml": b"currency = \n",
    "not utf-8": b'currency = "\xff\xfe"\n',
}


@pytest.mark.parametrize("broken", sorted(BROKEN_CONFIGS))
@pytest.mark.parametrize(
    "argv",
    [["--version"], ["--help"], ["refresh-airports", "--help"]],
    ids=["version", "help", "refresh-airports-help"],
)
def test_version_and_help_work_with_a_broken_config_file(
    capsys, xdg_config_home, broken, argv
):
    path = _config_file(xdg_config_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(BROKEN_CONFIGS[broken])
    code, message = _error_or_crash(capsys, argv)
    assert code == 0, (code, message)


def _roundtrip_namespace(monkeypatch, *extra: str):
    captured = {}

    def fake_run_roundtrip(args):
        captured["args"] = args
        return 0

    monkeypatch.setattr(cli, "_run_roundtrip", fake_run_roundtrip)
    code = _run(_roundtrip_args(*extra))
    assert "args" in captured, f"the roundtrip command was not reached (exit {code})"
    return captured["args"]


@pytest.mark.parametrize(
    ("key", "attribute"), [("cache_dir", "cache_dir"), ("output", "output")]
)
def test_a_path_option_from_the_file_expands_the_home_directory(
    monkeypatch, xdg_config_home, tmp_path, key, attribute
):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    _write_config(xdg_config_home, f'{key} = "~/flight-search-files"\n')
    args = _roundtrip_namespace(monkeypatch, "--region", "europe", "--origin", "FRA")
    assert Path(getattr(args, attribute)) == home / "flight-search-files"


# --- The command line wins over every value of the file ----------------------

ROUNDTRIP_FLAGS = (
    "include-small",
    "best-per-city",
    "compare-roundtrip",
    "dry-run",
    "verbose",
    "quiet",
    "cache",
)


@pytest.mark.parametrize("flag", ROUNDTRIP_FLAGS)
def test_every_roundtrip_on_off_option_has_a_negative_form(flag):
    args = cli._build_parser().parse_args(_roundtrip_args(f"--{flag}", f"--no-{flag}"))  # noqa: SLF001 - parses arguments with cli._build_parser
    assert getattr(args, flag.replace("-", "_")) is False


def test_no_include_small_switches_off_include_small_from_the_file(
    monkeypatch, xdg_config_home
):
    _write_config(xdg_config_home, "include_small = true\n")
    codes = _destination_codes(
        monkeypatch, "--region", "europe", "--origin", "FRA", "--no-include-small"
    )
    assert "SML" not in codes
    assert "FKB" in codes


def test_no_dry_run_switches_off_dry_run_from_the_file(monkeypatch, xdg_config_home):
    _write_config(xdg_config_home, "dry_run = true\n")
    request = _roundtrip_request(
        monkeypatch, "--region", "europe", "--origin", "FRA", "--no-dry-run"
    )
    assert request.destinations


def test_without_a_config_file_the_on_off_defaults_are_unchanged():
    args = cli._build_parser().parse_args(_roundtrip_args())  # noqa: SLF001 - parses arguments with cli._build_parser
    for flag in ROUNDTRIP_FLAGS:
        expected = flag == "cache"
        assert getattr(args, flag.replace("-", "_")) is expected, flag


@pytest.mark.parametrize(
    "line", ['countries = ["BY"]', 'dest = ["MUC"]'], ids=["countries", "dest"]
)
def test_region_on_the_command_line_wins_over_countries_or_dest_from_the_file(
    monkeypatch, xdg_config_home, line
):
    _write_config(xdg_config_home, line + "\n" + LEVANT)
    codes = _destination_codes(monkeypatch, "--origin", "FRA", "--region", "levant")
    assert codes == {"TLV", "BEY", "AMM"}


@pytest.mark.parametrize("option", ["--dest", "--add-dest"])
def test_a_command_line_airport_drops_the_files_region_and_countries(
    monkeypatch, xdg_config_home, option
):
    _write_config(xdg_config_home, 'region = "levant"\ncountries = ["BY"]\n' + LEVANT)
    codes = _destination_codes(monkeypatch, "--origin", "FRA", option, "MUC")
    assert codes == {"MUC"}


@pytest.mark.parametrize(
    ("key", "line"), [("start", 'start = "2027-03-05"'), ("end", 'end = "2027-03-21"')]
)
def test_a_required_option_in_the_file_is_an_unknown_key(
    capsys, xdg_config_home, key, line
):
    path = _write_config(xdg_config_home, line + "\n")
    code, message = _error(capsys, _roundtrip_args("--origin", "FRA"))
    assert code == 2
    assert key in message
    assert str(path) in message
    assert "unknown" in message.lower()


def test_help_shows_the_default_from_the_file(capsys, xdg_config_home):
    _write_config(xdg_config_home, "max_candidates = 25\n")
    capsys.readouterr()
    assert _run(["roundtrip", "--help"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "(default: 25)" in out
    assert "(default: 60)" not in out


HELP_FILE_DEFAULTS = [
    ('currency = "CHF"\n', "roundtrip", "(default: CHF)"),
    ('countries = ["ES", "PT"]\n', "roundtrip", "(default: ES,PT)"),
    ('exclude_countries = ["RU"]\n', "roundtrip", "(default: RU)"),
    ('region = "levant"\n' + LEVANT, "roundtrip", "(default: levant)"),
    ("include_small = true\n", "roundtrip", "(default: True)"),
    ("verbose = true\n", "roundtrip", "(default: True)"),
    ("dry_run = true\n", "roundtrip", "(default: True)"),
    ('countries = ["ES", "PT"]\n', "airports", "(default: ES,PT)"),
]


@pytest.mark.parametrize(("config", "command", "expected"), HELP_FILE_DEFAULTS)
def test_help_shows_every_file_default(
    capsys, xdg_config_home, config, command, expected
):
    _write_config(xdg_config_home, config)
    capsys.readouterr()
    assert _run([command, "--help"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert expected in out


def test_help_shows_the_cache_dir_from_the_file(capsys, xdg_config_home):
    _write_config(xdg_config_home, 'cache_dir = "~/fs-cache"\n')
    capsys.readouterr()
    assert _run(["roundtrip", "--help"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert f"(default: {Path('~/fs-cache').expanduser()})" in out
    assert str(store.default_data_dir()) not in out


def _help_option_line(help_text: str, option: str) -> str:
    return next(
        line for line in help_text.splitlines() if line.strip().startswith(option + " ")
    )


def test_help_shows_one_cache_line_defaulting_to_on_without_a_file(
    capsys, xdg_config_home
):
    capsys.readouterr()
    assert _run(["roundtrip", "--help"]) == 0
    out = capsys.readouterr().out
    line = _help_option_line(out, "--cache, --no-cache")
    assert "(default: True)" in line
    assert not any(ln.strip().startswith("--no-cache ") for ln in out.splitlines())


def test_help_shows_cache_default_off_with_cache_false_in_the_file(
    capsys, xdg_config_home
):
    _write_config(xdg_config_home, "cache = false\n")
    capsys.readouterr()
    assert _run(["roundtrip", "--help"]) == 0
    line = _help_option_line(capsys.readouterr().out, "--cache, --no-cache")
    assert "(default: False)" in line


def test_the_cache_is_on_by_default(monkeypatch, xdg_config_home):
    assert (
        _roundtrip_namespace(monkeypatch, "--region", "europe", "--origin", "FRA").cache
        is True
    )


def test_cache_false_in_the_file_turns_the_cache_off(monkeypatch, xdg_config_home):
    _write_config(xdg_config_home, "cache = false\n")
    assert (
        _roundtrip_namespace(monkeypatch, "--region", "europe", "--origin", "FRA").cache
        is False
    )


def test_cache_on_the_command_line_overrides_cache_false_in_the_file(
    monkeypatch, xdg_config_home
):
    _write_config(xdg_config_home, "cache = false\n")
    args = _roundtrip_namespace(
        monkeypatch, "--region", "europe", "--origin", "FRA", "--cache"
    )
    assert args.cache is True


def test_no_cache_on_the_command_line_turns_the_cache_off(monkeypatch, xdg_config_home):
    args = _roundtrip_namespace(
        monkeypatch, "--region", "europe", "--origin", "FRA", "--no-cache"
    )
    assert args.cache is False


def test_no_cache_is_no_longer_a_key_in_the_file(capsys, xdg_config_home):
    path = _write_config(xdg_config_home, "no_cache = true\n")
    code, message = _error(capsys, _roundtrip_args("--origin", "FRA"))
    assert code == 2
    assert "no_cache" in message
    assert str(path) in message
    assert "unknown" in message.lower()


def test_help_without_a_file_keeps_the_builtin_defaults(capsys, xdg_config_home):
    capsys.readouterr()
    assert _run(["roundtrip", "--help"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert f"(default: {store.default_data_dir()})" in out
    # On without a file: the cache and both paid providers' fallbacks.
    on = re.findall(r"(--[\w-]+), --no-[\w-]+ [^()]*\(default: True\)", out)
    assert sorted(on) == ["--cache", "--searchapi-fallback", "--serpapi-fallback"]
    assert out.count("(default: True)") == len(on)
    assert out.count("(default: False)") >= 3


def test_airports_help_without_a_file_shows_off_for_include_small(
    capsys, xdg_config_home
):
    capsys.readouterr()
    assert _run(["airports", "--help"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "(default: False)" in out
    assert "(default: True)" not in out


# --- A dest conflict in the file aborts --------------------------------------


@pytest.mark.parametrize(
    "lines",
    [
        'dest = ["MUC"]\ncountries = ["IL"]\n',
        'dest = ["MUC"]\nadd_dest = ["TLV"]\n',
        'dest = ["MUC"]\nregion = "levant"\n' + LEVANT,
        'dest = ["MUC"]\nregion = "europe"\n',
    ],
    ids=["countries", "add_dest", "named-region", "built-in-region"],
)
@pytest.mark.parametrize("command", ["roundtrip", "oneway", "airports"])
def test_dest_with_another_selection_in_the_file_aborts(
    monkeypatch, capsys, xdg_config_home, lines, command
):
    _write_config(xdg_config_home, lines)
    monkeypatch.setattr(cli, "run_search", lambda *_a, **_k: pytest.fail("searched"))
    monkeypatch.setattr(cli, "run_oneway", lambda *_a, **_k: pytest.fail("searched"))
    capsys.readouterr()

    dates = ["--start", "2027-03-05", "--end", "2027-03-21", "--origin", "FRA"]
    assert _run([command, *(dates if command != "airports" else [])]) == 2
    assert cli.DEST_CONFLICT in capsys.readouterr().err


def test_web_does_not_start_with_a_dest_conflict_in_the_file(
    monkeypatch, capsys, xdg_config_home
):
    _write_config(xdg_config_home, 'dest = ["MUC"]\nadd_dest = ["TLV"]\n')
    served = []
    monkeypatch.setattr("waitress.serve", lambda *a, **k: served.append(a))
    capsys.readouterr()

    assert _run(["web"]) == 2
    assert cli.DEST_CONFLICT in capsys.readouterr().err
    assert served == []


# --- How long a hit lives and when its price counts as stale -----------------


@pytest.mark.parametrize("command", ["roundtrip", "oneway"])
def test_help_shows_the_cache_ttl_and_stale_after_defaults(
    capsys, xdg_config_home, command
):
    capsys.readouterr()
    assert _run([command, "--help"]) == 0
    out = capsys.readouterr().out
    assert "(default: 30d)" in _help_option_line(out, "--cache-ttl")
    assert "(default: 24h)" in _help_option_line(out, "--stale-after")


@pytest.mark.parametrize(
    ("config", "cache_ttl", "stale_after"),
    [("", "30d", "24h"), ('cache_ttl = "2d"\nstale_after = "6h"\n', "2d", "6h")],
    ids=["defaults", "file"],
)
def test_the_browser_server_gets_the_cache_ttl_and_stale_after(
    monkeypatch, xdg_config_home, config, cache_ttl, stale_after
):
    from flight_search import web

    if config:
        _write_config(xdg_config_home, config)
    created = {}

    def fake_create_app(*args, **kwargs):
        created.update(kwargs)
        return object()

    monkeypatch.setattr(web, "create_app", fake_create_app)
    monkeypatch.setattr("waitress.serve", lambda *a, **k: None)

    assert _run(["web"]) == 0
    assert created["cache_ttl"] == cache_ttl
    assert created["stale_after"] == stale_after


# Which values are invalid is the CLI's test (test_oneway_cli.py); one each.
@pytest.mark.parametrize(
    ("key", "value"), [("stale_after", "0"), ("cache_ttl", "bogus")]
)
def test_the_browser_server_does_not_start_with_an_invalid_duration(
    monkeypatch, capsys, xdg_config_home, key, value
):
    """``create_app`` rejects the value, and ``web`` stops with exit code 2
    naming the key."""
    from flight_search import web

    _write_config(xdg_config_home, f'{key} = "{value}"\n')
    rejected = []
    create_app = web.create_app

    def checked_create_app(*args, **kwargs):
        try:
            return create_app(*args, **kwargs)
        except ValueError as exc:
            rejected.append(exc)
            raise

    served = []
    monkeypatch.setattr(web, "create_app", checked_create_app)
    monkeypatch.setattr("waitress.serve", lambda *a, **k: served.append(a))
    capsys.readouterr()

    assert _run(["web"]) == 2
    assert f"{key} '{value}'" in capsys.readouterr().err
    assert rejected
    assert served == []


# --- The paid providers' tables [serpapi] and [searchapi] ---------------------
# ``--<provider>-<name>`` belongs to ``[<provider>] <name>``; the table's
# values are the flags' defaults in every searching command, a flag wins, and
# ``api_key`` has no flag (ADR 0007). Both searching commands add the flags
# with one function, so the tests use one and check that the other has them.

PAID_PROVIDERS = ("serpapi", "searchapi")
FAKE_KEY = "sk-test-secret"
ONEWAY_ARGS = (
    "oneway",
    "--origin",
    "FRA",
    "--region",
    "europe",
    "--start",
    "2027-03-05",
    "--end",
    "2027-03-21",
)


def _search_args(monkeypatch, *extra: str, command: str = "roundtrip"):
    """The parsed arguments a search run of ``command`` would get."""
    captured = {}

    def fake_run(args, **_kwargs):
        captured["args"] = args
        return 0

    monkeypatch.setattr(cli, f"_run_{command}", fake_run)
    if command == "roundtrip":
        argv = _roundtrip_args("--region", "europe", *extra)
    else:
        argv = [*ONEWAY_ARGS, *extra]
    code = _run(argv)
    assert "args" in captured, f"the search was not reached (exit {code})"
    return captured["args"]


@pytest.mark.parametrize("provider", PAID_PROVIDERS)
def test_without_a_provider_table_the_provider_flags_default_to_10_requests_and_on(
    monkeypatch, provider
):
    args = _search_args(monkeypatch)
    assert getattr(args, f"{provider}_max_requests") == 10
    assert getattr(args, f"{provider}_fallback") is True


@pytest.mark.parametrize("provider", PAID_PROVIDERS)
def test_a_provider_tables_values_become_the_defaults_of_its_flags(
    monkeypatch, xdg_config_home, provider
):
    _write_config(
        xdg_config_home,
        f'[{provider}]\napi_key = "{FAKE_KEY}"\nmax_requests = 3\nfallback = false\n',
    )
    args = _search_args(monkeypatch)
    assert getattr(args, f"{provider}_max_requests") == 3
    assert getattr(args, f"{provider}_fallback") is False


@pytest.mark.parametrize("provider", PAID_PROVIDERS)
def test_a_provider_flag_on_the_command_line_wins_over_its_table(
    monkeypatch, xdg_config_home, provider
):
    _write_config(xdg_config_home, f"[{provider}]\nmax_requests = 3\nfallback = true\n")
    args = _search_args(
        monkeypatch, f"--{provider}-max-requests", "1", f"--no-{provider}-fallback"
    )
    assert getattr(args, f"{provider}_max_requests") == 1
    assert getattr(args, f"{provider}_fallback") is False


@pytest.mark.parametrize("command", ["roundtrip", "oneway"])
def test_both_searching_commands_take_the_provider_flags(monkeypatch, command):
    args = _search_args(
        monkeypatch,
        "--serpapi-max-requests",
        "1",
        "--no-searchapi-fallback",
        command=command,
    )
    assert (args.serpapi_max_requests, args.serpapi_fallback) == (1, True)
    assert (args.searchapi_max_requests, args.searchapi_fallback) == (10, False)


@pytest.mark.parametrize("provider", PAID_PROVIDERS)
def test_a_negative_provider_max_requests_flag_ends_with_exit_2(
    monkeypatch, capsys, provider
):
    """Like a negative ``max_requests`` in the table, the flag is a usage error."""
    searched = []
    monkeypatch.setattr(cli, "_run_roundtrip", lambda args, **_: searched.append(1))
    code, message = _error(
        capsys,
        _roundtrip_args("--region", "europe", f"--{provider}-max-requests=-1"),
    )
    assert code == 2
    assert f"--{provider}-max-requests" in message
    assert searched == []


@pytest.mark.parametrize("provider", PAID_PROVIDERS)
def test_a_provider_tables_api_key_is_loaded_and_has_no_flag(
    capsys, xdg_config_home, provider
):
    from flight_search import settings_file

    path = _write_config(xdg_config_home, f'[{provider}]\napi_key = "{FAKE_KEY}"\n')
    assert settings_file.load(path).providers[provider].api_key == FAKE_KEY
    code, message = _error(
        capsys, _roundtrip_args("--region", "europe", f"--{provider}-api-key", "x")
    )
    assert code == 2
    assert FAKE_KEY not in message


# A searching command and one that does not search both read the file.
@pytest.mark.parametrize("command", ["roundtrip", "airports"])
@pytest.mark.parametrize("provider", PAID_PROVIDERS)
def test_an_unknown_key_in_a_provider_table_ends_with_exit_2_naming_key_and_table(
    capsys, xdg_config_home, command, provider
):
    path = _write_config(
        xdg_config_home, f'[{provider}]\napi_key = "{FAKE_KEY}"\nmax_request = 3\n'
    )
    argv = (
        _roundtrip_args("--region", "europe") if command == "roundtrip" else [command]
    )
    code, message = _error(capsys, argv)
    assert code == 2
    assert "max_request" in message
    assert f"[{provider}]" in message
    assert str(path) in message
    assert FAKE_KEY not in message


@pytest.mark.parametrize("name", ["max_requests", "fallback"])
@pytest.mark.parametrize("provider", PAID_PROVIDERS)
def test_a_top_level_provider_key_ends_with_exit_2_pointing_to_the_table(
    capsys, xdg_config_home, provider, name
):
    value = "3" if name == "max_requests" else "false"
    path = _write_config(xdg_config_home, f"{provider}_{name} = {value}\n")
    code, message = _error(capsys, _roundtrip_args("--region", "europe"))
    assert code == 2
    assert f"{provider}_{name}" in message
    assert f"[{provider}]" in message
    assert str(path) in message


@pytest.mark.parametrize(
    ("body", "named"),
    [
        (f'api_key = "{FAKE_KEY}"\nmax_requests = -1\n', "max_requests"),
        (f'api_key = "{FAKE_KEY}"\nmax_requests = "3"\n', "max_requests"),
        (f'api_key = "{FAKE_KEY}"\nmax_requests = true\n', "max_requests"),
        (f'api_key = "{FAKE_KEY}"\nfallback = "no"\n', "fallback"),
        ('api_key = ""\n', "api_key"),
        ('api_key = "   "\n', "api_key"),
        (None, None),
    ],
    ids=[
        "negative-max",
        "max-as-text",
        "max-as-bool",
        "fallback-as-text",
        "empty-key",
        "blank-key",
        "not-a-table",
    ],
)
@pytest.mark.parametrize("provider", PAID_PROVIDERS)
def test_a_wrong_value_in_a_provider_table_ends_with_exit_2_naming_key_and_table(
    capsys, xdg_config_home, provider, body, named
):
    text = f'{provider} = "{FAKE_KEY}"\n' if body is None else f"[{provider}]\n{body}"
    path = _write_config(xdg_config_home, text)
    code, message = _error(capsys, _roundtrip_args("--region", "europe"))
    assert code == 2
    if named:
        assert named in message
    assert f"[{provider}]" in message
    assert str(path) in message
    assert FAKE_KEY not in message
