"""The age of a price: when its fetch happened and when it counts as stale.

A ``FlightOption`` carries ``fetched_at``: set on a read from the store to the
time of its fetch, and to the store's "now" on a fresh fetch. It is no part of
the flight's identity and not stored in the payload. A round trip carries the
older date of its two flights. A price older than ``stale_after`` is stale;
the defaults keep a hit for 30 days and call it stale after 24 hours.
Every test is offline, with the store in ``tmp_path`` and a fake clock.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from cache_db import query
from fake_flights import flight_leg, flight_option

from flight_search import leg_options
from flight_search.combine import Itinerary, is_stale, reduce_best
from flight_search.config import SearchSettings
from flight_search.fli_api import RequestBudget
from flight_search.store import (
    DEFAULT_CACHE_TTL,
    DEFAULT_STALE_AFTER,
    LegQuery,
    open_store,
    parse_duration,
)

DAY = date(2027, 3, 5)
NOW = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)
HOME = ("FRA",)
X, Y = "BCN", "GRO"


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def row(code, price=80.0, hour=9):
    return flight_option(
        [flight_leg(HOME[0], code, datetime(DAY.year, DAY.month, DAY.day, hour))],
        price,
    )


def leg(codes) -> LegQuery:
    return LegQuery.for_trip(HOME, codes, DAY, "out", None, SearchSettings())


class Transport:
    def __init__(self):
        self.calls = 0

    def __call__(self, origins, destinations, day, restrictions, settings):
        self.calls += 1
        return [row(code) for code in destinations]


def fetch(flight_store, codes, transport):
    return leg_options.fetch_leg_options(
        leg(codes), store=flight_store, budget=RequestBudget(None), transport=transport
    ).options


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def flight_store(tmp_path, clock):
    opened = open_store(tmp_path, ttl=parse_duration(DEFAULT_CACHE_TTL), clock=clock)
    yield opened
    opened.close()


def test_the_same_flight_fetched_at_two_times_is_one_flight():
    earlier = replace(row(X), fetched_at=NOW - timedelta(days=2))
    later = replace(row(X), fetched_at=NOW)

    assert earlier == later
    assert hash(earlier) == hash(later)
    assert len({earlier, later}) == 1
    assert len(reduce_best([earlier, later])) == 1


@pytest.mark.parametrize(("hours", "stale"), [(25, True), (23, False)])
def test_a_hit_older_than_stale_after_is_marked_with_the_time_of_its_fetch(
    flight_store, clock, hours, stale
):
    transport = Transport()
    fetch(flight_store, (X, Y), transport)
    clock.now = NOW + timedelta(hours=hours)

    options = fetch(flight_store, (X, Y), transport)

    assert transport.calls == 1
    assert {option.fetched_at for option in options} == {NOW}
    assert all(
        is_stale(
            option.fetched_at,
            now=clock(),
            stale_after=parse_duration(DEFAULT_STALE_AFTER),
        )
        is stale
        for option in options
    )


@pytest.mark.parametrize("enabled", [True, False], ids=["cache", "no-cache"])
def test_a_fresh_fetch_is_dated_now_and_is_not_stale(tmp_path, clock, enabled):
    flight_store = open_store(
        tmp_path, ttl=parse_duration(DEFAULT_CACHE_TTL), enabled=enabled, clock=clock
    )
    try:
        options = fetch(flight_store, (X, Y), Transport())
    finally:
        flight_store.close()

    assert options
    assert {option.fetched_at for option in options} == {NOW}
    assert not any(
        is_stale(option.fetched_at, now=NOW, stale_after=timedelta(hours=1))
        for option in options
    )


def test_an_own_entry_and_a_batch_each_carry_the_time_of_their_own_fetch(
    flight_store, clock
):
    flight_store.put_leg(leg((X,)), [row(X, price=50.0)])
    clock.now = NOW + timedelta(hours=3)
    flight_store.put_leg(leg((X, Y)), [row(X), row(Y)])
    clock.now = NOW + timedelta(hours=5)
    flight_store.put_leg(leg((X,)), [row(X, price=40.0)])

    options = leg_options.resolve(leg((X, Y)), flight_store).options

    assert {(option.destination, option.fetched_at) for option in options} == {
        (X, NOW + timedelta(hours=5)),
        (Y, NOW + timedelta(hours=3)),
    }


def test_the_stored_payload_carries_no_fetch_time(flight_store, tmp_path):
    flight_store.put_leg(leg((X,)), [replace(row(X), fetched_at=NOW)])

    [(payload,)] = query(tmp_path, "SELECT payload FROM flight_option")
    assert "fetched_at" not in json.loads(payload)


def test_a_price_without_a_fetch_time_is_never_stale():
    assert not is_stale(None, now=NOW, stale_after=timedelta(0))


def test_a_round_trip_carries_the_older_fetch_time_of_its_two_flights():
    older, newer = NOW - timedelta(hours=30), NOW - timedelta(hours=2)
    outbound = replace(row(X), fetched_at=newer)
    inbound = replace(
        flight_option(
            [flight_leg(X, HOME[0], datetime(2027, 3, 7, 20))],
            70.0,
        ),
        fetched_at=older,
    )

    trip = Itinerary(
        city_key=X,
        city="Barcelona",
        country="ES",
        city_codes=(X,),
        depart_date=DAY,
        return_date=date(2027, 3, 7),
        out=outbound,
        ret=inbound,
    )

    assert trip.fetched_at == older
    assert replace(trip, out=inbound, ret=outbound).fetched_at == older
