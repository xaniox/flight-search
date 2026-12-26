"""The cache database as a history: its format, its steps and its rows.

A unit test because the harm would come late and cannot be undone: a changed
format misreads older prices, a broken migration step damages a file that is
never deleted, and most tables are only read by the user's own queries
(ADR 0017), so no search would show a wrong value.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import sys
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import MISSING, fields, replace
from datetime import datetime, timedelta
from uuid import UUID

import pytest
from cache_db import HOUR, NOW, cache_file, count, execute, query
from fake_flights import flight_leg, flight_option
from market_records import (
    ATTEMPT,
    DAY,
    FINISHED,
    OTHER_OUT,
    OUT,
    OUT_USD,
    PAGE_READ,
    RET,
    RETURN_DAY,
    SHOPPED,
    STARTED,
    UNREACHABLE,
    comparison,
    oneway_comparison,
    round_trip_comparison,
    with_leg,
)

from flight_search import store
from flight_search.combine import OPTION_ADAPTER, FlightOption, LegInfo
from flight_search.config import SearchSettings
from flight_search.store import FareQuery, LegQuery, open_store
from flight_search.windows import HourBounds

# --- The stored format -------------------------------------------------------

# Every field of the option payload at each OPTION_FORMAT. Raising the format
# adds an entry with the full list; an entry never changes afterwards.
PAYLOAD_FIELDS: dict[int, dict[str, str]] = {
    1: {
        "FlightOption.price": "float",
        "FlightOption.currency": "str",
        "FlightOption.departure": "str",
        "FlightOption.arrival": "str",
        "FlightOption.stops": "int",
        "FlightOption.duration": "int",
        "FlightOption.self_transfer": "bool",
        "FlightOption.legs": "tuple[LegInfo, ...]",
        "LegInfo.airline": "str",
        "LegInfo.airline_name": "str",
        "LegInfo.flight_number": "str",
        "LegInfo.origin": "str",
        "LegInfo.destination": "str",
        "LegInfo.departure": "str",
        "LegInfo.arrival": "str",
        "LegInfo.duration": "int",
        "LegInfo.aircraft": "str | None",
        "LegInfo.operating_airline": "str",
        "LegInfo.operating_airline_reported": "bool",
        "LegInfo.overnight": "bool",
    },
}

# Fields added since the current format whose default is right for every
# older fetch, each with the reason; emptied when the format is raised.
DEFAULT_RIGHT_FOR_OLDER: dict[str, str] = {}


PAYLOAD_HELP = """\
The stored option payload changed. Follow the rule above OPTION_FORMAT in
src/flight_search/store.py:
- A new field whose default is right for every older fetch: keep the format and
  add "Type.field": "<why the default is right>" to DEFAULT_RIGHT_FOR_OLDER.
