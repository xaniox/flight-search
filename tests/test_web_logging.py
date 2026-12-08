"""Offline server diagnostics through the normal browser command."""

import json
import logging
import re
import sys

import waitress
from airport_factory import airport
from cache_db import corrupt_payloads
from fake_flights import fake_detail_results, use_provider
from test_cli_golden import (
    AIRPORTS,
    BASE_ARGS,
    REGION_ARGS,
    FrozenDate,
    load_golden_airports,
)
from test_confirm_more import LISBON
from test_web import start_search, wait_for_final_state
from test_web_deep_search import current_revision, deep_url, wait_for_completion

from flight_search import cli, web
from flight_search.settings_file import config_path

TRANSPORT_PROBE = "simulated transport attempt"
READABLE_PROBE = (
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} DEBUG +Transport +\| "
    + TRANSPORT_PROBE
    + "$"
)


def write_config(**options):
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(f"{key} = {json.dumps(value)}\n" for key, value in options.items()),
        encoding="utf-8",
    )


def transport_probe(app, **kwargs):
    logging.getLogger("fli.search._tfs").debug(TRANSPORT_PROBE)


def test_web_debug_defaults_and_overrides(monkeypatch, capsys):
    monkeypatch.setattr(waitress, "serve", transport_probe)
    monkeypatch.setattr(cli, "date", FrozenDate)
    monkeypatch.setattr(cli, "load_airports", load_golden_airports)

    assert cli.main([*BASE_ARGS, *REGION_ARGS, "--dry-run"]) == 0
    assert " DEBUG " not in capsys.readouterr().err
    assert cli.main([*BASE_ARGS, *REGION_ARGS, "--dry-run", "--debug"]) == 0
    roundtrip_debug = capsys.readouterr().err
    assert re.search(
        r"^\d{4}-\d{2}-\d{2} .* DEBUG +Search +\|", roundtrip_debug, re.MULTILINE
    )

    assert cli.main(["web"]) == 0
    assert re.search(READABLE_PROBE, capsys.readouterr().err, re.MULTILINE)

    for configured in (False, True):
        write_config(debug=configured)
        for flags, expected in (
            ([], configured),
            (["--debug"], True),
            (["--no-debug"], False),
        ):
            assert cli.main(["web", *flags]) == 0
            stderr = capsys.readouterr().err
            assert bool(re.search(READABLE_PROBE, stderr, re.MULTILINE)) is expected
            assert (TRANSPORT_PROBE in stderr) is expected


