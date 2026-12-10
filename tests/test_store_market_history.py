"""The market history in the store: six tables, written once, never read.

Every test writes hand-built records (``market_records``) into a real store in
``tmp_path`` and reads the tables with SQL of its own (``cache_db``).
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import timedelta
from time import perf_counter
from uuid import UUID

import market_records
import pytest
from cache_db import cache_file, connect, count, execute, query
from market_records import (
    ATTEMPT,
    DAY,
    OTHER_OUT,
    OUT,
    OUT_USD,
    RET,
    RETURN_DAY,
    SETTINGS,
    comparison,
    with_leg,
)

from flight_search import leg_options, store
from flight_search.combine import OPTION_ADAPTER
from flight_search.store import LegQuery, open_store
from flight_search.windows import HourBounds

HOUR = timedelta(hours=1)
TABLES = (
    "market_comparison",
    "market_result",
    "market_leg",
    "market_shopping_option",
    "market_vendor_page",
    "market_vendor_offer",
)
OTHER_ATTEMPT = UUID("5d2c9a10-3e4f-4b6a-8c7d-0e1f2a3b4c5d")


@pytest.fixture
def flight_store(tmp_path):
    opened = open_store(tmp_path, ttl=HOUR)
    yield opened
    opened.close()


def counts(directory) -> dict[str, int]:
    return {table: count(directory, table) for table in TABLES}


def test_a_pair_comparison_fills_all_six_tables_in_order(flight_store, tmp_path):
    flight_store.put_market_comparison(comparison())

    [head] = query(
        tmp_path,
        "SELECT attempt_id, kind, status, thorough, planned_markets,"
        " json_extract(settings, '$.country'), json_extract(settings, '$.currency'),"
        " option_format, origin, destination, out_day, ret_day,"
        " error, shopping_error, vendor_error FROM market_comparison",
    )
    assert head == (
        str(ATTEMPT),
        "pair",
        "done",
        0,
        2,
        "DE",
        "EUR",
        store.OPTION_FORMAT,
        "FRA",
        "LIS",
        DAY.isoformat(),
        RETURN_DAY.isoformat(),
        None,
        None,
        None,
    )
    [(target_out, target_ret)] = query(
        tmp_path, "SELECT target_out, target_ret FROM market_comparison"
    )
    assert OPTION_ADAPTER.validate_json(target_out) == OUT
    assert OPTION_ADAPTER.validate_json(target_ret) == RET

    assert query(
        tmp_path,
        "SELECT market, name, status, shopping_total, confirmed_total,"
        " ranking_total, confirmation_status, vendor_eligible"
        " FROM market_result ORDER BY market",
    ) == [
        ("DE", "Germany", "priced", 200.0, 190.0, 190.0, "partial", 1),
        ("US", "United States", "currency_mismatch", None, None, None, "none", 0),
    ]
    assert query(
        tmp_path,
        "SELECT market, direction, departure_hour, shopping_fetch_state,"
        " shopping_status, vendor_status FROM market_leg ORDER BY market, direction",
    ) == [
        ("DE", "out", 18, "received", "priced", "full"),
        ("DE", "ret", 10, "received", "priced", "partial"),
        ("US", "out", 18, "received", "currency_mismatch", None),
        ("US", "ret", 10, "received", "not_seen", None),
    ]

    options = query(
        tmp_path,
        "SELECT market, direction, position, origin, price, currency, payload"
        " FROM market_shopping_option ORDER BY market, direction, position",
    )
    assert [row[:6] for row in options] == [
        ("DE", "out", 0, "FRA", 85.0, "EUR"),
        ("DE", "out", 1, "FRA", 100.0, "EUR"),
        ("DE", "ret", 0, "LIS", 100.0, "EUR"),
        ("US", "out", 0, "FRA", 110.0, "USD"),
    ]
    assert [OPTION_ADAPTER.validate_json(row[6]) for row in options] == [
        OTHER_OUT,
        OUT,
        RET,
        OUT_USD,
    ]
    assert query(
        tmp_path,
        "SELECT market, direction, position FROM market_shopping_option"
        " WHERE selected = 1 ORDER BY market, direction",
    ) == [("DE", "out", 1), ("DE", "ret", 0), ("US", "out", 0)]

    assert query(
        tmp_path,
        "SELECT market, direction, page_no, outcome, error FROM market_vendor_page"
        " ORDER BY market, direction, page_no",
    ) == [
        ("DE", "out", 1, "parsed", None),
        ("DE", "out", 2, "parsed", None),
        ("DE", "ret", 1, "parsed", None),
        ("DE", "ret", 2, "failed", "RuntimeError: second context failed"),
    ]
    assert query(
        tmp_path,
        "SELECT direction, page_no, position, vendor, price, currency,"
        " airline_direct, fare_name, chosen FROM market_vendor_offer"
        " ORDER BY direction, page_no, position",
    ) == [
        ("out", 1, 0, "TAP", 95.0, "EUR", 1, "Basic", 0),
        ("out", 1, 1, "Opodo", 99.0, "EUR", 0, None, 0),
        ("out", 2, 0, "Kiwi", 90.0, "EUR", 0, None, 1),
        ("ret", 1, 0, "Opodo", 80.0, "USD", 0, None, 0),
    ]


def foreign_direction(record):
    # The return leg of a pair market named as a second outbound.
    return with_leg(record, 0, 1, direction="out")


def position_missing(record):
    return with_leg(record, 0, 0, selected_position=2)


def offer_on_a_failed_page(record):
    failed = replace(
        market_records.GERMANY_RETURN_PAGES[1], offers=(market_records.offer("X", 1.0),)
    )
    pages = (market_records.GERMANY_RETURN_PAGES[0], failed)
    return with_leg(record, 0, 1, pages=pages)


def priced_without_selected(record):
    return with_leg(record, 0, 1, selected_position=None)


def full_without_chosen(record):
    return with_leg(record, 0, 0, chosen=None)


def chosen_without_full(record):
    return with_leg(record, 0, 1, chosen=(1, 0))


@pytest.mark.parametrize(
    "break_record",
    [
        foreign_direction,
        position_missing,
        offer_on_a_failed_page,
        priced_without_selected,
        full_without_chosen,
        chosen_without_full,
    ],
)
def test_an_invalid_record_writes_nothing_and_keeps_an_earlier_comparison(
    break_record, flight_store, tmp_path
):
    flight_store.put_market_comparison(comparison(attempt_id=OTHER_ATTEMPT))
    before = counts(tmp_path)

    # Either a check before the write (ValueError) or a store error keeps the
    # earlier comparison; the contract is that nothing is written, not which
    # error is raised.
    with pytest.raises((ValueError, store.StoreError)):
        flight_store.put_market_comparison(break_record(comparison()))

    assert counts(tmp_path) == before
    assert query(tmp_path, "SELECT attempt_id FROM market_comparison") == [
        (str(OTHER_ATTEMPT),)
    ]


def test_a_duplicate_attempt_id_fails_and_writes_nothing(flight_store, tmp_path):
    flight_store.put_market_comparison(comparison())
    before = counts(tmp_path)

    with pytest.raises(store.StoreError):
        flight_store.put_market_comparison(comparison())

    assert counts(tmp_path) == before


def test_a_failure_at_the_last_insert_rolls_the_whole_comparison_back(
    flight_store, tmp_path
):
    flight_store.put_market_comparison(comparison(attempt_id=OTHER_ATTEMPT))
    before = counts(tmp_path)
    execute(
        tmp_path,
        "CREATE TRIGGER fail_offers BEFORE INSERT ON market_vendor_offer"
        " WHEN NEW.comparison_id <> (SELECT min(id) FROM market_comparison)"
        " BEGIN SELECT RAISE(ABORT, 'disk full at the last insert'); END",
    )

    with pytest.raises(store.StoreError):
        flight_store.put_market_comparison(comparison())

    assert counts(tmp_path) == before


def test_deleting_a_head_with_foreign_keys_on_removes_all_its_rows(
    flight_store, tmp_path
):
    flight_store.put_market_comparison(comparison())
    flight_store.close()

    connection = connect(tmp_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DELETE FROM market_comparison")
    finally:
        connection.close()

    assert counts(tmp_path) == dict.fromkeys(TABLES, 0)


def test_a_comparison_in_the_own_market_is_no_hit_for_the_same_leg_query(
    flight_store, tmp_path
):
    # The market search of the own market has the identity of a single fetch
    # of the search: one origin, the target's hour as the window.
    flight_store.put_market_comparison(comparison())
    queries = [
        LegQuery(("FRA",), ("LIS",), DAY, "out", HourBounds(18, 18), SETTINGS),
        LegQuery(("LIS",), ("FRA",), RETURN_DAY, "ret", HourBounds(10, 10), SETTINGS),
    ]

    for leg_query in queries:
        assert flight_store.leg(leg_query) is None
        assert flight_store.fresh_destinations(leg_query) == frozenset()
        everything = leg_query.trip_destinations
        assert leg_options.resolve(leg_query, flight_store).rest == everything
        assert leg_options.missing_destinations(leg_query, flight_store) == everything
    assert count(tmp_path, "leg_query") == 0


def test_a_full_size_pair_comparison_is_written_in_one_transaction(
    tmp_path, monkeypatch, record_property
):
    connections = []
    real_connect = sqlite3.connect

    def spy(*args, **kwargs):
        connection = real_connect(*args, **kwargs)
        connections.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", spy)
    flight_store = open_store(tmp_path, ttl=HOUR)
    monkeypatch.setattr(sqlite3, "connect", real_connect)
    [connection] = connections
    empty_size = cache_file(tmp_path).stat().st_size
    record = market_records.full_size()
    statements: list[str] = []
    connection.set_trace_callback(statements.append)

    started = perf_counter()
    flight_store.put_market_comparison(record)
    seconds = perf_counter() - started
    connection.set_trace_callback(None)
    flight_store.close()

    assert counts(tmp_path) == {
        "market_comparison": 1,
        "market_result": 189,
        "market_leg": 378,
        "market_shopping_option": 3780,
        "market_vendor_page": 756,
        "market_vendor_offer": 7560,
    }
    verbs = [statement.split()[0].upper() for statement in statements]
    assert verbs.count("BEGIN") == 1
    assert verbs.count("COMMIT") == 1
    # A measurement for ADR 0017 and the pull request, never an assertion.
    size = cache_file(tmp_path).stat().st_size - empty_size
    record_property("market_history_bytes", size)
    record_property("market_history_write_seconds", round(seconds, 3))
    print(
        f"full-size market comparison: {sum(counts(tmp_path).values())} rows,"
        f" {size / 1_000_000:.2f} MB, written in {seconds:.3f} s"
    )
