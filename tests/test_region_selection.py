"""The destination options of roundtrip, oneway and airports: the union of
regions, countries and airports, no default, the same checks (ADR 0016)."""

import pytest
from airport_factory import airport

from flight_search import cli
from flight_search.roundtrip import resolve_roundtrip_destinations

# FRA is the origin airport; AMS (EU) and IST (TR/AS) are inside europe,
# TLV (IL/AS) and LED (RU/AS) outside; all are near Karlsruhe. LIS (PT/EU)
# is inside europe but far from Karlsruhe.
AIRPORTS = (
    airport("FRA", "DE", "EU"),
    airport("AMS", "NL", "EU"),
    airport("IST", "TR", "AS"),
    airport("TLV", "IL", "AS"),
    airport("LED", "RU", "AS"),
    airport("LIS", "PT", "EU", lat=38.77, lon=-9.13),
)
DATES = ("--start", "2027-03-05", "--end", "2027-03-21")
COMMANDS = {
    "roundtrip": ["roundtrip", *DATES, "--origin", "FRA"],
    "oneway": ["oneway", *DATES, "--origin", "FRA"],
    "airports": ["airports"],
}


@pytest.fixture(autouse=True)
def fake_airports(monkeypatch):
    monkeypatch.setattr(cli, "load_airports", lambda include_small=False: AIRPORTS)
    monkeypatch.setattr(cli, "run_search", lambda *_a, **_k: pytest.fail("searched"))
    monkeypatch.setattr(cli, "run_oneway", lambda *_a, **_k: pytest.fail("searched"))
    monkeypatch.setenv("COLUMNS", "1000")


def _search_codes(*extra):
    args = cli._build_parser().parse_args([*COMMANDS["roundtrip"], *extra])  # noqa: SLF001 - builds queries with private cli steps
    query = cli._roundtrip_query(args)  # noqa: SLF001 - builds queries with private cli steps
    selection = resolve_roundtrip_destinations(
        query.origins,
        query.destination,
        center=query.center,
        airport_loader=cli.load_airports,
    )
    return {a.iata for a in selection.destinations}


def _listed_codes(capsys, *extra):
    capsys.readouterr()
    assert cli.main(["airports", *extra]) == 0
    out = capsys.readouterr().out
    return {a.iata for a in AIRPORTS if a.iata in out.split()}


def _usage_error(capsys, argv):
    capsys.readouterr()
    with pytest.raises(SystemExit) as exit_info:
        cli.main(argv)
    assert exit_info.value.code == 2
    return " ".join(capsys.readouterr().err.split())


def _write_config(config_home, text):
    path = config_home / "flight-search" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("command", "extra"),
    [
        *((command, ()) for command in COMMANDS),
        ("roundtrip", ("--countries", ",")),
        ("roundtrip", ("--dest", ",")),
        ("roundtrip", ("--region", ",")),
    ],
    ids=[*COMMANDS, "empty-countries", "empty-dest", "empty-region"],
)
def test_without_a_destination_every_command_is_a_usage_error(capsys, command, extra):
    message = _usage_error(capsys, [*COMMANDS[command], *extra])

    assert (
        f"{command} needs a destination: --region, --countries, --add-dest or --dest."
        in message
    )
    assert f"usage: flight-search {command}" in message


def test_a_region_and_countries_unite():
    assert _search_codes("--region", "europe", "--countries", "IL") == {
        "AMS",
        "IST",
        "LIS",
        "TLV",
    }


def test_airports_lists_the_union_with_add_dest_and_exclude(capsys):
    assert _listed_codes(
        capsys, "--region", "europe", "--add-dest", "TLV", "--exclude", "AMS"
    ) == {"FRA", "IST", "LIS", "TLV"}


def test_airports_takes_add_dest_and_exclude_from_the_config_file(
    capsys, xdg_config_home
):
    _write_config(
        xdg_config_home,
        'region = "europe"\nadd_dest = ["TLV"]\nexclude = ["AMS"]\n',
    )

    assert _listed_codes(capsys) == {"FRA", "IST", "LIS", "TLV"}


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize(
    "conflict",
    [
        ("--dest", "PMI", "--region", "europe"),
        ("--dest", "", "--countries", "IT"),
        ("--dest", "PMI", "--add-dest", ""),
    ],
    ids=["region", "empty-dest", "empty-add-dest"],
)
def test_dest_with_another_selection_is_a_usage_error_naming_add_dest(
    capsys, command, conflict
):
    message = _usage_error(capsys, [*COMMANDS[command], *conflict])

    assert cli.DEST_CONFLICT in message
    assert f"usage: flight-search {command}" in message


@pytest.mark.parametrize("command", COMMANDS)
def test_an_unknown_region_is_a_usage_error_naming_the_known_regions(
    capsys, xdg_config_home, command
):
    _write_config(xdg_config_home, '[regions.levant]\ncountries = ["IL"]\n')

    message = _usage_error(capsys, [*COMMANDS[command], "--region", "europe,nowhere"])

    assert "Unknown region nowhere. Known regions: europe, levant." in message


@pytest.mark.parametrize("command", [*COMMANDS, "web"])
def test_an_unknown_region_of_the_config_file_names_the_file(
    monkeypatch, capsys, xdg_config_home, command
):
    path = _write_config(xdg_config_home, 'region = "weekend"\n')
    monkeypatch.setattr("waitress.serve", lambda *_a, **_k: pytest.fail("served"))

    message = _usage_error(capsys, COMMANDS.get(command, [command]))

    assert f"{path}: 'region': Unknown region weekend." in message


def test_a_destination_on_the_command_line_drops_an_unknown_config_region(
    capsys, xdg_config_home
):
    _write_config(xdg_config_home, 'region = "nowhere"\n')

    assert _listed_codes(capsys, "--countries", "IL") == {"TLV"}
