"""Which airports a search covers (docs/behaviour.md, Destinations; ADR 0016).

``flight-search airports`` lists what the same options select in a search, so
the rules of the choice are read there; one test per rule of the way it takes
into a search enters at both search commands and at the browser server.
"""

from __future__ import annotations

from collections import Counter

import pytest
from airport_factory import airport
from cli_runs import (
    MODES,
    fix_console,
    load_golden_airports,
    run_json,
    run_printed,
    weekend_args,
    write_config,
)
from search_inputs import KARLSRUHE
from web_client import client_beside_cli, start_search, wait_for_final_state

from flight_search import cli
from flight_search.destinations import unknown_code_message
from flight_search.search_setup import unknown_airline_message

# AMS and the small SML lie near home, every other airport far away. The
# region europe holds AMS, LIS, MAD and IST; the only airport of LU is small.
AIRPORTS = (
    airport("AMS", "NL", "EU"),
    airport("SML", "NL", "EU", type="small_airport"),
    airport("LUX", "LU", "EU", lat=60, lon=25, type="small_airport"),
    airport("LIS", "PT", "EU", lat=38.77, lon=-9.13),
    airport("MAD", "ES", "EU", lat=40.47, lon=-3.56),
    airport("IST", "TR", "AS", lat=41.26, lon=28.74),
    airport("TLV", "IL", "AS", lat=32.01, lon=34.89),
    airport("HFA", "IL", "AS", lat=32.81, lon=35.04, type="small_airport"),
    airport("JFK", "US", "NA", lat=40.64, lon=-73.78),
)
REGIONS = f"""
home = {{ lat = {KARLSRUHE.lat}, lon = {KARLSRUHE.lon} }}
[regions.near]
within_km = 100
[regions.levant]
countries = ["IL"]
[regions.asia]
continents = ["as"]
[regions.mixed]
within_km = 100
countries = ["PT"]
airports = ["hfa", "jfk"]
"""


@pytest.fixture
def choose(cache_dir, monkeypatch):
    """Commands over ``AIRPORTS``; long messages stay on one line."""
    monkeypatch.setattr(cli, "load_airports", lambda: AIRPORTS)
    fix_console(monkeypatch, columns=1000)
    return cache_dir


def listed(capsys, *options) -> set[str]:
    """The airports ``flight-search airports`` lists for ``options``."""
    code, out, err = run_printed(capsys, "airports", *options)
    assert code == 0, err
    codes = {known.iata for known in AIRPORTS} & set(out.split())
    assert f"{len(codes)} airports" in out
    return codes


# --- The rules of the choice --------------------------------------------------


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ("--region europe", "AMS LIS MAD IST"),
        ("--countries il,Pt", "TLV LIS"),
        ("--region near", "AMS"),
        ("--region asia", "IST TLV"),
        ("--region levant,near --countries PT --add-dest jfk", "TLV AMS LIS JFK"),
        ("--region mixed", "AMS LIS HFA JFK"),
        ("--dest SML,jfk", "SML JFK"),
        ("--region near,asia --include-small", "AMS SML IST TLV HFA"),
        ("--region europe --add-dest JFK --exclude ams,JFK", "LIS MAD IST"),
        (
            (
                "--region near,asia --countries PT --add-dest TLV"
                " --exclude-countries nl,IL,pt"
            ),
            "IST TLV",
        ),
    ],
    ids=[
        "built-in-region",
        "countries",
        "radius-around-home",
        "continent",
        "union",
        "region-with-every-key",
        "named-even-when-small",
        "small-ones-on-request",
        "exclude-drops-named-ones-too",
        "excluded-countries-keep-named-ones",
    ],
)
def test_the_options_choose_the_airports(
    choose, capsys, xdg_config_home, options, expected
):
    write_config(xdg_config_home, REGIONS)

    assert listed(capsys, *options.split()) == set(expected.split())


