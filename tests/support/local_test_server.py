"""Loopback test server and event gates for simulated flight requests."""

import threading
from collections.abc import Collection, Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Event, Lock, Thread
from time import monotonic

from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler


@dataclass
class FlightGate:
    entered: Event = field(default_factory=Event)
    release: Event = field(default_factory=Event)


class FlightGates:
    def __init__(self):
        self._lock = Lock()
        self._pending: list[tuple[str, FlightGate]] = []
        self._gates: list[FlightGate] = []

    def block_next(self, destination: str) -> FlightGate:
        gate = FlightGate()
        with self._lock:
            self._pending.append((destination, gate))
            self._gates.append(gate)
        return gate

    def wait_for_fetch(self, destinations: Collection[str]) -> None:
        with self._lock:
            for index, (destination, gate) in enumerate(self._pending):
                if destination in destinations:
                    self._pending.pop(index)
                    break
            else:
                return
        gate.entered.set()
        gate.release.wait()

    def release_all(self) -> None:
        with self._lock:
            for gate in self._gates:
                gate.release.set()
            self._pending.clear()
            self._gates.clear()


class _RequestHandler(WSGIRequestHandler):
    # An idle client must leave time for worker cleanup within the deadline.
    timeout = 5


class _TestServer(ThreadedWSGIServer):
    def __init__(self, app):
        super().__init__("127.0.0.1", 0, app, handler=_RequestHandler)
        self.handlers: list[Thread] = []

    def process_request(self, request, client_address):
        # Werkzeug's daemon handlers are omitted from ThreadingMixIn's joins.
        handler = Thread(
            target=self.process_request_thread,
            args=(request, client_address),
            name=f"test-http-{client_address[1]}",
            daemon=True,
        )
        handler.start()
        self.handlers.append(handler)


def _join_threads(threads: Iterable[Thread], deadline: float) -> list[str]:
    remaining = []
    for thread in threads:
        if thread.is_alive():
            thread.join(timeout=max(0, deadline - monotonic()))
            if thread.is_alive():
                remaining.append(thread.name)
    return remaining


@contextmanager
def local_server(app, *, release_workers=None):
    """Serve ``app`` and at the end wait for every thread it started, whatever
    starts its jobs; ``release_workers`` lets waiting jobs go on."""
    before = set(threading.enumerate())
    server = _TestServer(app)
    listener = Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.01},
        name="test-http-listener",
        daemon=True,
    )
    listener.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        deadline = monotonic() + 10
        server.shutdown()
        remaining = _join_threads([listener], deadline)
        if release_workers is not None:
            release_workers()
        # Admitted requests can still start workers. Drain the handlers before
        # looking for the workers, while the provider fake is installed.
        remaining.extend(_join_threads(server.handlers, deadline))
        workers = [worker for worker in threading.enumerate() if worker not in before]
        remaining.extend(_join_threads(workers, deadline))
        if remaining:
            raise AssertionError(f"Test server threads still running: {remaining}")
