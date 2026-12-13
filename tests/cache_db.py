"""Direct SQL on the cache database of a test, the extra oracle of the store tests.

The store keeps ``cache.sqlite3`` in its directory (``store.open_store``).
These helpers read and age its rows with their own connection, so a test can
see what the store wrote and move a fetch back in time without a clock.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from pathlib import Path

CACHE_FILE = "cache.sqlite3"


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
