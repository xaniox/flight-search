"""A store with a fake clock, and direct SQL on its cache database.

The store keeps ``cache.sqlite3`` in its directory (``store.open_store``).
The SQL helpers read and age its rows with their own connection, so a test can
see what the store wrote and move a fetch back in time without a clock.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from flight_search.store import MIN_READABLE_FORMAT, FlightStore, open_store

CACHE_FILE = "cache.sqlite3"
HOUR = timedelta(hours=1)
NOW = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)


class Clock:
    """The store's clock; a test moves ``now``."""

    def __init__(self, now: datetime = NOW):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@contextmanager
def clocked_store(
    directory: Path, clock: Clock, *, ttl: timedelta = HOUR
) -> Generator[FlightStore]:
    """A store in ``directory`` on ``clock``, closed at the end."""
    flight_store = open_store(directory, ttl=ttl, clock=clock)
    try:
        yield flight_store
    finally:
        flight_store.close()


def cache_file(directory: Path) -> Path:
    return Path(directory) / CACHE_FILE


def connect(directory: Path) -> sqlite3.Connection:
    """A connection of its own to the cache database in ``directory``."""
    return sqlite3.connect(cache_file(directory), autocommit=True, timeout=5)


def query(directory: Path, sql: str, params: tuple = ()) -> list[tuple]:
    connection = connect(directory)
    try:
        return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def execute(directory: Path, sql: str, params: tuple = ()) -> int:
    """Run one statement and return the number of rows it changed."""
    connection = connect(directory)
    try:
        return connection.execute(sql, params).rowcount
    finally:
        connection.close()


def count(directory: Path, table: str) -> int:
    return query(directory, f"SELECT count(*) FROM {table}")[0][0]


def fetch_count(directory: Path) -> int:
    """The number of fetches the store recorded; 0 without a database file."""
    if not cache_file(directory).exists():
        return 0
    return count(directory, "leg_fetch")


def age(
    directory: Path,
    *,
    by: timedelta = timedelta(days=2),
    day: date | str | None = None,
    direction: str | None = None,
    destinations: tuple[str, ...] | None = None,
) -> None:
    """Make the stored fetches older by ``by``.

    All of them, compared fares too, or those of one flight ``day``, one ``direction`` (``out``,
    ``ret``) or asked for exactly these trip ``destinations``.
    """
    conditions = {
        "day": None if day is None else str(day),
        "direction": direction,
        "trip_destinations": destinations and ",".join(sorted(destinations)),
    }
    chosen = {name: value for name, value in conditions.items() if value is not None}
    where = " AND ".join(["1", *(f"{name} = ?" for name in chosen)])
    changed = execute(
        directory,
        "UPDATE leg_fetch SET fetched_at = fetched_at - ? "
        f"WHERE query_id IN (SELECT id FROM leg_query WHERE {where})",
        (int(by.total_seconds()), *chosen.values()),
    )
    if not chosen:
        execute(
            directory,
            "UPDATE roundtrip_fetch SET fetched_at = fetched_at - ?",
            (int(by.total_seconds()),),
        )
    assert changed, "no cache fetch matched"


def corrupt_payloads(
    directory: Path,
    payload: str = '{"price": 1}',
    where: str = "1",
    params: tuple = (),
) -> None:
    """Replace the stored options with valid JSON the option adapter rejects.

    All options, or those of the queries matching ``where``, a condition on the
    columns of ``leg_query``.
    """
    assert execute(
        directory,
        "UPDATE flight_option SET payload = ? WHERE fetch_id IN ("
        "SELECT f.id FROM leg_fetch f JOIN leg_query q ON q.id = f.query_id "
        f"WHERE {where})",
        (payload, *params),
    )


def outdate_format(directory: Path) -> None:
    """Mark every stored fetch as written in a format no longer read."""
    assert execute(
        directory, "UPDATE leg_fetch SET option_format = ?", (MIN_READABLE_FORMAT - 1,)
    )


def fetch_times(directory: Path) -> set[datetime]:
    """When the stored fetches happened."""
    return {
        datetime.fromtimestamp(seconds, UTC)
        for (seconds,) in query(directory, "SELECT fetched_at FROM leg_fetch")
    }


def age_rows(
    directory: Path,
    where: str = "1",
    params: tuple = (),
    by: timedelta = timedelta(days=2),
) -> None:
    """Move the fetches of the queries matching ``where`` back by ``by``.

    ``where`` is a condition on the columns of ``leg_query``.
    """
    changed = execute(
        directory,
        "UPDATE leg_fetch SET fetched_at = fetched_at - ? "
        f"WHERE query_id IN (SELECT id FROM leg_query WHERE {where})",
        (int(by.total_seconds()), *params),
    )
    assert changed, "no cache fetch matched"
