"""A cache that is unusable, fails while writing or is held at its close."""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from threading import Event

from cache_db import cache_file

from flight_search import store

GARBAGE = b"not a database " * 100
WRITE_FAILURE = "disk I/O error while writing the cache"
CLOSE_FAILURE = "disk I/O error while closing the cache"


def set_aside(directory: Path, name: str) -> Path:
    """Rename the cache file and its sidecars into ``directory / name``."""
    target = directory / name
    target.mkdir()
    for path in list(directory.glob(f"{cache_file(directory).name}*")):
        os.replace(path, target / path.name)
    return target


@contextmanager
def held_close(monkeypatch):
    """Hold every store close until the block ends.

    Yields the event a store sets when it is about to close. A job closes its
    store before it shows its end (docs/architecture.md, the browser jobs), so
    until the block ends it still shows as running.
    """
    closing, release = Event(), Event()
    close = store.FlightStore.close

    def held(self):
        closing.set()
        assert release.wait(8)
        close(self)

    with monkeypatch.context() as patched:
        patched.setattr(store.FlightStore, "close", held)
        try:
            yield closing
        finally:
            release.set()


def failing_write(monkeypatch, method: str = "put_leg") -> None:
    def fail(self, *args, **kwargs):
        raise store.StoreError(WRITE_FAILURE)

    monkeypatch.setattr(store.FlightStore, method, fail)


def failing_close(monkeypatch) -> None:
    """Let every store close really close, then raise."""
    close = store.FlightStore.close

    def fail(self):
        close(self)
        raise store.StoreError(CLOSE_FAILURE)

    monkeypatch.setattr(store.FlightStore, "close", fail)


def failing_write_after(monkeypatch, writes: int) -> None:
    """Let the first ``writes`` calls of ``put_leg`` pass, then fail every one."""
    real = store.FlightStore.put_leg
    done = []

    def put_leg(self, *args, **kwargs):
        if len(done) >= writes:
            raise store.StoreError(WRITE_FAILURE)
        done.append(1)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(store.FlightStore, "put_leg", put_leg)