@pytest.mark.parametrize("command", ["airports", *MODES])
def test_every_command_takes_the_same_choice_from_the_config_file(
    choose, capsys, transport, xdg_config_home, command
):
    write_config(
        xdg_config_home,
        'region = "asia,near"\ncountries = ["PT", "ES"]\nadd_dest = ["JFK"]\n'
        'exclude = ["TLV"]\nexclude_countries = ["ES"]\ninclude_small = true\n'
        + REGIONS,
    )

    if command == "airports":
        chosen = listed(capsys)
    else:
        run_json(capsys, choose, *weekend_args(command))
        chosen = {
            code
            for origins, destinations, _ in transport.calls
            for code in (*origins, *destinations)
        } - {"FRA"}

    assert chosen == {"IST", "HFA", "AMS", "SML", "LIS", "JFK"}


@pytest.mark.parametrize(
    ("file", "options", "expected"),
    [
        ('region = "nowhere"', "--countries IL", "TLV"),
        ('dest = ["MAD"]', "--region levant", "TLV"),
        ('region = "levant"\ncountries = ["PT"]', "--dest MAD", "MAD"),
        ('region = "levant"\nadd_dest = ["LIS"]', "--add-dest MAD", "MAD"),
    ],
    ids=["countries", "region", "dest", "add-dest"],
)
def test_a_destination_on_the_command_line_drops_those_of_the_file(
    choose, capsys, xdg_config_home, file, options, expected
):
    write_config(xdg_config_home, f"{file}\n{REGIONS}")

    assert listed(capsys, *options.split()) == set(expected.split())


# --- The way into a search ----------------------------------------------------

# The radius holds both airports of Rome; Palma belongs to Spain as well.
ROME = """
home = { lat = 41.8, lon = 12.4 }
[regions.rome]
within_km = 100
airports = ["LIS"]
"""
BATCH = ("BCN", "CIA", "FCO", "GRO")
ALONE = [("LIS",), ("PMI",)]
# Discovery found these cities in a batch, so their flights are confirmed.
CONFIRMED = [("BCN", "GRO"), ("CIA", "FCO")]


@pytest.mark.parametrize("entry", ["command line", "browser"])
@pytest.mark.parametrize("mode", MODES)
def test_named_airports_are_fetched_alone_and_all_others_in_batches(
    cache_dir, capsys, monkeypatch, transport, xdg_config_home, mode, entry
):
    """Each request goes out once (ADR 0004, ADR 0005); no airport is lost."""
    write_config(xdg_config_home, ROME)
    if entry == "command line":
        choice = ("--region", "rome", "--countries", "ES", "--add-dest", "pmi")
        run_json(capsys, cache_dir, *weekend_args(mode, *choice))
    else:
        client = client_beside_cli(monkeypatch, load_golden_airports())
        path = start_search(
            client,
            mode=mode,
            origin=["FRA"],
            start="2027-03-05",
            end="2027-03-07",
            depart_days=["fri"],
            region=["rome"],
            countries=["ES"],
            dest=["pmi"],
        )
        state = wait_for_final_state(client, path)
        assert state["status"] == "done", state

    asked = [BATCH, *ALONE, *(CONFIRMED if mode == "roundtrip" else [])]
    expected: list[tuple[tuple[str, ...], tuple[str, ...], str]]
    expected = [(("FRA",), codes, "2027-03-05") for codes in asked]
    if mode == "roundtrip":
        expected += [(codes, ("FRA",), "2027-03-07") for codes in asked]
    assert Counter(
        (tuple(sorted(origins)), tuple(sorted(destinations)), day.isoformat())
        for origins, destinations, day in transport.calls
    ) == Counter(expected)


@pytest.mark.parametrize(
    ("choice", "config", "regions"),
    [
        ("--countries IL --add-dest LIS", "", None),
        ("--dest TLV", "", None),
        ("--region near,levant --countries PT", REGIONS, ["near", "levant"]),
        ("", f'region = "levant"\n{REGIONS}', ["levant"]),
    ],
    ids=["countries-and-airport", "dest", "regions", "region-of-the-file"],
)
def test_the_json_query_names_the_choice_alike_in_both_modes(
    choose, capsys, xdg_config_home, choice, config, regions
):
    """ADR 0007: an output field has the same name in both modes."""
    write_config(xdg_config_home, config)
    roundtrip, oneway = (
        run_json(capsys, choose, *weekend_args(mode, *choice.split()))["query"]
        for mode in MODES
    )

    only_roundtrip = {"return_days", "min_nights", "max_nights"}
    assert roundtrip.keys() - oneway.keys() == only_roundtrip
    assert oneway == {key: roundtrip[key] for key in oneway}
    assert oneway["regions"] == regions


