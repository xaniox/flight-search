"""The browser server under test, its searches and the waits for their end.

``web_client`` is the server over fake airports, ``client_from_cli`` the one
``flight-search web`` starts. The provider stays the test's business
(``fake_flights.use_provider``).
"""

from __future__ import annotations

import threading
from unittest.mock import Mock
from urllib.parse import quote

import search_inputs
import waitress
from cli_runs import FrozenDate
from search_inputs import AIRPORTS, next_friday, weekend_query

from flight_search import cli, web
from flight_search.config import BUILT_IN_REGIONS

# --- The server --------------------------------------------------------------


def freeze_today(monkeypatch) -> None:
    """Fix the server's today at ``cli_runs.TODAY``, and ``next_friday`` with it."""
    monkeypatch.setattr(web, "date", FrozenDate)
    monkeypatch.setattr(search_inputs, "date", FrozenDate)


def web_client(*, airports=AIRPORTS, query=None, **options):
    """A test client of the server over ``airports``.

    ``query`` changes the defaults of the form (``weekend_query`` from
    ``next_friday``), ``options`` go to ``create_app``. The cache is on only
    with a ``cache_dir``.
    """
    options.setdefault("known_regions", BUILT_IN_REGIONS)
    options.setdefault("cache_enabled", "cache_dir" in options)
    return web.create_app(
        weekend_query(next_friday(), **(query or {})),
        airport_loader=lambda: airports,
        **options,
    ).test_client()


def run_web(monkeypatch, serve, *argv, airports=AIRPORTS, **options):
    """Run ``flight-search web`` with ``argv``; ``serve(app, ...)`` is the server."""
    create_app = web.create_app

    def create_test_app(*args, **kwargs):
        return create_app(
            *args,
            **kwargs,
            airport_loader=lambda: airports,
            **options,
        )

    monkeypatch.setattr(web, "create_app", create_test_app)
    monkeypatch.setattr(waitress, "serve", serve)
    assert cli.main(["web", *argv]) == 0


def client_from_cli(monkeypatch, *, airports=AIRPORTS, **options):
    """A test client of the server that ``flight-search web`` starts."""
    serve = Mock()
    run_web(monkeypatch, serve, airports=airports, **options)
    return serve.call_args.args[0].test_client()


# --- The end of a job --------------------------------------------------------


def join_job(path, job, city=None) -> str:
    """Wait for the end of a job's thread, which the server starts before its 202.

    ``job`` is ``search``, ``deep-search`` (of ``city``) or ``market-compare``.
    Returns what a caller that still sees the job running should say: without
    a thread of that name the job has ended, or its thread is called otherwise.
    """
    found = False
    name = f"{job}-{path.rsplit('/', 1)[-1][:8]}"
    if city is not None:
        name = f"{name}-{city}"
    for thread in threading.enumerate():
        if thread.name == name:
            thread.join(timeout=5)
            assert not thread.is_alive(), f"{name} did not end"
            found = True
    return f"thread {name} {'ended' if found else 'was not found'}"


# --- A search ----------------------------------------------------------------


def start_search(client, **fields):
    response = client.post("/api/searches", json=fields)
    assert response.status_code == 202, response.get_json()
    search_id = response.get_json()["id"]
    assert isinstance(search_id, str) and search_id
    return f"/api/searches/{search_id}"


def wait_for_final_state(client, path):
    thread = join_job(path, "search")
    response = client.get(path)
    assert response.status_code == 200
    state = response.get_json()
    assert state["status"] != "running", (thread, state)
    return state


def finished_search(client, **fields):
    """The path and the result of a search that ended well."""
    path = start_search(client, **fields)
    state = wait_for_final_state(client, path)
    assert state["status"] == "done", state
    return path, state["result"]


# --- The deep search of a city -----------------------------------------------


def deep_url(path, city):
    return f"{path}/cities/{quote(city, safe='')}/deep-search"


def launch_all(client, path, city):
    response = client.post(deep_url(path, city), json={"kind": "all"})
    assert response.status_code == 202, response.get_json()


def wait_for_completion(client, path, city, status):
    """The result once the deep search of the city last started ended."""
    thread = join_job(path, "deep-search", city)
    result = client.get(path).get_json()["result"]
    action = result["actions"][city]
    assert action["status"] == status, (thread, action)
    return result


# --- The market comparison ---------------------------------------------------


def start_comparison(client, path, pair):
    response = client.post(
        f"{path}/market-comparison", json={"kind": "pair", "row": pair["id"]}
    )
    assert response.status_code == 202, response.get_json()
    return response.get_json()


def wait_for_comparison(client, path, status):
    thread = join_job(path, "market-compare")
    comparison = client.get(path).get_json()["comparison"]
    assert comparison["status"] == status, (thread, comparison)
    return comparison


# --- The server beside the command line --------------------------------------


def client_beside_cli(monkeypatch, airports, **options):
    """The server ``flight-search web`` starts, on the fixed day of the command
    line runs (``cli_runs.FrozenDate``)."""
    monkeypatch.setattr(cli, "date", FrozenDate)
    monkeypatch.setattr(web, "date", FrozenDate)
    return client_from_cli(monkeypatch, airports=airports, **options)
