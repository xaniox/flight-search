"""``--add-dest`` and the exclusive ``--dest`` of roundtrip and weekend.

``--add-dest`` unites airports with the region or the countries; ``--dest``
stays exclusive: together with ``--region`` or ``--countries`` it aborts
with an error naming ``--add-dest``.
Calls without explicit airports keep their fetches (project rule: the
maintainer's request count does not change unnoticed).
"""

from __future__ import annotations

import json

import pytest
from fake_flights import fake_detail_results, use_provider
from test_cli_golden import AIRPORTS, BASE_ARGS, FrozenDate

from flight_search import cli, fli_api

COMMANDS = ("roundtrip", "weekend")


class _Stop(Exception):
    pass


@pytest.fixture
def offline(monkeypatch, tmp_path, xdg_config_home):
    use_provider(monkeypatch, fake_detail_results)
    monkeypatch.setattr(cli, "load_airports", lambda include_small=False: AIRPORTS)
    monkeypatch.setattr(cli, "date", FrozenDate)
    monkeypatch.setenv("COLUMNS", "120")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")
    return tmp_path / "cache"


def _args(offline, *extra, command="roundtrip"):
    return [command, *BASE_ARGS[1:], "--cache-dir", str(offline), *extra]


def _request(monkeypatch, offline, *extra, command="roundtrip"):
    captured = {}

    def fake_run_search(request, **_kwargs):
        captured["request"] = request
        raise _Stop

    monkeypatch.setattr(cli, "run_search", fake_run_search)
    cli.main(_args(offline, *extra, command=command))
    assert "request" in captured, "the search was not reached"
    return captured["request"]


def _codes(request) -> set[str]:
    return {a.iata for a in request.destinations}


# --- --add-dest unites -----------------------------------------------------


@pytest.mark.parametrize("command", COMMANDS)
def test_add_dest_unites_airports_with_countries(monkeypatch, offline, command):
    request = _request(
        monkeypatch, offline, "--countries", "IT", "--add-dest", "PMI", command=command
    )

    assert _codes(request) == {"CIA", "FCO", "PMI"}
    assert request.explicit == frozenset({"PMI"})


def test_add_dest_unites_airports_with_the_default_region(monkeypatch, offline):
    request = _request(monkeypatch, offline, "--add-dest", "TLV")

    assert _codes(request) == {"BCN", "CIA", "FCO", "GRO", "LIS", "PMI", "TLV"}
    assert request.explicit == frozenset({"TLV"})


def test_add_dest_inside_a_country_counts_once(monkeypatch, offline):
    request = _request(
        monkeypatch, offline, "--countries", "ES", "--add-dest", "pmi,BCN"
    )

    assert sorted(a.iata for a in request.destinations) == ["BCN", "GRO", "PMI"]
    assert request.explicit == frozenset({"BCN", "PMI"})


def test_add_dest_keeps_codes_of_excluded_countries(monkeypatch, offline):
    request = _request(
        monkeypatch,
        offline,
        "--countries",
        "IT",
        "--add-dest",
        "TLV",
        "--exclude-countries",
        "IL",
    )

    assert "TLV" in _codes(request)


def test_exclude_applies_to_added_codes(monkeypatch, offline):
    request = _request(
        monkeypatch,
        offline,
        "--countries",
        "IT",
        "--add-dest",
        "PMI",
        "--exclude",
        "PMI",
    )

    assert _codes(request) == {"CIA", "FCO"}
    assert request.explicit == frozenset()


def test_add_dest_warns_about_unknown_codes(monkeypatch, offline, capsys):
    request = _request(
        monkeypatch, offline, "--countries", "IT", "--add-dest", "PMI,ZZZ"
    )

    assert _codes(request) == {"CIA", "FCO", "PMI"}
    assert "Unknown or unsupported destination code: ZZZ" in capsys.readouterr().err


def test_add_dest_runs_the_search_and_reports_it_in_json(offline, capsys):
    code = cli.main(
        _args(offline, "--countries", "IT", "--add-dest", "PMI", "--format", "json")
    )
    captured = capsys.readouterr()

    assert code == 0, captured.err
    payload = json.loads(captured.out)
    assert payload["query"]["added_destinations"] == ["PMI"]
    assert {result["city"] for result in payload["results"]} & {"Palma"}


def test_json_query_has_null_added_destinations_without_add_dest(offline, capsys):
    assert cli.main(_args(offline, "--countries", "IT", "--format", "json")) == 0

    assert json.loads(capsys.readouterr().out)["query"]["added_destinations"] is None


def test_dry_run_estimate_counts_the_single_fetches(offline, capsys):
    # 3 depart + 3 return dates; IT forms one batch, PMI is fetched alone.
    code = cli.main(
        _args(offline, "--countries", "IT", "--add-dest", "PMI", "--dry-run")
    )

    assert code == 0
    assert f"up to ~{6 * (1 + 1) + 2 * 60} requests" in capsys.readouterr().out


# --- --dest stays exclusive --------------------------------------------------


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize(
    "selection",
    [("--region", "europe"), ("--countries", "IT"), ("--add-dest", "LIS")],
)
def test_dest_with_another_selection_aborts_and_names_add_dest(
    monkeypatch, offline, capsys, command, selection
):
    fetches = []
    monkeypatch.setattr(
        fli_api, "fetch_leg", lambda *args, **kwargs: fetches.append(args) or []
    )

    try:
        code = cli.main(_args(offline, "--dest", "PMI", *selection, command=command))
    except SystemExit as exc:  # argparse reports usage errors by exiting
        code = exc.code

    err = capsys.readouterr().err
    assert code == 2
    assert "--add-dest" in err
    assert "unrecognized arguments" not in err
    assert fetches == []


def test_dest_alone_still_overrides_the_default_region(monkeypatch, offline):
    request = _request(monkeypatch, offline, "--dest", "TLV,PMI")

    assert _codes(request) == {"TLV", "PMI"}


def test_dest_on_the_command_line_beats_countries_of_the_config_file(
    monkeypatch, offline, xdg_config_home
):
    config = xdg_config_home / "flight-search" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('countries = ["IT"]\n', encoding="utf-8")

    request = _request(monkeypatch, offline, "--dest", "PMI")

    assert _codes(request) == {"PMI"}


# --- parity: calls without explicit airports keep their fetches ----------------


def test_a_call_without_explicit_airports_keeps_its_fetches(monkeypatch, offline):
    calls = []
    real = fli_api.fetch_leg

    def counting(origins, destinations, day, restrictions, settings):
        calls.append((tuple(origins), tuple(destinations), day.isoformat()))
        return real(origins, destinations, day, restrictions, settings)

    monkeypatch.setattr(fli_api, "fetch_leg", counting)

    code = cli.main(
        _args(offline, "--batch-size", "4", "--no-cache", "--format", "json")
    )

    assert code == 0
    days = [
        ("2027-03-05", "out"),
        ("2027-03-07", "ret"),
        ("2027-03-12", "out"),
        ("2027-03-14", "ret"),
        ("2027-03-19", "out"),
        ("2027-03-21", "ret"),
    ]
    groups = [
        ("BCN", "CIA", "FCO", "GRO"),
        ("LIS", "PMI"),
        ("BCN", "GRO"),
        ("CIA", "FCO"),
        ("LIS",),
        ("PMI",),
    ]
    origins = ("FRA", "STR")
    assert sorted(calls) == sorted(
        (origins, codes, day) if direction == "out" else (codes, origins, day)
        for day, direction in days
        for codes in groups
    )
