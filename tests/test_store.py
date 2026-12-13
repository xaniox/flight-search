"""The SQLite flight store: schema, statements, migration, TTL and failures.

Every test opens a real store in ``tmp_path`` with a fake clock and reads the
database with SQL of its own (``cache_db``) as a second oracle.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import stat
import sys
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from threading import Barrier, Event, Thread

import pytest
from cache_db import cache_file, corrupt_payloads, count, execute, query
from fake_flights import flight_leg, flight_option, use_provider

from flight_search import detail, store
from flight_search.combine import Itinerary
from flight_search.config import SearchSettings
from flight_search.fli_api import RequestBudget
from flight_search.leg_options import flight_airports
from flight_search.store import FareQuery, LegQuery, open_store, parse_duration
from flight_search.windows import HourBounds

HOUR = timedelta(hours=1)
DAY = date(2027, 3, 5)
RETURN_DAY = date(2027, 3, 7)
SETTINGS = SearchSettings()
NOW = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)

SQL_DIR = Path(store.__file__).with_name("sql")


def _query_names() -> list[str]:
    """The name of every statement in ``sql/queries/*.sql``, as aiosql reads it."""
    names = []
    for path in sorted((SQL_DIR / "queries").glob("*.sql")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(
            r"^--\s*name:\s*([A-Za-z_][\w-]*)", text, re.MULTILINE
        ):
            names.append(match.group(1).replace("-", "_"))
    return names


QUERY_NAMES = _query_names()


class Clock:
    """The store's clock; a test moves ``now``."""

    def __init__(self, now: datetime = NOW):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def leg_query(
    trip_origins=("FRA",),
    trip_destinations=("BCN",),
    day=DAY,
    direction="out",
    restrictions=None,
    settings=SETTINGS,
    **changes,
) -> LegQuery:
    return LegQuery(
        trip_origins,
        trip_destinations,
        day,
        direction,
        restrictions,
        settings,
        **changes,
    )


SINGLE = leg_query()
BATCH = leg_query(trip_destinations=("BCN", "GRO"))
LARGER = leg_query(trip_destinations=("BCN", "GRO", "REU"))
FARE = FareQuery(("FRA",), ("BCN",), DAY, RETURN_DAY, SETTINGS)


def _at(hour: int, minute: int = 0) -> datetime:
    return datetime(DAY.year, DAY.month, DAY.day, hour, minute)


# No aircraft, sold and operated by Lufthansa.
DIRECT = flight_option([flight_leg("FRA", "BCN", _at(7, 10))], 58.0)
# Two legs, a self-transfer, an aircraft, and a reported operator.
CONNECTING = flight_option(
    [
        replace(
            flight_leg("FRA", "MAD", _at(9), 150, ("IB", "Iberia"), "3101"),
            aircraft="Airbus A321neo",
        ),
        flight_leg(
            "MAD",
            "BCN",
            _at(13),
            75,
            ("IB", "Iberia"),
            "1950",
            operating=("I2", "Iberia Express"),
        ),
    ],
    91.0,
    self_transfer=True,
)
LATER = flight_option([flight_leg("FRA", "BCN", _at(18, 40))], 70.0)


def stored(flight_store, query):
    """The options of the newest readable fetch of ``query``, or None."""
    fetch = flight_store.latest_fetch(query)
    return None if fetch is None else flight_store.flights([fetch]).get(fetch.fetch_id)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def opened(tmp_path, clock):
    """Open stores in ``tmp_path`` with the fake clock; all closed at teardown."""
    stores = []

    def open_(directory=tmp_path, **options):
        options.setdefault("ttl", HOUR)
        options.setdefault("clock", clock)
        flight_store = open_store(directory, **options)
        stores.append(flight_store)
        return flight_store

    yield open_
    for flight_store in stores:
        flight_store.close()


def test_parse_duration():
    assert parse_duration("12h") == timedelta(hours=12)
    assert parse_duration("30m") == timedelta(minutes=30)
    assert parse_duration("45s") == timedelta(seconds=45)
    assert parse_duration("0") == timedelta(0)


# --- Every statement, every call site ----------------------------------------


class RecordingQueries:
    """Wraps ``store.QUERIES`` and counts the calls of each statement."""

    def __init__(self, queries):
        self._queries = queries
        self.calls: Counter[str] = Counter()

    def __getattr__(self, name):
        attribute = getattr(self._queries, name)
        if name not in QUERY_NAMES or not callable(attribute):
            return attribute

        def call(*args, **kwargs):
            result = attribute(*args, **kwargs)
            self.calls[name] += 1
            return result

        return call


def exercise(directory: Path, clock: Clock) -> None:
    """Every operation of the store once, against a real database."""
    flight_store = open_store(directory, ttl=HOUR, clock=clock)
    try:
        assert stored(flight_store, SINGLE) is None
        flight_store.put_leg(SINGLE, [DIRECT, CONNECTING])
        assert stored(flight_store, SINGLE) == (DIRECT, CONNECTING)
        flight_store.put_leg(BATCH, [])
        assert stored(flight_store, BATCH) == ()
        # Only the single fetch of BCN is an own entry, not the batch.
        singles = flight_store.single_fetches(BATCH, ("fli",))
        assert set(singles) == {"BCN"}
        assert set(singles["BCN"]) == {"fli"}
        assert singles["BCN"]["fli"].option_count == 2
        # The batch is a part of a larger query; neither is the single fetch
        # a part, nor a batch a part of itself.
        larger = leg_query(trip_destinations=("BCN", "GRO", "REU"))
        parts = flight_store.batch_parts(larger)
        assert set(parts) == {("BCN", "GRO")}
        assert parts["BCN", "GRO"].option_count == 0
        assert flight_store.batch_parts(BATCH) == {}
        overlapping = leg_query(trip_destinations=("BCN", "REU", "VLC"))
        assert flight_store.batch_parts(overlapping) == {}
        assert flight_store.roundtrip(FARE) == (False, None)
        flight_store.put_roundtrip(FARE, 120.0)
        assert flight_store.roundtrip(FARE) == (True, 120.0)
        # Imported here: the record types belong to the market history.
        from market_records import comparison

        flight_store.put_market_comparison(comparison())
    finally:
        flight_store.close()


def test_the_store_loads_the_statements_of_its_sql_files():
    assert QUERY_NAMES, f"no statement found in {SQL_DIR / 'queries'}"
    assert len(QUERY_NAMES) == len(set(QUERY_NAMES))
    for name in QUERY_NAMES:
        assert callable(getattr(store.QUERIES, name))


@pytest.mark.parametrize("name", QUERY_NAMES)
def test_every_statement_runs_against_a_real_database(
    name, tmp_path, clock, monkeypatch
):
    # A new statement no operation of the store reaches fails here until
    # ``exercise`` calls it with fitting parameters and checks its result.
    recording = RecordingQueries(store.QUERIES)
    monkeypatch.setattr(store, "QUERIES", recording)

    exercise(tmp_path, clock)

    assert recording.calls[name] >= 1


@pytest.mark.parametrize("name", QUERY_NAMES)
def test_store_py_calls_every_statement_at_exactly_one_place(name):
    source = Path(store.__file__).read_text(encoding="utf-8")

    assert len(re.findall(rf"\bQUERIES\.{re.escape(name)}\b", source)) == 1


# --- Migration and connection ------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_a_new_store_is_readable_by_its_user_only(tmp_path):
    directory = tmp_path / "flight-search"

    open_store(directory, ttl=HOUR).close()

    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(cache_file(directory).stat().st_mode) == 0o600


def test_the_migration_steps_are_numbered_from_0001_without_a_gap():
    # A step's version is its position in the sorted files, so a new file
    # that sorts before an existing step would renumber it (ADR 0017).
    prefixes = [step.name.split("_", 1)[0] for step in store.MIGRATIONS]

    assert prefixes == [f"{number:04d}" for number in range(1, len(prefixes) + 1)]


def test_a_migration_failing_halfway_changes_neither_version_nor_schema(
    tmp_path, monkeypatch
):
    open_store(tmp_path, ttl=HOUR).close()
    schema = query(tmp_path, "SELECT name FROM sqlite_master ORDER BY name")
    broken = tmp_path / "0002_broken.sql"
    broken.write_text(
        "CREATE TABLE half_done (x INTEGER);\nINSERT INTO no_such_table VALUES (1);\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(store, "MIGRATIONS", (*store.MIGRATIONS, broken))

    with pytest.raises(store.StoreError):
        open_store(tmp_path, ttl=HOUR)

    assert query(tmp_path, "PRAGMA user_version") == [(len(store.MIGRATIONS) - 1,)]
    assert query(tmp_path, "SELECT name FROM sqlite_master ORDER BY name") == schema


def test_open_waits_for_a_migration_in_progress_and_runs_no_step_twice(tmp_path):
    # Another connection migrates the empty file and holds BEGIN IMMEDIATE;
    # open_store waits and reads user_version again inside its transaction, so
    # it runs no step a second time ("table already exists").
    holder = sqlite3.connect(cache_file(tmp_path), autocommit=True)
    holder.execute("PRAGMA journal_mode=WAL")
    holder.execute("BEGIN IMMEDIATE")
    for step in store.MIGRATIONS:
        holder.executescript(step.read_text(encoding="utf-8"))
    holder.execute(f"PRAGMA user_version = {len(store.MIGRATIONS)}")
    outcome: dict[str, object] = {}
    returned = Event()

    def open_in_thread():
        try:
            outcome["store"] = open_store(
                tmp_path, ttl=HOUR, busy_timeout=timedelta(seconds=10)
            )
        except Exception as exc:  # noqa: BLE001 - reported by the assertion below
            outcome["error"] = exc
        returned.set()

    thread = Thread(target=open_in_thread)
    thread.start()
    try:
        assert not returned.wait(0.3), outcome
    finally:
        holder.execute("COMMIT")
        holder.close()
    thread.join(10)

    assert returned.is_set()
    assert "error" not in outcome, outcome
    outcome["store"].close()  # ty: ignore[missing-attribute]
    assert query(tmp_path, "PRAGMA user_version") == [(len(store.MIGRATIONS),)]


def test_a_fresh_store_turns_on_foreign_keys_wal_and_the_busy_timeout(
    tmp_path, monkeypatch
):
    connections = []
    real_connect = sqlite3.connect

    def spy(*args, **kwargs):
        connection = real_connect(*args, **kwargs)
        connections.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", spy)
    flight_store = open_store(
        tmp_path, ttl=HOUR, busy_timeout=timedelta(milliseconds=50)
    )
    monkeypatch.setattr(sqlite3, "connect", real_connect)
    try:
        [connection] = connections
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 50
        assert query(tmp_path, "PRAGMA journal_mode") == [("wal",)]
    finally:
        flight_store.close()


# --- Writing and reading a leg -----------------------------------------------


def test_put_leg_then_a_read_gives_the_same_options_in_the_same_order(opened):
    flight_store = opened()

    flight_store.put_leg(SINGLE, [CONNECTING, DIRECT])
    fetch = flight_store.latest_fetch(SINGLE)

    assert fetch is not None
    assert (fetch.fetched_at, fetch.option_count) == (NOW, 2)
    assert flight_store.flights([fetch]) == {fetch.fetch_id: (CONNECTING, DIRECT)}


def test_reads_count_nothing_writes_and_answers_count(opened):
    flight_store = opened()

    assert stored(flight_store, SINGLE) is None
    flight_store.put_leg(SINGLE, [DIRECT])
    assert stored(flight_store, SINGLE) == (DIRECT,)
    assert set(flight_store.single_fetches(BATCH, ("fli",))) == {"BCN"}
    flight_store.count(hit=True)
    flight_store.count(hit=False)

    stats = flight_store.stats
    assert (stats.hits, stats.misses, stats.writes) == (1, 1, 1)


@pytest.mark.parametrize(
    "written, read",
    [
        (
            leg_query(trip_origins=("STR", "FRA")),
            leg_query(trip_origins=("FRA", "STR")),
        ),
        (
            leg_query(trip_destinations=("gro", "BCN", "GRO")),
            leg_query(trip_destinations=("BCN", "GRO")),
        ),
        (leg_query(restrictions=HourBounds()), leg_query(restrictions=None)),
    ],
    ids=["origin-order", "case-and-duplicates", "empty-restrictions"],
)
def test_the_same_query_written_differently_is_one_identity(
    written, read, opened, tmp_path
):
    flight_store = opened()

    flight_store.put_leg(written, [DIRECT])

    assert stored(flight_store, read) == (DIRECT,)
    assert count(tmp_path, "leg_query") == 1


@pytest.mark.parametrize("offset, readable", [(-1, True), (1, False)])
def test_a_fetch_is_read_within_the_ttl_only_and_stays_stored(
    offset, readable, opened, clock, tmp_path
):
    flight_store = opened()
    flight_store.put_leg(SINGLE, [DIRECT])
    flight_store.put_leg(BATCH, [DIRECT])

    clock.now = NOW + HOUR + timedelta(seconds=offset)

    assert (stored(flight_store, SINGLE) is not None) is readable
    singles = flight_store.single_fetches(BATCH, ("fli",))
    assert set(singles) == ({"BCN"} if readable else set())
    parts = flight_store.batch_parts(LARGER)
    assert set(parts) == ({("BCN", "GRO")} if readable else set())
    assert count(tmp_path, "leg_fetch") == 2


def test_a_fetch_below_the_minimum_readable_format_is_not_read_and_stays(
    opened, tmp_path
):
    flight_store = opened()
    flight_store.put_leg(SINGLE, [DIRECT])
    flight_store.put_leg(BATCH, [DIRECT])
    assert store.OPTION_FORMAT >= store.MIN_READABLE_FORMAT
    older = store.MIN_READABLE_FORMAT - 1
    execute(tmp_path, "UPDATE leg_fetch SET option_format = ?", (older,))

    assert flight_store.latest_fetch(SINGLE) is None
    assert flight_store.single_fetches(BATCH, ("fli",)) == {}
    assert flight_store.batch_parts(LARGER) == {}
    assert count(tmp_path, "leg_fetch") == 2


def test_a_batch_part_is_its_newest_fetch(opened, clock):
    flight_store = opened()
    flight_store.put_leg(BATCH, [DIRECT])
    clock.now = NOW + timedelta(minutes=10)
    flight_store.put_leg(BATCH, [DIRECT, LATER])

    part = flight_store.batch_parts(LARGER)["BCN", "GRO"]

    assert (part.fetched_at, part.option_count) == (clock.now, 2)


def test_a_payload_the_adapter_rejects_is_left_out_with_a_log_line_but_its_fetch_is_listed(
    opened, tmp_path, caplog
):
    flight_store = opened()
    flight_store.put_leg(SINGLE, [DIRECT])
    corrupt_payloads(tmp_path)
    caplog.set_level(logging.DEBUG, logger="flight_search.store")

    assert stored(flight_store, SINGLE) is None
    # Only the metadata the estimate reads counts it as fresh; a run fetches
    # it again.
    assert flight_store.latest_fetch(SINGLE) is not None
    assert [r for r in caplog.records if r.name.startswith("flight_search.store")]


@pytest.mark.parametrize(
    "later", [timedelta(seconds=1), timedelta(0)], ids=["later", "same-second"]
)
def test_of_two_fetches_the_newer_one_is_read(later, opened, clock, tmp_path):
    flight_store = opened()
    flight_store.put_leg(SINGLE, [DIRECT])
    clock.now = NOW + later

    flight_store.put_leg(SINGLE, [LATER])

    assert stored(flight_store, SINGLE) == (LATER,)
    assert count(tmp_path, "leg_fetch") == 2


def test_put_leg_failing_after_the_first_option_row_leaves_no_new_fetch(
    opened, clock, tmp_path
):
    flight_store = opened()
    flight_store.put_leg(SINGLE, [DIRECT])
    execute(
        tmp_path,
        "CREATE TRIGGER fail_second_row BEFORE INSERT ON flight_option WHEN "
        "(SELECT count(*) FROM flight_option WHERE fetch_id = NEW.fetch_id) >= 1 "
        "BEGIN SELECT RAISE(ABORT, 'disk full in the middle of a fetch'); END",
    )
    clock.now = NOW + timedelta(seconds=5)

    with pytest.raises(store.StoreError):
        flight_store.put_leg(SINGLE, [LATER, CONNECTING])

    assert stored(flight_store, SINGLE) == (DIRECT,)
    assert count(tmp_path, "leg_fetch") == 1
    assert count(tmp_path, "flight_option") == 1


def _insert_leg_query(directory, provider, trip_destinations, direction, restrictions):
    """A leg_query row written by hand, without the columns SQLite derives."""
    execute(
        directory,
        "INSERT INTO leg_query (provider, trip_origins, trip_destinations, day,"
        " direction, restrictions, settings) VALUES (?, 'FRA', ?, ?, ?, ?, '{}')",
        (provider, trip_destinations, DAY.isoformat(), direction, restrictions),
    )


@pytest.mark.parametrize(
    "direction, trip_destinations, restrictions",
    [
        ("out", "BCN,GRO", "{}"),
        ("ret", "BCN,GRO", "{}"),
        ("out", "BCN", '{"earliest_departure":7}'),
    ],
    ids=["two-codes-out", "two-codes-ret", "window"],
)
def test_a_paid_fallback_is_one_destination_without_a_window(
    direction, trip_destinations, restrictions, opened, tmp_path
):
    opened()
    _insert_leg_query(tmp_path, "serpapi", "BCN", direction, "{}")

    with pytest.raises(sqlite3.IntegrityError):
        _insert_leg_query(
            tmp_path, "serpapi", trip_destinations, direction, restrictions
        )


def test_no_window_is_stored_as_an_empty_json_object_on_every_row(opened, tmp_path):
    flight_store = opened()
    window = HourBounds(earliest_departure=7)

    for written in (
        leg_query(),
        leg_query(restrictions=window),
        leg_query(provider="serpapi"),
    ):
        flight_store.put_leg(written, [DIRECT])

    extract = "json_extract(restrictions, '$.earliest_departure')"
    assert query(
        tmp_path, f"SELECT provider, restrictions, {extract} FROM leg_query ORDER BY id"
    ) == [
        ("fli", "{}", None),
        ("fli", '{"earliest_departure":7}', 7),
        ("serpapi", "{}", None),
    ]
    assert query(tmp_path, f"SELECT {extract} FROM option_view ORDER BY fetch_id") == [
        (None,),
        (7,),
        (None,),
    ]


def test_a_return_flight_and_a_oneway_batch_on_the_same_airports_stay_apart(
    opened, tmp_path
):
    # Back from Barcelona to Frankfurt and Stuttgart: one trip destination.
    back = LegQuery(
        trip_origins=("FRA", "STR"),
        trip_destinations=("BCN",),
        day=DAY,
        direction="ret",
        restrictions=None,
        settings=SETTINGS,
    )
    # One-way from Barcelona to Frankfurt and Stuttgart: two trip destinations.
    oneway = leg_query(trip_origins=("BCN",), trip_destinations=("FRA", "STR"))
    flight_store = opened()

    flight_store.put_leg(back, [DIRECT])

    assert back.single is True
    assert oneway.single is False
    assert flight_store.latest_fetch(oneway) is None
    assert flight_store.single_fetches(oneway, ("fli",)) == {}
    flight_store.put_leg(oneway, [LATER])
    assert count(tmp_path, "leg_query") == 2
    assert stored(flight_store, back) == (DIRECT,)


@pytest.mark.parametrize("direction", ["out", "ret"])
def test_leg_query_keeps_the_trip_sides_and_names_the_flight_airports(direction):
    trip_origins, trip_destinations = ("FRA", "STR"), ("BCN", "GRO")

    leg = LegQuery(trip_origins, trip_destinations, DAY, direction, None, SETTINGS)

    assert (leg.trip_origins, leg.trip_destinations) == (
        trip_origins,
        trip_destinations,
    )
    assert (tuple(leg.origins), tuple(leg.destinations)) == flight_airports(
        trip_origins, trip_destinations, direction
    )
    assert leg.provider == "fli"


@pytest.mark.parametrize("direction", ["out", "ret"])
@pytest.mark.parametrize(
    "trip_destinations, single",
    [(("BCN",), 1), (("BCN", "GRO"), 0)],
    ids=["one", "two"],
)
def test_leg_query_stores_the_trip_sides_and_generates_the_flight_airports(
    trip_destinations, single, direction, opened, tmp_path
):
    flight_store = opened()
    stored = ",".join(trip_destinations)
    flight_origins, flight_destinations = (
        ("FRA", stored) if direction == "out" else (stored, "FRA")
    )

    flight_store.put_leg(
        leg_query(trip_destinations=trip_destinations, direction=direction), [DIRECT]
    )

    assert query(
        tmp_path,
        "SELECT trip_origins, trip_destinations, origins, destinations, single"
        " FROM leg_query",
    ) == [("FRA", stored, flight_origins, flight_destinations, single)]


# --- Views for queries of your own -------------------------------------------

# A return batch in another market: back from Barcelona and Girona to Frankfurt.
MARKET = replace(SETTINGS, country="CH", currency="CHF")
RETURN_BATCH = leg_query(
    trip_destinations=("BCN", "GRO"), direction="ret", settings=MARKET
)
FROM_BCN = replace(
    flight_option([flight_leg("BCN", "FRA", _at(9))], 58.0), currency="CHF"
)
FROM_GRO = replace(
    flight_option([flight_leg("GRO", "FRA", _at(11))], 91.0), currency="CHF"
)


def test_option_view_names_market_currency_trip_sides_and_option_format(
    opened, tmp_path
):
    flight_store = opened()

    flight_store.put_leg(RETURN_BATCH, [FROM_BCN, FROM_GRO])

    assert query(
        tmp_path,
        "SELECT market, currency, trip_origins, trip_destinations, trip_destination,"
        " option_format FROM option_view ORDER BY position",
    ) == [
        ("CH", "CHF", "FRA", "BCN,GRO", code, store.OPTION_FORMAT)
        for code in ("BCN", "GRO")
    ]


def test_fetch_view_has_one_row_per_fetch_also_an_empty_one(opened, clock, tmp_path):
    flight_store = opened()
    flight_store.put_leg(RETURN_BATCH, [FROM_GRO, FROM_BCN])
    clock.now = NOW + timedelta(seconds=1)

    flight_store.put_leg(RETURN_BATCH, [])

    first, second = (
        row for (row,) in query(tmp_path, "SELECT id FROM leg_fetch ORDER BY id")
    )
    seconds = int(NOW.timestamp())
    query_columns = (
        "FRA",
        "BCN,GRO",
        "BCN,GRO",
        "FRA",
        DAY.isoformat(),
        "ret",
        "fli",
        0,
        "{}",
    )
    assert query(
        tmp_path,
        "SELECT trip_origins, trip_destinations, origins, destinations, day,"
        " direction, provider, single, restrictions, market, currency, fetch_id,"
        " fetched_at, fetched_utc, option_format, option_count, cheapest"
        " FROM fetch_view ORDER BY fetch_id",
    ) == [
        (
            *query_columns,
            "CH",
            "CHF",
            first,
            seconds,
            "2027-01-15 12:00:00",
            store.OPTION_FORMAT,
            2,
            58.0,
        ),
        (
            *query_columns,
            "CH",
            "CHF",
            second,
            seconds + 1,
            "2027-01-15 12:00:01",
            store.OPTION_FORMAT,
            0,
            None,
        ),
    ]
    [(settings,)] = query(tmp_path, "SELECT DISTINCT settings FROM fetch_view")
    assert json.loads(settings) == MARKET.cache_key()


# --- The comparison fare -----------------------------------------------------


def test_a_round_trip_without_a_fare_is_cached_as_asked(opened, monkeypatch, tmp_path):
    flight_store = opened()
    calls = []

    def no_fare(origins, destinations, day, restrictions, settings, **kwargs):
        calls.append((tuple(origins), tuple(destinations), day))
        return []

    use_provider(monkeypatch, no_fare)

    def fare():
        trip = Itinerary(
            city_key="BCN",
            city="Barcelona",
            country="Spain",
            city_codes=("BCN",),
            depart_date=DAY,
            return_date=RETURN_DAY,
            out=DIRECT,
            ret=DIRECT,
        )
        detail.add_roundtrip_comparison(
            [trip],
            origins=("FRA",),
            settings=SETTINGS,
            cache=flight_store,
            budget=RequestBudget(10),
        )
        return trip.roundtrip_price

    assert fare() is None
    assert fare() is None
    assert len(calls) == 1
    assert flight_store.roundtrip(FARE) == (True, None)
    assert query(tmp_path, "SELECT out_day, ret_day FROM roundtrip_fetch") == [
        (DAY.isoformat(), RETURN_DAY.isoformat())
    ]


# --- Store unavailable -------------------------------------------------------


@contextmanager
def newer_than_the_code(directory):
    connection = sqlite3.connect(cache_file(directory))
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA user_version = 99")
    connection.close()
    yield ["99"]


@contextmanager
def not_a_database(directory):
    cache_file(directory).write_bytes(b"not a database " * 100)
    # The advice to rename it names the sidecars too.
    yield ["file is not a database", "-wal", "-shm"]


@contextmanager
def locked_longer_than_the_busy_timeout(directory):
    open_store(directory, ttl=HOUR).close()
    holder = sqlite3.connect(cache_file(directory), autocommit=True)
    holder.execute("BEGIN IMMEDIATE")
    try:
        yield ["database is locked"]
    finally:
        holder.close()


@contextmanager
def without_permission(directory):
    if sys.platform == "win32" or os.geteuid() == 0:
        pytest.skip("file permissions do not stop this user")
    open_store(directory, ttl=HOUR).close()
    cache_file(directory).chmod(0)
    try:
        yield ["unable to open database file"]
    finally:
        cache_file(directory).chmod(0o600)


def _files(directory: Path) -> dict[str, tuple[int, int] | None]:
    # The -shm file is the shared-memory index every connection writes to.
    return {
        path.name: None
        if path.name.endswith("-shm")
        else (path.stat().st_size, path.stat().st_mtime_ns)
        for path in directory.iterdir()
    }


@pytest.mark.parametrize(
    "unusable",
    [
        newer_than_the_code,
        not_a_database,
        locked_longer_than_the_busy_timeout,
        without_permission,
    ],
    ids=["newer", "garbage", "locked", "no-permission"],
)
def test_an_unusable_cache_file_raises_with_path_and_cause_and_stays_as_it_is(
    unusable, tmp_path
):
    assert issubclass(store.StoreUnavailable, store.StoreError)
    with unusable(tmp_path) as causes:
        before = _files(tmp_path)

        with pytest.raises(store.StoreUnavailable) as raised:
            open_store(tmp_path, ttl=HOUR, busy_timeout=timedelta(milliseconds=50))

        assert _files(tmp_path) == before
    message = str(raised.value)
    assert str(cache_file(tmp_path)) in message
    for cause in causes:
        assert cause in message


# --- Concurrency -------------------------------------------------------------


def test_two_stores_writing_at_once_keep_both_fetches(opened, tmp_path):
    first, second = opened(), opened()
    # A read first: a transaction that reads before it writes gets SQLITE_BUSY
    # at once in WAL unless it starts with BEGIN IMMEDIATE.
    assert first.latest_fetch(SINGLE) is None
    assert second.latest_fetch(SINGLE) is None
    start = Barrier(2)
    errors = []

    def write(flight_store, legs):
        start.wait(5)
        try:
            for leg in legs:
                flight_store.put_leg(leg, [DIRECT])
        except Exception as exc:  # noqa: BLE001 - reported by the assertion below
            errors.append(exc)

    days = [DAY + timedelta(days=n) for n in range(20)]
    outbound = [leg_query(day=day) for day in days]
    back = [leg_query(day=day, direction="ret") for day in days]
    threads = [
        Thread(target=write, args=(first, outbound)),
        Thread(target=write, args=(second, back)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert errors == []
    assert count(tmp_path, "leg_fetch") == 40


def test_six_threads_writing_twenty_fetches_each_store_all_of_them(opened, tmp_path):
    flight_store = opened()
    errors = []

    def write(worker):
        try:
            for n in range(20):
                day = DAY + timedelta(days=worker * 20 + n)
                flight_store.put_leg(leg_query(day=day), [DIRECT])
        except Exception as exc:  # noqa: BLE001 - reported by the assertion below
            errors.append(exc)

    threads = [Thread(target=write, args=(worker,)) for worker in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert errors == []
    assert count(tmp_path, "leg_fetch") == 120


# --- Inactive store, location ------------------------------------------------


@pytest.mark.parametrize(
    "ttl, enabled", [(HOUR, False), (timedelta(0), True)], ids=["no-cache", "ttl-0"]
)
def test_an_inactive_store_opens_no_file_and_keeps_nothing(ttl, enabled, tmp_path):
    directory = tmp_path / "data"
    flight_store = open_store(directory, ttl=ttl, enabled=enabled)

    flight_store.put_leg(SINGLE, [DIRECT])
    flight_store.put_roundtrip(FARE, 120.0)

    assert flight_store.active is False
    assert flight_store.latest_fetch(SINGLE) is None
    assert flight_store.single_fetches(BATCH, ("fli",)) == {}
    assert flight_store.roundtrip(FARE) == (False, None)
    flight_store.close()
    assert not cache_file(directory).exists()


def test_an_active_store_keeps_its_file_in_the_given_directory(opened, tmp_path):
    directory = tmp_path / "chosen" / "cache"

    flight_store = opened(directory)

    assert flight_store.active is True
    assert cache_file(directory).is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="HOME decides only on POSIX")
def test_default_data_dir_follows_xdg_data_home_else_the_home_directory(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    expected = tmp_path / "home" / ".local" / "share" / "flight-search"
    assert store.default_data_dir() == expected

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert store.default_data_dir() == tmp_path / "data" / "flight-search"


def test_the_suite_keeps_the_data_directory_below_its_temp_directory(
    tmp_path_factory,
):
    # Else a test without --cache-dir would write fake prices into the real,
    # never pruned history (tests/conftest.py).
    assert store.default_data_dir().is_relative_to(tmp_path_factory.getbasetemp())