# --- A choice that cannot be used ---------------------------------------------


@pytest.mark.parametrize(
    ("command", "extra"),
    [
        *((command, ()) for command in ("airports", *MODES)),
        ("airports", ("--countries", ",", "--region", ",", "--add-dest", "")),
    ],
    ids=["airports", *MODES, "empty-lists"],
)
def test_without_a_destination_every_command_is_a_usage_error(
    choose, capsys, transport, command, extra
):
    args = ("airports",) if command == "airports" else weekend_args(command)
    code, _, err = run_printed(capsys, *args, *extra)

    assert code == 2
    assert f"usage: flight-search {command}" in err
    assert cli.NO_DESTINATION.format(command=command) in err
    assert transport.calls == []


@pytest.fixture
def no_server(monkeypatch):
    monkeypatch.setattr("waitress.serve", lambda *_a, **_k: pytest.fail("served"))


@pytest.mark.parametrize(
    ("config", "argv"),
    [
        ("", ("airports", "--dest", "LIS", "--region", "europe")),
        ("", ("airports", "--dest", "", "--countries", "PT")),
        ("", ("airports", "--dest", "LIS", "--add-dest", "")),
        ('dest = ["LIS"]\ncountries = ["IL"]', ("airports",)),
        ('dest = ["LIS"]\nadd_dest = ["TLV"]', ("airports",)),
        ('dest = ["LIS"]\nregion = "europe"', ("airports",)),
        ('dest = ["LIS"]\nregion = "europe"', ("web",)),
    ],
    ids=[
        "region",
        "empty-dest",
        "empty-add-dest",
        "file-countries",
        "file-add-dest",
        "file-region",
        "file-web",
    ],
)
def test_dest_with_another_destination_is_a_usage_error_naming_add_dest(
    choose, capsys, xdg_config_home, no_server, config, argv
):
    write_config(xdg_config_home, config)

    code, _, err = run_printed(capsys, *argv)

    assert code == 2
    assert cli.DEST_CONFLICT in err


@pytest.mark.parametrize(
    ("config", "argv"),
    [
        ("", ("airports", "--region", "europe,nowhere")),
        ('region = "nowhere"\n', ("airports",)),
        ('region = "nowhere"\n', ("web",)),
    ],
    ids=["option", "file", "file-web"],
)
def test_an_unknown_region_names_the_known_ones_and_the_file_it_came_from(
    choose, capsys, xdg_config_home, no_server, config, argv
):
    path = write_config(xdg_config_home, config + "[regions.sun]\ncountries = ['PT']")

    code, _, err = run_printed(capsys, *argv)

    assert code == 2
    source = f"{path}: 'region': " if config else ""
    assert f"{source}Unknown region nowhere. Known regions: europe, sun." in err


# --- Unknown codes ------------------------------------------------------------


def test_an_unknown_code_of_any_source_warns_and_the_rest_is_chosen(
    choose, capsys, xdg_config_home
):
    """One rule for every source; LU is known through its small airport."""
    write_config(
        xdg_config_home,
        '[regions.x]\ncontinents = ["EUR"]\ncountries = ["LU", "PT", "XR"]\n'
        'airports = ["ZZR"]\n',
    )

    code, out, err = run_printed(
        capsys,
        *("airports", "--region", "x", "--countries", "UK", "--add-dest", "ZZA"),
        *("--exclude", "ZZE", "--exclude-countries", "XE"),
    )

    assert code == 0
    assert {known.iata for known in AIRPORTS} & set(out.split()) == {"LIS"}
    assert err.splitlines() == [
        f"warning: {unknown_code_message(kind, unknown)}"
        for kind, unknown in (
            ("destination", "ZZA"),
            ("destination", "ZZR"),
            ("destination", "ZZE"),
            ("country", "UK"),
            ("country", "XE"),
            ("country", "XR"),
            ("continent", "EUR"),
        )
    ]