- Any other change: raise OPTION_FORMAT and MIN_READABLE_FORMAT, add an entry
  with every current field to PAYLOAD_FIELDS, leave the older entries as they
  are and empty DEFAULT_RIGHT_FOR_OLDER."""

KEY_HELP = """\
Every field of a query belongs in its stored key (the identity of LegQuery and
FareQuery, SearchSettings.cache_key, restrictions_key). A changed key reads
older fetches as misses; a new key column needs a migration step."""


def test_the_payload_fields_match_the_option_format():
    """No older fetch is read with a wrong value."""
    # The fetch time lives in the fetch's row, not in the payload.
    current = {
        f"{kind.__name__}.{field.name}": field
        for kind in (FlightOption, LegInfo)
        for field in fields(kind)
        if (kind, field.name) != (FlightOption, "fetched_at")
    }
    recorded = PAYLOAD_FIELDS[store.OPTION_FORMAT]

    # An incompatible change raises both numbers: no older format is readable.
    assert store.MIN_READABLE_FORMAT == store.OPTION_FORMAT, PAYLOAD_HELP
    assert {
        name: str(field.type)
        for name, field in current.items()
        if name not in DEFAULT_RIGHT_FOR_OLDER
    } == recorded, PAYLOAD_HELP
    for name in DEFAULT_RIGHT_FOR_OLDER:
        field = current[name]
        assert (field.default, field.default_factory) != (MISSING, MISSING), name


def test_every_query_field_is_part_of_its_stored_key(tmp_path):
    """A field missing here would let two different searches share an answer; that
    a lookup compares them is in ``test_cache.py``."""
    settings = SearchSettings()
    window = HourBounds(6, 12, 8, 14)
    flight_store = open_store(tmp_path, ttl=HOUR)
    flight_store.put_leg(LegQuery(("FRA",), ("BCN",), DAY, "out", window, settings), [])
    flight_store.put_roundtrip(
        FareQuery(("FRA",), ("BCN",), DAY, RETURN_DAY, settings), None
    )
    flight_store.close()

    for table, kind in (("leg_query", LegQuery), ("roundtrip_fetch", FareQuery)):
        names = [field.name for field in fields(kind)]
        [row] = query(tmp_path, f"SELECT {', '.join(names)} FROM {table}")
        assert None not in row, KEY_HELP
        for value, part in zip(row, names, strict=True):
            if part in ("settings", "restrictions"):
                nested = SearchSettings if part == "settings" else HourBounds
                assert json.loads(value).keys() == {
                    field.name for field in fields(nested)
                }, KEY_HELP


# --- Migration and file ------------------------------------------------------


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


def insert(directory, table: str, **values) -> None:
    names, marks = ", ".join(values), ", ".join("?" * len(values))
    sql = f"INSERT INTO {table} ({names}) VALUES ({marks})"
    execute(directory, sql, tuple(values.values()))


def test_a_market_history_of_version_1_keeps_its_offers_without_an_original_amount(
    tmp_path, monkeypatch
):
    """Their original amounts are unknown; a new comparison is kept beside them."""
    with monkeypatch.context() as version_1:
        version_1.setattr(store, "MIGRATIONS", store.MIGRATIONS[:1])
        open_store(tmp_path, ttl=HOUR).close()
    leg = {"comparison_id": 1, "market": "DE", "direction": "out"}
    insert(
        tmp_path,
        "market_comparison",
        id=1,
        attempt_id="old",
        kind="oneway",
        status="done",
        thorough=0,
        started_at=1,
        finished_at=2,
        planned_markets=1,
        settings="{}",
        option_format=1,
        origin="FRA",
        destination="LIS",
        out_day=DAY.isoformat(),
        target_out="{}",
    )
    insert(
        tmp_path,
        "market_result",
        comparison_id=1,
        market="DE",
        name="Germany",
        status="priced",
        confirmation_status="full",
        vendor_eligible=1,
    )
    insert(
        tmp_path,
        "market_leg",
        **{**leg, "shopping_fetch_state": "received", "shopping_status": "priced"},
    )
    page = {**leg, "page_no": 1}
    insert(
        tmp_path, "market_vendor_page", **{**page, "finished_at": 2}, outcome="parsed"
    )
    for position, vendor, price in ((0, "Opodo", 99.0), (1, "Kiwi", 90.0)):
        insert(
            tmp_path,
            "market_vendor_offer",
            **{**page, "position": position, "vendor": vendor, "price": price},
            currency="EUR",
            airline_direct=0,
            chosen=position,
        )

    flight_store = open_store(tmp_path, ttl=HOUR)
    flight_store.put_market_comparison(round_trip_comparison())
    flight_store.close()

    assert query(tmp_path, "PRAGMA user_version") == [(len(store.MIGRATIONS),)]
    assert query(
        tmp_path,
        "SELECT vendor, price, currency, chosen, original_amount, original_currency"
        " FROM market_vendor_offer WHERE comparison_id = 1 ORDER BY position",
    ) == [("Opodo", 99.0, "EUR", 0, None, None), ("Kiwi", 90.0, "EUR", 1, None, None)]
    assert query(
        tmp_path,
        "SELECT c.attempt_id, r.market FROM market_comparison c"
        " LEFT JOIN market_roundtrip r ON r.comparison_id = c.id ORDER BY c.id",
    ) == [("old", None), (str(ATTEMPT), "DE")]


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

    with ThreadPoolExecutor(max_workers=1) as pool:
        opening = pool.submit(
            open_store, tmp_path, ttl=HOUR, busy_timeout=timedelta(seconds=10)
        )
        try:
            assert not wait([opening], timeout=0.3).done
        finally:
            holder.execute("COMMIT")
            holder.close()
        opening.result(timeout=10).close()

    assert query(tmp_path, "PRAGMA user_version") == [(len(store.MIGRATIONS),)]


@contextmanager
def locked_longer_than_the_busy_timeout(directory):
    open_store(directory, ttl=HOUR).close()
    holder = sqlite3.connect(cache_file(directory), autocommit=True)
    holder.execute("BEGIN IMMEDIATE")
    try:
        yield "database is locked"
    finally:
        holder.close()


@contextmanager
def without_permission(directory):
    if sys.platform == "win32" or os.geteuid() == 0:
        pytest.skip("file permissions do not stop this user")
    open_store(directory, ttl=HOUR).close()
    cache_file(directory).chmod(0)
    try:
        yield "unable to open database file"
    finally:
        cache_file(directory).chmod(0o600)


@pytest.mark.parametrize(
    "unusable",
    [locked_longer_than_the_busy_timeout, without_permission],
    ids=["locked", "no-permission"],
)
def test_a_file_that_cannot_be_opened_raises_with_its_path_and_cause(
    unusable, tmp_path
):
    """What a run does then is in ``integration/test_cache.py``."""
    with unusable(tmp_path) as cause, pytest.raises(store.StoreUnavailable) as raised:
        open_store(tmp_path, ttl=HOUR, busy_timeout=timedelta(milliseconds=50))

    assert str(cache_file(tmp_path)) in str(raised.value)
    assert cause in str(raised.value)


# --- The history of the fetches ----------------------------------------------

SETTINGS = SearchSettings(country="CH", currency="CHF")
NINE = datetime(DAY.year, DAY.month, DAY.day, 9)


def flight(origin: str, destination: str, price: float) -> FlightOption:
    option = flight_option([flight_leg(origin, destination, NINE)], price)
    return replace(option, currency="CHF")


def test_a_fetch_failing_after_its_first_flight_leaves_nothing_behind(
    flight_store, tmp_path
):
    single = LegQuery(("FRA",), ("BCN",), DAY, "out", None, SETTINGS)
    flight_store.put_leg(single, [flight("FRA", "BCN", 58)])
    execute(
        tmp_path,
        "CREATE TRIGGER fail_second_row BEFORE INSERT ON flight_option WHEN "
        "(SELECT count(*) FROM flight_option WHERE fetch_id = NEW.fetch_id) >= 1 "
        "BEGIN SELECT RAISE(ABORT, 'disk full in the middle of a fetch'); END",
    )

    with pytest.raises(store.StoreError):
        flight_store.put_leg(single, [flight("FRA", "BCN", price) for price in (1, 2)])

    assert count(tmp_path, "leg_fetch") == 1
    assert count(tmp_path, "flight_option") == 1


def test_the_views_name_what_was_asked_when_and_what_it_brought(
    flight_store, clock, tmp_path
):
    """``fetch_view`` and ``option_view`` are for the user's own queries
    (docs/behaviour.md)."""
    out = LegQuery(("STR", "FRA"), ("BCN",), DAY, "out", None, SETTINGS)
    back = LegQuery(("FRA",), ("GRO", "BCN"), RETURN_DAY, "ret", None, SETTINGS)
    flight_store.put_leg(out, [])
    clock.now = NOW + timedelta(seconds=1)
    flight_store.put_leg(back, [flight("GRO", "FRA", 91), flight("BCN", "FRA", 58)])

    asked = {
        "out": ("FRA,STR", "BCN", "FRA,STR", "BCN", DAY.isoformat(), "out", 1),
        "ret": ("FRA", "BCN,GRO", "BCN,GRO", "FRA", RETURN_DAY.isoformat(), "ret", 0),
    }
    market = ("fli", "{}", "CH", "CHF", store.OPTION_FORMAT)
    seconds = int(NOW.timestamp())
    columns = (
        "trip_origins, trip_destinations, origins, destinations, day, direction,"
        " single, provider, restrictions, market, currency, option_format,"
        " fetched_at, fetched_utc"
    )
    settings = json.dumps(SETTINGS.cache_key(), sort_keys=True, separators=(",", ":"))
    first = (*asked["out"], *market, seconds, "2027-01-15 12:00:00")
    second = (*asked["ret"], *market, seconds + 1, "2027-01-15 12:00:01")
    assert query(
        tmp_path,
        f"SELECT {columns}, option_count, cheapest, settings FROM fetch_view"
        " ORDER BY fetched_at",
    ) == [
        (
            *first,
            0,
            None,
            settings,
        ),
        (
            *second,
            2,
            58.0,
            settings,
        ),
    ]
    assert query(
        tmp_path,
        "SELECT market, currency, trip_origins, trip_destinations, trip_destination,"
        " price, option_format FROM option_view ORDER BY position",
    ) == [
        ("CH", "CHF", "FRA", "BCN,GRO", code, price, store.OPTION_FORMAT)
        for code, price in (("GRO", 91.0), ("BCN", 58.0))
    ]


# --- The history of the market comparisons ------------------------------------

OTHER_ATTEMPT = UUID("5d2c9a10-3e4f-4b6a-8c7d-0e1f2a3b4c5d")
ASKED, READ = SHOPPED.timestamp(), PAGE_READ.timestamp()


def market_flight(payload: str | None) -> FlightOption | None:
    return None if payload is None else OPTION_ADAPTER.validate_json(payload)


HEAD = (
    "attempt_id, kind, status, thorough, started_at, finished_at, planned_markets,"
    " json_extract(settings, '$.country'), json_extract(settings, '$.currency'),"
    " option_format, origin, destination, out_day, ret_day,"
    " error, shopping_error, vendor_error"
)
RESULT = (
    "market, name, status, shopping_total, confirmed_total, ranking_total,"
    " confirmation_status, vendor_eligible"
)
LEG = (
    "market, direction, departure_hour, shopping_fetch_state, shopping_finished_at,"
    " shopping_status, shopping_error, vendor_status, vendor_error"
)
PAGE = "market, direction, page_no, finished_at, outcome, error"
OFFER = (
    "market, direction, page_no, position, vendor, price, currency,"
    " airline_direct, fare_name, chosen"
)
PAIR_ROWS = {
    "market_comparison": [
        (str(ATTEMPT), "pair", "done", 1)
        + (STARTED.timestamp(), FINISHED.timestamp(), 5, "DE", "EUR")
        + (store.OPTION_FORMAT, "FRA", "LIS", DAY.isoformat(), RETURN_DAY.isoformat())
        + (None, "aborted", None)
    ],
    "market_result": [
        ("DE", "Germany", "priced", 200.0, 190.0, 190.0, "partial", 1),
        ("FR", "France", "failed", None, None, None, "none", 0),
        ("US", "United States", "currency_mismatch", None, None, None, "none", 0),
    ],
    "market_leg": [
        ("DE", "out", 18, "received", ASKED, "priced", None, "full", None),
        ("DE", "ret", 10, "received", ASKED, "priced", None, "partial", None),
        ("FR", "out", 18, "request_failed", ASKED, "failed", UNREACHABLE.error)
        + (None, None),
        ("FR", "ret", 10, "not_requested", None, "failed", "cancelled", None, None),
        ("US", "out", 18, "received", ASKED, "currency_mismatch", None, None, None),
        ("US", "ret", 10, "received", ASKED, "not_seen", None, None, None),
    ],
    "market_vendor_page": [
        ("DE", "out", 1, READ, "parsed", None),
        ("DE", "out", 2, READ, "parsed", None),
        ("DE", "ret", 1, READ, "parsed", None),
        ("DE", "ret", 2, READ, "failed", "RuntimeError: second context failed"),
    ],
    "market_vendor_offer": [
        ("DE", "out", 1, 0, "TAP", 95.0, "EUR", 1, "Basic", 0),
        ("DE", "out", 1, 1, "Opodo", 99.0, "EUR", 0, None, 0),
        ("DE", "out", 2, 0, "Kiwi", 90.0, "EUR", 0, None, 1),
        ("DE", "ret", 1, 0, "Opodo", 80.0, "USD", 0, None, 0),
    ],
}
PAIR_OPTIONS = [
    ("DE", "out", 0, "FRA", 85.0, "EUR", 0, OTHER_OUT),
    ("DE", "out", 1, "FRA", 100.0, "EUR", 1, OUT),
    ("DE", "ret", 0, "LIS", 100.0, "EUR", 1, RET),
    ("US", "out", 0, "FRA", 110.0, "USD", 1, OUT_USD),
]
ONEWAY_ROWS = {
    "market_comparison": [
        (str(ATTEMPT), "oneway", "error", 0)
        + (STARTED.timestamp(), FINISHED.timestamp(), 2, "DE", "EUR")
        + (store.OPTION_FORMAT, "FRA", "LIS", DAY.isoformat(), None)
        + ("broken", None, "blocked")
    ],
    "market_result": [("DE", "Germany", "priced", 100.0, None, 100.0, "none", 1)],
    "market_leg": [
        ("DE", "out", 18, "received", ASKED, "priced", None)
        + ("failed", "no booking response")
    ],
    "market_vendor_page": [("DE", "out", 1, READ, "no_response", None)],
    "market_vendor_offer": [],
}
ONEWAY_OPTIONS = [("DE", "out", 0, "FRA", 100.0, "EUR", 1, OUT)]


@pytest.mark.parametrize(
    ("record", "rows", "options", "targets"),
    [
        (comparison(), PAIR_ROWS, PAIR_OPTIONS, [OUT, RET]),
        (oneway_comparison(), ONEWAY_ROWS, ONEWAY_OPTIONS, [OUT, None]),
    ],
    ids=["pair", "oneway"],
)
def test_a_comparison_is_kept_with_every_answer_page_and_offer(
    flight_store, tmp_path, record, rows, options, targets
):
    """What the job observed is in the database, unshortened (ADR 0017)."""
    flight_store.put_market_comparison(record)

    columns = {
        "market_comparison": HEAD,
        "market_result": RESULT,
        "market_leg": LEG,
        "market_vendor_page": PAGE,
        "market_vendor_offer": OFFER,
    }
    assert {
        table: query(tmp_path, f"SELECT {names} FROM {table} ORDER BY 1, 2, 3, 4")
        for table, names in columns.items()
    } == rows
    stored = query(
        tmp_path,
        "SELECT market, direction, position, origin, price, currency, selected,"
        " payload FROM market_shopping_option ORDER BY 1, 2, 3",
    )
    assert [(*row[:7], market_flight(row[7])) for row in stored] == options
    [kept] = query(tmp_path, "SELECT target_out, target_ret FROM market_comparison")
    assert [market_flight(payload) for payload in kept] == targets


def test_a_round_trip_ticket_is_kept_with_every_load_and_offer(flight_store, tmp_path):
    """Beside the separate tickets, for the market that was checked; the kept
    ranking total is that of the better ticket."""
    flight_store.put_market_comparison(round_trip_comparison())

    totals = "market, confirmed_total, ranking_total"
    assert query(tmp_path, f"SELECT {totals} FROM market_result ORDER BY 1") == [
        ("DE", 190.0, 170.0),
        ("US", None, None),
    ]
    assert query(
        tmp_path, "SELECT market, vendor_status, vendor_error FROM market_roundtrip"
    ) == [("DE", "full", None)]
    assert query(
        tmp_path,
        "SELECT market, page_no, finished_at, outcome, error"
        " FROM market_roundtrip_page ORDER BY page_no",
    ) == [
        ("DE", 1, READ, "parsed", None),
        ("DE", 2, READ, "parsed", None),
        ("DE", 3, READ, "failed", "RuntimeError: third context failed"),
    ]
    assert query(
        tmp_path,
        "SELECT market, page_no, position, vendor, price, currency, airline_direct,"
        " fare_name, original_amount, original_currency, chosen"
        " FROM market_roundtrip_offer ORDER BY page_no, position",
    ) == [
        ("DE", 1, 0, "TAP", 185.0, "EUR", 1, "Basic", None, None, 0),
        ("DE", 2, 0, "Opodo", 175.0, "EUR", 0, None, None, None, 0),
        ("DE", 2, 1, "Kiwi", 170.0, "EUR", 0, None, 146.0, "GBP", 1),
    ]


TABLES = (
    "market_comparison",
    "market_result",
    "market_leg",
    "market_shopping_option",
    "market_vendor_page",
    "market_vendor_offer",
)
FAILED_PAGE_WITH_OFFERS = replace(
    comparison().markets[0].legs[1].pages[0], page_no=2, outcome="failed"
)


@pytest.mark.parametrize(
    ("leg", "changes"),
    [
        (1, {"direction": "out"}),
        (0, {"selected_position": 2}),
        (1, {"selected_position": None}),
        (1, {"pages": (FAILED_PAGE_WITH_OFFERS,)}),
        (0, {"chosen": None}),
        (1, {"chosen": (1, 0)}),
        # The database refuses the last insert.
        (0, None),
    ],
    ids=[
        "two-outbounds",
        "selected-is-missing",
        "priced-without-selected",
        "offer-on-a-failed-page",
        "full-without-chosen",
        "chosen-without-full",
        "failing-insert",
    ],
)
def test_a_comparison_is_kept_whole_or_not_at_all(flight_store, tmp_path, leg, changes):
    flight_store.put_market_comparison(comparison(attempt_id=OTHER_ATTEMPT))
    before = {table: count(tmp_path, table) for table in TABLES}
    record = comparison()
    if changes is None:
        execute(
            tmp_path,
            "CREATE TRIGGER fail_offers BEFORE INSERT ON market_vendor_offer"
            " BEGIN SELECT RAISE(ABORT, 'disk full at the last insert'); END",
        )
    else:
        record = with_leg(record, 0, leg, **changes)

    with pytest.raises(store.StoreError if changes is None else ValueError):
        flight_store.put_market_comparison(record)

    assert {table: count(tmp_path, table) for table in TABLES} == before
