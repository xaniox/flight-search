"""The browser server is local: its address, whom it answers, what it logs.

It listens on this machine only and takes requests only from its own page
(ADR 0009).
"""

import re

import pytest
from cli_runs import write_config
from fake_flights import fake_detail_results, use_provider
from web_client import finished_search, run_web, web_client


@pytest.mark.parametrize(
    ("config", "flags", "shown"),
    [
        (None, [], True),
        ("debug = false\n", [], False),
        ("debug = false\n", ["--debug"], True),
        ("debug = true\n", ["--no-debug"], False),
    ],
    ids=["default", "file-off", "flag-on", "flag-off"],
)
def test_the_command_serves_on_loopback_and_logs_searches_unless_debug_is_off(
    monkeypatch, capsys, xdg_config_home, config, flags, shown
):
    """Standard output shows only the address, whatever the log on standard
    error does (docs/behaviour.md, Diagnostics)."""
    use_provider(monkeypatch, fake_detail_results)
    if config is not None:
        write_config(xdg_config_home, config)
    served = []

    def searching_server(app, **options):
        served.append((options["host"], options["port"]))
        finished_search(app.test_client(), region=["europe"])

    run_web(monkeypatch, searching_server, "--port", "9876", *flags)

    output = capsys.readouterr()
    assert served == [("127.0.0.1", 9876)]
    assert output.out == "Open http://127.0.0.1:9876 in your browser.\n"
    assert (" DEBUG " in output.err) is shown


def test_every_post_route_refuses_a_request_from_another_web_page():
    """Only the tool's own page can trigger requests."""
    client = web_client()
    paths = {
        re.sub(r"<[^>]+>", "x", rule.rule)
        for rule in client.application.url_map.iter_rules()
        if "POST" in (rule.methods or ())
    }
    assert "/api/searches" in paths

    answers = {
        path: client.post(
            path, json={}, headers={"Origin": "https://example.org"}
        ).status_code
        for path in paths
    }

    assert answers == dict.fromkeys(paths, 403)


@pytest.mark.parametrize("host", ["flights.example.org", "192.168.1.20:8080"])
def test_the_server_answers_only_under_its_local_address(host):
    """No other name or network address reaches the page or the API."""
    client = web_client()

    for path in ("/", "/api/catalogs"):
        assert client.get(path).status_code == 200
        assert client.get(path, headers={"Host": host}).status_code == 400, path


def test_an_oversized_request_is_refused_with_a_reason():
    answer = web_client().post("/api/estimate", json={"dest": ["LIS"] * 10_000})

    assert answer.status_code == 413
    assert answer.get_json()["error"]