@pytest.mark.parametrize("mode", MODES)
def test_a_search_warns_about_an_unknown_code_and_stops_without_a_known_one(
    choose, capsys, transport, mode
):
    """A code that looks like Rich markup is printed as it is; the small origin
    is known."""
    unknown = f"warning: {unknown_code_message('destination', '[/X]')}"

    def search(codes):
        args = weekend_args(mode, "--dest", codes, "--quiet", origin="LUX")
        code, _, err = run_printed(capsys, *args)
        return code, err.splitlines()

    assert search("[/x]") == (2, [unknown, "Error: No destination airports selected."])
    assert transport.calls == []

    assert search("LIS,[/x]") == (0, [unknown])
    assert {("LUX",), ("LIS",)} >= {codes for _, codes, _ in transport.calls}


@pytest.mark.parametrize("mode", MODES)
def test_the_browser_shows_the_warnings_with_the_estimate_and_not_again(
    monkeypatch, transport, mode
):
    """The page fills the same words into the message at the field (ADR 0012,
    ADR 0016)."""
    client = client_beside_cli(monkeypatch, AIRPORTS)
    words = client.get("/api/catalogs").get_json()["unknown_code_messages"]
    assert words == {
        "airlines": unknown_airline_message("{code}"),
        "countries": unknown_code_message("country", "{code}"),
        "dest": unknown_code_message("destination", "{code}"),
    }
    fields = {
        "mode": mode,
        "origin": ["FRA"],
        "region": [],
        "countries": ["UK", "PT"],
        "dest": ["ZZD"],
        "airlines": ["LH", "XX"],
    }

    estimate = client.post("/api/estimate", json=fields)
    state = wait_for_final_state(client, start_search(client, **fields))

    assert estimate.status_code == 200, estimate.get_json()
    assert sorted(estimate.get_json()["warnings"]) == sorted(
        [
            words["airlines"].replace("{code}", "XX"),
            words["countries"].replace("{code}", "UK"),
            words["dest"].replace("{code}", "ZZD"),
        ]
    )
    assert estimate.get_json()["requests"] > 0
    assert state["status"] == "done", state
    assert state["warnings"] == []


# --- The destinations the browser form opens with -----------------------------


def test_the_form_opens_with_the_files_destinations_which_the_user_can_remove(
    monkeypatch, xdg_config_home
):
    """Each airport counts once; an emptied field takes its part away."""
    write_config(
        xdg_config_home,
        'region = "near"\ncountries = ["NL", "ES"]\nadd_dest = ["JFK"]\n'
        f"batch_size = 1\n{REGIONS}",
    )
    # MLH lies near, like AMS of the Netherlands.
    client = client_beside_cli(monkeypatch, (*AIRPORTS, airport("MLH", "FR")))
    catalog = client.get("/api/catalogs").get_json()
    defaults = catalog["defaults"]
    sent = {name: defaults[name] for name in ("region", "countries", "dest")}
    assert sent == {"region": ["near"], "countries": ["ES", "NL"], "dest": ["JFK"]}
    assert catalog["regions"] == ["europe", "near", "levant", "asia", "mixed"]

    def airports(**fields):
        """The airports of a one-way day: one request each in batches of one."""
        day = {"mode": "oneway", "start": defaults["start"], "end": defaults["start"]}
        estimate = client.post("/api/estimate", json={**day, **sent, **fields})
        assert estimate.status_code == 200, estimate.get_json()
        return estimate.get_json()["requests"]

    assert airports() == len({"AMS", "MLH", "MAD", "JFK"})
    assert airports(region=[]) == len({"AMS", "MAD", "JFK"})
    assert airports(countries=[]) == len({"AMS", "MLH", "JFK"})
    assert airports(dest=[]) == len({"AMS", "MLH", "MAD"})


@pytest.mark.parametrize(
    ("config", "dest"),
    [("", []), ('dest = ["LIS", "MAD"]\n', ["LIS", "MAD"])],
    ids=["none", "dest"],
)
def test_the_form_opens_with_exclusive_airports_or_none(
    monkeypatch, xdg_config_home, config, dest
):
    write_config(xdg_config_home, config)
    client = client_beside_cli(monkeypatch, AIRPORTS)

    defaults = client.get("/api/catalogs").get_json()["defaults"]

    chosen = {name: defaults[name] for name in ("region", "countries", "dest")}
    assert chosen == {"region": [], "countries": [], "dest": dest}
