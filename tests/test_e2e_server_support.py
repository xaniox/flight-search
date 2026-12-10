"""The browser test fixtures own the lifetime of their listeners and workers."""

import inspect
from contextlib import contextmanager
from datetime import date, timedelta
from errno import ECONNREFUSED
from http.client import HTTPConnection
from json import dumps
from socket import create_connection
from threading import Event, current_thread
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
from e2e import conftest as browser_fixtures
from local_test_server import FlightGates
from werkzeug.serving import BaseWSGIServer

from flight_search import fli_api, web

pytestmark = pytest.mark.e2e


class BodyError(Exception):
    pass


def running_app(fake_lifetime, flight_gates=None):
    return contextmanager(inspect.unwrap(browser_fixtures.app_url))(
        fake_lifetime, SimpleNamespace(), flight_gates or FlightGates(), {}
    )


def start_search(url):
    day = (date.today() + timedelta(days=14)).isoformat()
    connection = HTTPConnection(urlsplit(url).netloc, timeout=5)
    try:
        connection.request(
            "POST",
            "/api/searches",
            body=dumps(
                {
                    "type": "oneway",
                    "start": day,
                    "end": day,
                    "region": [],
                    "countries": ["PT"],
                }
            ),
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        assert response.status == 202, response.read()
        response.read()
    finally:
        connection.close()


def test_body_error_drains_the_worker_before_provider_fake_exits(monkeypatch):
    gates = FlightGates()
    gate = gates.block_next("LIS")
    finish_worker = Event()
    workers = []
    observed_transports = []
    run_oneway = web.run_oneway
    fake_detail_results = browser_fixtures.fake_detail_results

    def record_provider(*args, **kwargs):
        observed_transports.append(fli_api.detail_results)
        return fake_detail_results(*args, **kwargs)

    def track_worker(*args, **kwargs):
        worker = current_thread()
        workers.append(worker)
        join_worker = worker.join

        def join(timeout=None):
            finish_worker.set()
            join_worker(timeout)

        worker.join = join
        result = run_oneway(*args, **kwargs)
        assert finish_worker.wait(5), "teardown did not join the app worker"
        return result

    monkeypatch.setattr(browser_fixtures, "fake_detail_results", record_provider)
    monkeypatch.setattr(web, "run_oneway", track_worker)
    with pytest.MonkeyPatch.context() as fake_lifetime:
        try:
            with pytest.raises(BodyError), running_app(fake_lifetime, gates) as url:
                installed_transport = fli_api.detail_results
                start_search(url)
                assert gate.entered.wait(5), (
                    "app worker never entered the fake provider"
                )
                assert workers[0].is_alive()
                raise BodyError
            assert gate.release.is_set(), "teardown left the provider gate closed"
            assert not workers[0].is_alive(), "teardown left a real app worker alive"
            assert observed_transports == [installed_transport]
        finally:
            gate.release.set()
            finish_worker.set()
            for worker in workers:
                worker.join(timeout=5)


def test_client_connections_are_refused_after_a_body_error():
    with pytest.MonkeyPatch.context() as fake_lifetime:
        with pytest.raises(BodyError), running_app(fake_lifetime) as url:
            address = ("127.0.0.1", urlsplit(url).port)
            with create_connection(address, timeout=5):
                raise BodyError
        with pytest.raises(OSError) as exc_info, create_connection(address, timeout=5):
            pass
        assert exc_info.value.errno == ECONNREFUSED


@pytest.mark.parametrize("server", ["app_url", "restartable_server"])
def test_listener_sets_short_poll_interval(server):
    with (
        pytest.MonkeyPatch.context() as fake_lifetime,
        patch.object(
            BaseWSGIServer,
            "serve_forever",
            autospec=True,
            side_effect=BaseWSGIServer.serve_forever,
        ) as serve,
    ):
        context = (
            running_app(fake_lifetime)
            if server == "app_url"
            else contextmanager(inspect.unwrap(browser_fixtures.restartable_server))()
        )
        with context:
            pass
        assert serve.call_args.kwargs == {"poll_interval": 0.01}
