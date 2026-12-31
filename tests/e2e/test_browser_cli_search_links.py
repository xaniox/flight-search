"""A search URL from the CLI uses the actual browser form and cache protocol."""

import json
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from cli_runs import MODES, load_golden_airports, run_printed, write_config
from playwright.sync_api import Page, expect
from recorded_searches import recording
from search_inputs import next_friday

from flight_search import cli


@pytest.fixture
def app_options(tmp_path):
    return {"cache_enabled": True, "cache_dir": tmp_path}


@pytest.mark.parametrize("mode", MODES)
def test_a_cli_flight_link_restores_the_same_search_in_the_browser(
    monkeypatch, capsys, tmp_path, xdg_config_home, page: Page, app_url: str, mode
):
    """The browser uses effective CLI values and its own cache search entry."""
    monkeypatch.setattr(cli, "load_airports", load_golden_airports)
    google = recording(monkeypatch)
    write_config(
        xdg_config_home,
        f'web_url = "{app_url}"\ncache_dir = "{tmp_path}"\nadults = 2\ncabin = "BUSINESS"\n',
    )
    start = next_friday()
    end = start + timedelta(days=2)
    travel = ("--adults", "3", "--cabin", "FIRST") if mode == "oneway" else ()
    code, stdout, err = run_printed(
        capsys,
        mode,
        "--start",
        start.isoformat(),
        "--end",
        end.isoformat(),
        "--origin",
        "FRA",
        "--countries",
        "PT",
        "--add-dest",
        "PMI",
        "--depart-after",
        "07:00",
        "--format",
        "json",
        "--quiet",
        *travel,
    )
    assert code == 0, err
    assert google.calls
    google.calls.clear()
    payload = json.loads(stdout)
    link = payload["results"][0]["web_url"]

    query = parse_qs(urlsplit(link).query)
    expected = {
        "mode": mode,
        "origin": "FRA",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "countries": "PT",
        "dest": "PMI",
        "depart_after": "07:00",
        "adults": "3" if travel else "2",
        "cabin": "FIRST" if travel else "BUSINESS",
    }
    assert {name: query[name] for name in expected} == {
        name: [value] for name, value in expected.items()
    }

    page.goto(link)

    # The page writes the address from the form it filled and searched with.
    expect(page.locator("#results")).to_be_visible(timeout=10_000)
    assert parse_qs(urlsplit(page.url).query) == query
    assert google.calls == []