def test_web_search_logs_phases_and_actual_city_load_requests(
    monkeypatch, capsys, tmp_path
):
    write_config(home_airports="FRA", per_city=1, max_requests=10)
    monkeypatch.setattr(cli, "date", FrozenDate)
    monkeypatch.setattr(web, "date", FrozenDate)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    create_app = web.create_app

    # Porto has no flights, but it makes discovery a batch [LIS, OPO] whose
    # cache key differs from the single Lisbon fetches of confirmation.
    airports = (
        *AIRPORTS,
        airport("OPO", "PT", "EU", municipality="Porto", lat=41.24, lon=-8.68),
    )

    def offline_app(*args, **kwargs):
        return create_app(
            *args, airport_loader=lambda *, include_small: airports, **kwargs
        )

    monkeypatch.setattr(web, "create_app", offline_app)
    attempts = []

    def offline_detail(origins, destinations, *args, **kwargs):
        # Simulate one retry inside transport, below the request budget.
        for _ in range(2):
            attempts.append((origins, destinations, *args[:1]))
            logging.getLogger("fli.search._tfs").debug(TRANSPORT_PROBE)
        origins = [code for code in origins if code != "OPO"]
        destinations = [code for code in destinations if code != "OPO"]
        return fake_detail_results(origins, destinations, *args, **kwargs)

    use_provider(monkeypatch, offline_detail)
    search_fields = {
        "start": "2027-03-05",
        "end": "2027-03-21",
        "depart_days": ["fri"],
        "return_days": ["sun"],
        "min_nights": 2,
        "max_nights": 2,
        "region": [],
        "countries": ["PT"],
    }
    search_logs = []
    loads = []

    def search(client, pairs=1):
        path = start_search(client, **search_fields)
        state = wait_for_final_state(client, path)
        assert state["status"] == "done", state
        result = state["result"]
        assert len(result["pairs"]) == pairs
        assert {pair["city"] for pair in result["pairs"]} == {"Lisbon"}
        choices = client.get(deep_url(path, LISBON)).get_json()["choices"]
        return path, next(c["requests"] for c in choices if c["kind"] == "next")

    def load(client, path, expected_requests, pairs=2):
        before = len(attempts)
        revision = current_revision(client, path)
        response = client.post(deep_url(path, LISBON), json={"kind": "next"})
        assert response.status_code == 202, response.get_json()
        result = wait_for_completion(client, path, LISBON, "done", newer_than=revision)
        assert len(result["pairs"]) == pairs
        assert len(attempts) - before == 2 * expected_requests
        loads.append((expected_requests, capsys.readouterr().err))

    def serve(app, **kwargs):
        client = app.test_client()
        path, planned_requests = search(client)
        assert planned_requests == 2
        search_logs.append(capsys.readouterr().err)
        load(client, path, planned_requests)

        # The warm search loads both pairs from the cache; the next one is new.
        warm_path, warm_planned_requests = search(client, pairs=2)
        assert warm_planned_requests == planned_requests
        search_logs.append(capsys.readouterr().err)
        # Another search fetches that pair, so the warm load finds it cached.
        other_path, _ = search(client, pairs=2)
        capsys.readouterr()
        load(client, other_path, planned_requests, pairs=3)
        load(client, warm_path, 0, pairs=3)

        # Make a real Cache diagnostic without writing to a user's cache:
        # stored options the option adapter rejects.
        corrupt_payloads(tmp_path / "flight-search")
        search(client)
        search_logs.append(capsys.readouterr().err)

    monkeypatch.setattr(waitress, "serve", serve)
    assert cli.main(["web"]) == 0

    cold, warm, corrupt = search_logs
    for label in ("Discovery", "Search", "Confirmation", "Transport"):
        assert re.search(rf"\b{label}(?: \[\d+\])? +\|", cold), (label, cold)
    assert re.search(r"\bCache +\|", corrupt), corrupt
    assert re.search(r"\bConfirmation +\| .*\bcache\b", warm), warm
    browser_logs = "\n".join(
        line for line in cold.splitlines() if not re.search(r"\bDiscovery.* \|", line)
    )
    assert re.search(r"\bplan\b", browser_logs, re.IGNORECASE), cold
    assert re.search(
        r"\b(?:done|finished|complete|completed|completion)\b",
        browser_logs,
        re.IGNORECASE,
    ), cold
    for expected_requests, stderr in loads:
        [line] = [
            line
            for line in stderr.splitlines()
            if re.search(r"\b(?:load(?:ed|ing)?|more)\b", line, re.IGNORECASE)
            and re.search(r"\bLisbon\b", line, re.IGNORECASE)
            and "request" in line.lower()
        ]
        assert re.search(
            rf"\b(?:requests?\D{{0,8}}{expected_requests}|{expected_requests} (?:actual |network )?requests?)\b",
            line,
            re.IGNORECASE,
        ), line


def test_web_redirects_server_diagnostics_to_stderr(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(waitress, "serve", transport_probe)
    redirected = tmp_path / "stderr.txt"
    with (
        redirected.open("w", encoding="utf-8") as stream,
        monkeypatch.context() as patch,
    ):
        patch.setattr(sys, "stderr", stream)
        assert cli.main(["web", "--port", "9876"]) == 0

    output = capsys.readouterr()
    assert output.out == "Open http://127.0.0.1:9876 in your browser.\n"
    assert output.err == ""
    stderr = redirected.read_text(encoding="utf-8")
    assert "Open http://" not in stderr
    assert re.search(READABLE_PROBE, stderr, re.MULTILINE)
