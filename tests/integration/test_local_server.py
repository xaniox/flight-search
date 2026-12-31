"""The browser server is local: its address, whom it answers, what it logs.

It listens on this machine only and takes requests only from its own page
(ADR 0009).
"""

import re
from unittest.mock import Mock

import pytest
from cli_runs import run_printed, write_config
from fake_flights import fake_detail_results, use_provider
from web_client import finished_search, run_web, wait_for_final_state, web_client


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


@pytest.mark.parametrize(
    ("configured", "flags", "public_url"),
    [
        ("http://Flightbox.Example.ORG:8765/", [], "http://flightbox.example.org:8765"),
        (
            "http://old.example.org",
            ["--web-url", "http://Flightbox.Example.ORG/"],
            "http://flightbox.example.org",
        ),
    ],
    ids=["config-with-port", "flag-override-without-port"],
)
def test_the_configured_web_address_adds_a_host_to_the_loopback_server(
    monkeypatch, capsys, xdg_config_home, configured, flags, public_url
):
    """A same-origin search through the configured name reaches the local app."""
    write_config(xdg_config_home, f'web_url = "{configured}"\n')
    use_provider(monkeypatch, fake_detail_results)
    serve = Mock()

    run_web(monkeypatch, serve, "--port", "9876", *flags)

    assert serve.call_count == 1
    app = serve.call_args.args[0]
    assert serve.call_args.kwargs["host"] == "127.0.0.1"
    assert serve.call_args.kwargs["port"] == 9876
    shown = capsys.readouterr().out
    assert "http://127.0.0.1:9876" in shown
    assert public_url in shown
    assert "Flightbox.Example.ORG" not in shown
    assert public_url + "/" not in shown
    assert "old.example.org" not in shown

    client = app.test_client()
    assert client.get("/", base_url=public_url).status_code == 200
    for local in ("http://localhost", "http://127.0.0.1"):
        assert client.get("/", base_url=local).status_code == 200
    assert (
        client.get("/", base_url="http://other.flightbox.example.org").status_code
        == 400
    )
    fields = {"region": ["europe"]}
    assert (
        client.post(
            "/api/searches",
            json=fields,
            base_url=public_url,
            headers={"Origin": "http://flightbox.example.org:1234"},
        ).status_code
        == 403
    )
    response = client.post(
        "/api/searches",
        json=fields,
        base_url=public_url,
        headers={"Origin": public_url},
    )
    assert response.status_code == 202, response.get_json()
    state = wait_for_final_state(client, f"/api/searches/{response.get_json()['id']}")
    assert state["status"] == "done", state


@pytest.mark.parametrize(
    ("address", "source"),
    [
        ("https://flightbox.example.org", "config"),
        ("http://flightbox.example.org/search", "option"),
        ("http://flightbox.example.org/?name=value", "option"),
        ("http://flightbox.example.org/#flight", "option"),
        ("http://user@flightbox.example.org", "option"),
        ("http://flightbox.example.org:99999", "option"),
        ("http://.example.org", "option"),
    ],
    ids=["scheme", "path", "query", "fragment", "userinfo", "port", "subdomains"],
)
def test_the_web_address_rejects_more_than_an_http_host_and_port(
    monkeypatch, capsys, xdg_config_home, address, source
):
    serve = Mock()
    monkeypatch.setattr("waitress.serve", serve)
    flags = []
    if source == "config":
        write_config(xdg_config_home, f'web_url = "{address}"\n')
    else:
        flags = ["--web-url", address]

    code, _, err = run_printed(capsys, "web", *flags)

    assert code == 2, err
    assert re.search(r"web[-_]url", err)
    assert "unknown key" not in err
    assert "unrecognized arguments" not in err
    serve.assert_not_called()
