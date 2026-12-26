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


def join_job(path, job, part=None) -> str:
    """Wait for the end of a job's thread, which the server starts before its 202.

    ``job`` is ``search``, ``market-compare``, or with its ``part``
    ``deep-search`` (the city) or ``refresh`` (the id of the job).
    Returns what a caller that still sees the job running should say: without
    a thread of that name the job has ended, or its thread is called otherwise.
    """
    found = False
    name = f"{job}-{path.rsplit('/', 1)[-1][:8]}"
    if part is not None:
        name = f"{name}-{part}"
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


# --- The refresh of stale prices ---------------------------------------------


# The target of a refresh of the whole search, in place of a city or a card.
ALL = "all"


def refresh_url(path):
    return f"{path}/refresh"


def refresh_fields(target: str | tuple[str, ...]) -> dict:
    """The request body of a refresh: ``target`` is ``ALL``, the key of a city,
    or the ids of a card, one or those of its flight out and its flight back."""
    if target == ALL:
        return {"scope": "all"}
    if isinstance(target, str):
        return {"scope": "city", "city": target}
    return {"scope": "card", "ids": list(target)}


def refresh_query(body: dict) -> dict:
    """The fields of ``body`` as the estimate takes them in its address."""
    fields = {name: value for name, value in body.items() if name != "ids"}
    ids = body.get("ids", ())
    names = ("id",) if len(ids) == 1 else ("outbound", "return")
    return {**fields, **dict(zip(names, ids, strict=False))}


def refresh_estimate(client, path, target) -> dict:
    """What a refresh of the ``target`` (``refresh_fields``) would cost, asked
    before its start."""
    query = refresh_query(refresh_fields(target))
    answer = client.get(refresh_url(path), query_string=query)
    assert answer.status_code == 200, answer.get_data(as_text=True)
    return answer.get_json()


def start_refresh(client, path, target) -> dict:
    """Start the refresh of the ``target``; the answer names its ``job``."""
    answer = client.post(refresh_url(path), json=refresh_fields(target))
    assert answer.status_code == 202, answer.get_data(as_text=True)
    return answer.get_json()


def cancel_refresh(client, path, job):
    return client.post(f"{path}/refreshes/{job}/cancel")


def wait_for_refresh(client, path, job, status="done") -> tuple[dict, dict]:
    """The result once the refresh ended, and the state of the refresh."""
    thread = join_job(path, "refresh", job)
    result = client.get(path).get_json()["result"]
    refresh = result["refreshes"][job]
    assert refresh["status"] == status, (thread, refresh)
    return result, refresh


def refreshed(client, path, target) -> tuple[dict, dict]:
    """The result and the state of a refresh of the ``target`` that ended well."""
    return wait_for_refresh(client, path, start_refresh(client, path, target)["job"])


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
