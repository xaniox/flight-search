"""One rule for run, lookup and estimate: what the cache answers for a leg query
and which trip destinations still need a request (ADR 0017, ADR 0005).

``leg_options.plan_leg`` decides on fetch metadata alone and is all the
estimate asks, ``leg_options.resolve`` reads the payloads of the chosen
fetches, and ``fetch_leg_options`` asks the transport only for the rest. Every test is offline: a recording transport
stands in for the provider and the store lives in ``tmp_path`` with a fake
clock.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime, timedelta

import pytest
from cache_db import corrupt_payloads, query
from fake_flights import flight_leg, flight_option

from flight_search import leg_options
from flight_search.config import SearchSettings
from flight_search.fli_api import RequestBudget
from flight_search.store import LegQuery, open_store

HOUR = timedelta(hours=1)
SECOND = timedelta(seconds=1)
DAY = date(2027, 3, 5)
NOW = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)
SETTINGS = SearchSettings()
HOME = ("FRA",)
W, X, Y, Z = "AGP", "BCN", "GRO", "REU"

# The price tells where a row came from.
SINGLE_PRICE, BATCH_PRICE, FETCHED_PRICE = 50.0, 80.0, 100.0
OTHER_PRICE = 90.0


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class Transport:
    """The provider: one row per trip destination, priced ``FETCHED_PRICE``."""

    def __init__(self, direction):
        self.direction = direction
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...], date]] = []

    def __call__(self, origins, destinations, day, restrictions, settings):
        self.calls.append((tuple(origins), tuple(destinations), day))
        trip = destinations if self.direction == "out" else origins
        return [row(code, self.direction, FETCHED_PRICE) for code in trip]


def row(code, direction, price):
    """One option between the home airport and ``code``, as the flight goes."""
    when = datetime(DAY.year, DAY.month, DAY.day, 9)
    origin, destination = (HOME[0], code) if direction == "out" else (code, HOME[0])
    return flight_option([flight_leg(origin, destination, when)], price)


def leg(codes, direction="out") -> LegQuery:
    return LegQuery(HOME, codes, DAY, direction, None, SETTINGS)


def rows(options, direction="out") -> Counter:
    """(trip destination, price) of each option, without order."""
    side = "destination" if direction == "out" else "origin"
    return Counter((getattr(option, side), option.price) for option in options)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def flight_store(tmp_path, clock):
    opened = open_store(tmp_path, ttl=HOUR, clock=clock)
    yield opened
    opened.close()


def cache(flight_store, codes, direction, price, *, empty=False):
    """Store a fetch of ``codes`` with one row per code, or an empty one."""
    options = [] if empty else [row(code, direction, price) for code in codes]
    flight_store.put_leg(leg(codes, direction), options)


def fetch(flight_store, query, transport, budget=None, **hooks):
    return leg_options.fetch_leg_options(
        query,
        store=flight_store,
        budget=budget or RequestBudget(None),
        transport=transport,
        **hooks,
    )


def single_rows(directory) -> list[tuple]:
    return query(
        directory,
        "SELECT origins, destinations, direction FROM leg_query WHERE single = 1",
    )


# --- Batch read with subtraction and reuse of the rest batch -----------------


@pytest.mark.parametrize("direction", ["out", "ret"])
def test_a_batch_asks_only_for_the_destinations_without_an_own_entry_and_then_nothing(
    direction, flight_store
):
    cache(flight_store, (X,), direction, SINGLE_PRICE)
    batch = leg((X, Y, Z), direction)
    transport = Transport(direction)

    assert leg_options.plan_leg(batch, flight_store).rest == (Y, Z)
    assert leg_options.resolve(batch, flight_store).rest == (Y, Z)
    first = fetch(flight_store, batch, transport)

    rest_flight = leg((Y, Z), direction)
    assert transport.calls == [(rest_flight.origins, rest_flight.destinations, DAY)]
    assert first.rest == ()
    assert rows(first.options, direction) == Counter(
        {(X, SINGLE_PRICE): 1, (Y, FETCHED_PRICE): 1, (Z, FETCHED_PRICE): 1}
    )

    assert leg_options.plan_leg(batch, flight_store).rest == ()
    assert leg_options.resolve(batch, flight_store).rest == ()
    second = fetch(flight_store, batch, transport)

    assert len(transport.calls) == 1
    assert rows(second.options, direction) == rows(first.options, direction)


@pytest.mark.parametrize("direction", ["out", "ret"])
@pytest.mark.parametrize(
    "empty, x_price",
    [(False, SINGLE_PRICE), (True, BATCH_PRICE)],
    ids=["rows", "empty"],
)
# A single of the same second as the batch is not older than it.
@pytest.mark.parametrize("later", [SECOND, timedelta(0)], ids=["later", "same-second"])
def test_a_cached_batch_takes_the_rows_of_a_later_non_empty_single_only(
    direction, empty, x_price, later, flight_store, clock
):
    cache(flight_store, (X, Y, Z), direction, BATCH_PRICE)
    clock.now = NOW + later
    cache(flight_store, (X,), direction, SINGLE_PRICE, empty=empty)
    batch = leg((X, Y, Z), direction)
    transport = Transport(direction)

    resolution = fetch(flight_store, batch, transport)

    assert transport.calls == []
    assert resolution.rest == ()
    assert rows(resolution.options, direction) == Counter(
        {(X, x_price): 1, (Y, BATCH_PRICE): 1, (Z, BATCH_PRICE): 1}
    )
    assert leg_options.plan_leg(batch, flight_store).rest == ()


def test_a_single_older_than_the_cached_batch_does_not_replace_its_rows(
    flight_store, clock
):
    cache(flight_store, (X,), "out", SINGLE_PRICE)
    clock.now = NOW + SECOND
    cache(flight_store, (X, Y, Z), "out", BATCH_PRICE)
    batch = leg((X, Y, Z))

    resolution = leg_options.resolve(batch, flight_store)

    assert resolution.rest == ()
    assert rows(resolution.options) == Counter(
        {(X, BATCH_PRICE): 1, (Y, BATCH_PRICE): 1, (Z, BATCH_PRICE): 1}
    )
    assert leg_options.plan_leg(batch, flight_store).rest == resolution.rest


@pytest.mark.parametrize(
    ("rest_after_batch", "unreadable", "rest_price"),
    [
        pytest.param(SECOND, False, FETCHED_PRICE, id="newer"),
        pytest.param(timedelta(0), False, BATCH_PRICE, id="same-second"),
        pytest.param(-SECOND, False, BATCH_PRICE, id="older"),
        pytest.param(SECOND, True, BATCH_PRICE, id="newer-unreadable"),
    ],
)
def test_a_cached_batch_gives_way_to_a_newer_batch_of_exactly_the_rest(
    rest_after_batch, unreadable, rest_price, flight_store, clock, tmp_path
):
    cache(flight_store, (X, Y, Z), "out", BATCH_PRICE)
    clock.now = NOW + SECOND
    cache(flight_store, (X,), "out", SINGLE_PRICE)
    clock.now = NOW + rest_after_batch
    cache(flight_store, (Y, Z), "out", FETCHED_PRICE)
    if unreadable:
        # The rest batch alone: the only batch without X.
        corrupt_payloads(
            tmp_path, where="single = 0 AND destinations NOT LIKE ?", params=(f"%{X}%",)
        )
    batch = leg((X, Y, Z))

    resolution = leg_options.resolve(batch, flight_store)

    assert resolution.rest == ()
    assert rows(resolution.options) == Counter(
        {(X, SINGLE_PRICE): 1, (Y, rest_price): 1, (Z, rest_price): 1}
    )
    assert leg_options.plan_leg(batch, flight_store).rest == ()


def test_a_newer_batch_of_part_of_the_rest_answers_after_a_run_with_a_shorter_ttl(
    tmp_path, clock
):
    # Day 0 the full batch; day 1 W alone; day 5 X alone and, with a TTL of
    # 12 hours, a rest batch of W, Y and Z. On day 6 the TTL of 30 days sees
    # own entries of W and X, so the rest is Y and Z, which only the day-5
    # batch of W, Y and Z holds, newer than the full batch.
    batch = leg((W, X, Y, Z))
    month = open_store(tmp_path, ttl=timedelta(days=30), clock=clock)
    cache(month, (W, X, Y, Z), "out", BATCH_PRICE)
    clock.now = NOW + timedelta(days=1)
    cache(month, (W,), "out", SINGLE_PRICE)
    clock.now = NOW + timedelta(days=5)
    cache(month, (X,), "out", SINGLE_PRICE)
    month.close()
    short = open_store(tmp_path, ttl=timedelta(hours=12), clock=clock)
    transport = Transport("out")
    fetch(short, batch, transport)
    short.close()
    rest_flight = leg((W, Y, Z))
    assert transport.calls == [(rest_flight.origins, rest_flight.destinations, DAY)]
    clock.now = NOW + timedelta(days=6)
    month = open_store(tmp_path, ttl=timedelta(days=30), clock=clock)

    resolution = leg_options.resolve(batch, month)

    assert resolution.rest == ()
    assert rows(resolution.options) == Counter(
        {
            (W, SINGLE_PRICE): 1,
            (X, SINGLE_PRICE): 1,
            (Y, FETCHED_PRICE): 1,
            (Z, FETCHED_PRICE): 1,
        }
    )
    assert leg_options.plan_leg(batch, month).rest == ()
    month.close()


@pytest.mark.parametrize(
    "parts",
    [
        pytest.param(((Y, Z),), id="rest-batch"),
        # Each part holds X too; its X rows are left out.
        pytest.param(((X, Y), (X, Z)), id="parts-with-x"),
    ],
)
@pytest.mark.parametrize(
    ("own_after_batch", "empty"),
    [(-SECOND, False), (SECOND, True)],
    ids=["own-older", "own-empty"],
)
def test_an_own_entry_that_does_not_replace_the_batch_keeps_its_batch_rows(
    parts, own_after_batch, empty, flight_store, clock
):
    cache(flight_store, (X, Y, Z), "out", BATCH_PRICE)
    clock.now = NOW + own_after_batch
    cache(flight_store, (X,), "out", SINGLE_PRICE, empty=empty)
    for step, codes in enumerate(parts, start=2):
        clock.now = NOW + step * SECOND
        cache(flight_store, codes, "out", FETCHED_PRICE)
    batch = leg((X, Y, Z))

    resolution = leg_options.resolve(batch, flight_store)

    assert resolution.rest == ()
    assert rows(resolution.options) == Counter(
        {(X, BATCH_PRICE): 1, (Y, FETCHED_PRICE): 1, (Z, FETCHED_PRICE): 1}
    )
    assert leg_options.plan_leg(batch, flight_store).rest == ()


# Between parts of one second, the one stored later wins.
@pytest.mark.parametrize("later", [SECOND, timedelta(0)], ids=["later", "same-second"])
@pytest.mark.parametrize(
    ("codes", "open_"),
    [((X, Y, Z), ()), ((W, X, Y, Z), (W,))],
    ids=["covered", "one-open"],
)
def test_without_the_batch_older_parts_answer_the_destinations_they_hold(
    later, codes, open_, flight_store, clock
):
    cache(flight_store, (X, Y), "out", BATCH_PRICE)
    clock.now = NOW + later
    cache(flight_store, (Y, Z), "out", OTHER_PRICE)
    clock.now = NOW + 2 * SECOND
    batch = leg(codes)
    transport = Transport("out")

    assert leg_options.plan_leg(batch, flight_store).rest == open_
    resolution = fetch(flight_store, batch, transport)

    assert transport.calls == ([(HOME, open_, DAY)] if open_ else [])
    expected = {(X, BATCH_PRICE): 1, (Y, OTHER_PRICE): 1, (Z, OTHER_PRICE): 1}
    expected.update({(code, FETCHED_PRICE): 1 for code in open_})
    assert rows(resolution.options) == Counter(expected)


def test_a_batch_whose_destinations_all_have_an_own_entry_sends_nothing(
    flight_store,
):
    # An empty fli entry is an own entry too: that destination was asked.
    cache(flight_store, (X,), "out", SINGLE_PRICE)
    cache(flight_store, (Y,), "out", SINGLE_PRICE)
    cache(flight_store, (Z,), "out", SINGLE_PRICE, empty=True)
    batch = leg((X, Y, Z))
    transport = Transport("out")

    assert leg_options.plan_leg(batch, flight_store).rest == ()
    resolution = fetch(flight_store, batch, transport)

    assert transport.calls == []
    assert resolution.rest == ()
    assert rows(resolution.options) == Counter(
        {(X, SINGLE_PRICE): 1, (Y, SINGLE_PRICE): 1}
    )


def test_a_rest_of_one_destination_is_fetched_alone_as_a_new_own_entry(
    flight_store, tmp_path
):
    cache(flight_store, (X,), "out", SINGLE_PRICE)
    cache(flight_store, (Y,), "out", SINGLE_PRICE)
    batch = leg((X, Y, Z))
    transport = Transport("out")
    budget = RequestBudget(None)
    hooks = []

    assert leg_options.plan_leg(batch, flight_store).rest == (Z,)
    resolution = fetch(
        flight_store,
        batch,
        transport,
        budget,
        before_acquire=lambda: hooks.append(("acquire", budget.used)),
        before_request=lambda: hooks.append(("request", budget.used)),
    )

    assert transport.calls == [(HOME, (Z,), DAY)]
    assert budget.used == 1
    # Both hooks run once, around the budget.
    assert hooks == [("acquire", 0), ("request", 1)]
    assert rows(resolution.options) == Counter(
        {(X, SINGLE_PRICE): 1, (Y, SINGLE_PRICE): 1, (Z, FETCHED_PRICE): 1}
    )
    assert ("FRA", Z, "out") in single_rows(tmp_path)
    assert leg_options.resolve(batch.for_destination(Z), flight_store).rest == ()


@pytest.mark.parametrize("direction", ["out", "ret"])
def test_batch_rows_never_become_an_own_entry(direction, flight_store, tmp_path):
    batch = leg((X, Y), direction)

    fetch(flight_store, batch, Transport(direction))

    assert single_rows(tmp_path) == []
    alone = batch.for_destination(X)
    assert alone == leg((X,), direction)
    assert leg_options.resolve(alone, flight_store).rest == (X,)
    assert leg_options.plan_leg(alone, flight_store).rest == (X,)


# --- A payload the adapter rejects -------------------------------------------


@pytest.mark.parametrize("codes", [(X,), (X, Y)], ids=["single", "batch"])
def test_an_unreadable_fresh_fetch_is_fetched_again_but_counts_as_fresh(
    codes, flight_store, tmp_path
):
    cache(flight_store, codes, "out", SINGLE_PRICE)
    corrupt_payloads(tmp_path)
    query_ = leg(codes)
    transport = Transport("out")

    assert leg_options.resolve(query_, flight_store).rest == codes
    # Only the plan the estimate asks counts it as fresh: it reads no payload.
    assert leg_options.plan_leg(query_, flight_store).rest == ()
    resolution = fetch(flight_store, query_, transport)

    assert transport.calls == [(HOME, codes, DAY)]
    assert rows(resolution.options) == Counter(
        {(code, FETCHED_PRICE): 1 for code in codes}
    )
    # The refetched answer is stored again and read in place of the old one.
    stored = leg_options.resolve(query_, flight_store)
    assert stored.rest == ()
    assert rows(stored.options) == rows(resolution.options)


@pytest.mark.parametrize(
    ("unreadable", "expected", "rest"),
    [
        pytest.param(
            "single = 1",
            {(X, BATCH_PRICE): 1, (Y, BATCH_PRICE): 1, (Z, BATCH_PRICE): 1},
            (),
            id="own-entry",
        ),
        pytest.param(
            "single = 0",
            {(X, SINGLE_PRICE): 1},
            (Y, Z),
            id="batch",
        ),
    ],
)
def test_one_unreadable_fetch_is_left_out_and_the_others_still_answer(
    unreadable, expected, rest, flight_store, clock, tmp_path
):
    cache(flight_store, (X, Y, Z), "out", BATCH_PRICE)
    clock.now += SECOND
    cache(flight_store, (X,), "out", SINGLE_PRICE)
    corrupt_payloads(tmp_path, where=unreadable)

    resolution = leg_options.resolve(leg((X, Y, Z)), flight_store)

    assert rows(resolution.options) == Counter(expected)
    assert resolution.rest == rest


# --- The lookup --------------------------------------------------------------


def test_the_lookup_answers_by_the_same_rule_and_counts_no_missing_entry(
    flight_store,
):
    batch = leg((X, Y, Z))

    assert leg_options.cached_leg_options(batch, flight_store) is None
    cache(flight_store, (X,), "out", SINGLE_PRICE)
    assert leg_options.cached_leg_options(batch, flight_store) is None
    cache(flight_store, (Y, Z), "out", BATCH_PRICE)

    assert rows(leg_options.cached_leg_options(batch, flight_store)) == Counter(
        {(X, SINGLE_PRICE): 1, (Y, BATCH_PRICE): 1, (Z, BATCH_PRICE): 1}
    )
    assert flight_store.stats.misses == 0
