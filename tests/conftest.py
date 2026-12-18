"""Shared fixtures for the whole suite."""

from __future__ import annotations

from pathlib import Path

import pytest


def pytest_configure(config):
    worker = getattr(config, "workerinput", None)
    output = config.getoption("--output", default=None)
    if worker and output:
        # pytest-playwright clears this directory at the start of each worker.
        config.option.output = str(
            Path(output) / worker["testrunuid"] / worker["workerid"]
        )


@pytest.fixture(scope="session", autouse=True)
def prohibit_live_flight_searches():
    """Require an explicit local fake for calls that would reach Google Flights."""
    from flight_search import fli_api

    attempted_live_search = False

    def unexpected_search(*args, **kwargs):
        nonlocal attempted_live_search
        attempted_live_search = True
        raise AssertionError("A test reached the live flight provider without a fake")

    # Keep the guard installed until the pytest process exits, including when a
    # failed fixture leaves a daemon worker alive during session shutdown.
    fli_api.SearchFlights.search = unexpected_search
    yield
    assert not attempted_live_search, "A test attempted a live flight provider call"


@pytest.fixture(autouse=True)
def prohibit_live_http(monkeypatch):
    """Fail any HTTP request a test did not fake, so no test reaches a paid
    provider (AGENTS.md: tests are always offline). A test that fakes HTTP
    patches ``urlopen`` again after this fixture."""
    import urllib.request

    def unexpected_urlopen(request, *args, **kwargs):
        url = getattr(request, "full_url", request)
        raise AssertionError(f"A test reached {url} without a fake")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected_urlopen)


@pytest.fixture(autouse=True)
def xdg_config_home(tmp_path_factory, monkeypatch):
    """Point XDG_CONFIG_HOME at an empty directory for every test.

    No test may read the developer's real ``config.toml``; a test that needs
    a config file writes it below this directory. XDG_DATA_HOME lies below it
    too, so a run without ``--cache-dir`` never writes fake prices into the
    real flight history.
    """
    directory = tmp_path_factory.mktemp("xdg-config")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(directory))
    monkeypatch.setenv("XDG_CACHE_HOME", str(directory / "cache"))
    monkeypatch.setenv("XDG_DATA_HOME", str(directory / "data"))
    return directory
