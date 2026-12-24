"""Which stored answer counts for each airport of a request (ADR 0017, ADR 0005).

A unit test because the rule has many cases: stored answers of one airport and
of batches overlap, and their age decides. A wrong choice shows an old price
or costs a request, and neither shows in a result.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from cache_db import NOW, corrupt_payloads
from fake_flights import flight_leg, flight_option
from recorded_searches import Recorder

from flight_search import leg_options
from flight_search.config import SearchSettings
from flight_search.fli_api import RequestBudget
from flight_search.store import LegQuery

NINE = datetime(2027, 3, 5, 9)
CODES = {"W": "AGP", "X": "BCN", "Y": "GRO", "Z": "REU"}
LETTERS = {code: letter for letter, code in CODES.items()}
ASKED = "asked"


def leg(letters: str) -> LegQuery:
    codes = tuple(CODES[letter] for letter in letters)
    return LegQuery(("FRA",), codes, NINE.date(), "out", None, SearchSettings())


def flights(codes, price: float):
    return [flight_option([flight_leg("FRA", code, NINE)], price) for code in codes]


# Each stored answer: the second it came, the airports asked, and "empty" or
# "unreadable" when it brought no flights or cannot be read. Then the request,
# and per airport the number of the stored answer whose price it takes.
CASES = {
    "nothing-stored": ([], "XY", {"X": ASKED, "Y": ASKED}),
    "rest-of-a-batch": ([(0, "X")], "XYZ", {"X": 0, "Y": ASKED, "Z": ASKED}),
    "an-empty-own-answer-counts": (
        [(0, "X"), (0, "Y", "empty")],
        "XYZ",
        {"X": 0, "Z": ASKED},
    ),
    "a-batch-is-no-own-answer": ([(0, "XY")], "X", {"X": ASKED}),
    "newer-own": ([(0, "X"), (1, "X")], "X", {"X": 1}),
    "own-of-one-second-the-later-stored": ([(0, "X"), (0, "X")], "X", {"X": 1}),
    # The whole batch is stored.
    "batch-then-own": ([(0, "XYZ"), (1, "X")], "XYZ", {"X": 1, "Y": 0, "Z": 0}),
    "batch-and-own-of-one-second": (
        [(0, "XYZ"), (0, "X")],
        "XYZ",
        {"X": 1, "Y": 0, "Z": 0},
    ),
    "batch-then-empty-own": (
        [(0, "XYZ"), (1, "X", "empty")],
        "XYZ",
        {"X": 0, "Y": 0, "Z": 0},
    ),
    "own-then-batch": ([(0, "X"), (1, "XYZ")], "XYZ", {"X": 1, "Y": 1, "Z": 1}),
    "batch-then-own-and-rest": (
        [(0, "XYZ"), (1, "X"), (2, "YZ")],
        "XYZ",
        {"X": 1, "Y": 2, "Z": 2},
    ),
    "rest-of-the-second-of-the-batch": (
        [(0, "XYZ"), (0, "YZ"), (1, "X")],
        "XYZ",
        {"X": 2, "Y": 0, "Z": 0},
    ),
    "rest-older-than-the-batch": (
        [(0, "YZ"), (1, "XYZ"), (2, "X")],
        "XYZ",
        {"X": 2, "Y": 1, "Z": 1},
    ),
    "own-older-rest-newer-than-the-batch": (
        [(0, "X"), (1, "XYZ"), (2, "YZ")],
        "XYZ",
        {"X": 1, "Y": 2, "Z": 2},
    ),
    "newer-parts-with-an-airport-of-an-empty-own": (
        [(0, "XYZ"), (1, "X", "empty"), (2, "XY"), (3, "XZ")],
        "XYZ",
        {"X": 0, "Y": 2, "Z": 3},
    ),
    # Only batches of a part are stored.
    "newest-part": ([(0, "XY"), (1, "YZ")], "XYZ", {"X": 0, "Y": 1, "Z": 1}),
    "parts-of-one-second-the-later-stored": (
        [(0, "XY"), (0, "YZ")],
        "WXYZ",
        {"W": ASKED, "X": 0, "Y": 1, "Z": 1},
    ),
    "the-same-part-twice": (
        [(0, "XY"), (1, "XY")],
        "XYZ",
        {"X": 1, "Y": 1, "Z": ASKED},
    ),
    # What cannot be read counts as absent.
    "unreadable-own": (
        [(1, "X", "unreadable"), (0, "XYZ")],
        "XYZ",
        {"X": 1, "Y": 1, "Z": 1},
    ),
    "unreadable-batch": (
        [(0, "XYZ", "unreadable"), (1, "X")],
        "XYZ",
        {"X": 1, "Y": ASKED, "Z": ASKED},
    ),
    "unreadable-rest": (
        [(2, "YZ", "unreadable"), (0, "XYZ"), (1, "X")],
        "XYZ",
        {"X": 2, "Y": 1, "Z": 1},
    ),
}


@pytest.mark.parametrize(
    ("stored", "request_", "expected"), CASES.values(), ids=CASES.keys()
)
def test_each_airport_takes_its_newest_usable_answer_and_only_the_rest_is_asked(
    flight_store, clock, tmp_path, stored, request_, expected
):
    for number, (second, letters, *state) in enumerate(stored):
        clock.now = NOW + timedelta(seconds=second)
        query = leg(letters)
        codes = () if state == ["empty"] else query.trip_destinations
        flight_store.put_leg(query, flights(codes, number))
        if state == ["unreadable"]:
            # Spoils all there is, so an unreadable answer is stored first.
            assert number == 0
            corrupt_payloads(tmp_path)
    clock.now = NOW + timedelta(seconds=10)
    transport = Recorder(lambda _origins, codes, *_: flights(codes, 100))
    query = leg(request_)
    rest = [letter for letter, source in expected.items() if source == ASKED]

    def fetched():
        resolution = leg_options.fetch_leg_options(
            query,
            store=flight_store,
            budget=RequestBudget(None),
            transport=transport,
        )
        return sorted((LETTERS[o.destination], o.price) for o in resolution.options)

    if ["unreadable"] not in [state for _, _, *state in stored]:
        # The estimate reads no payload, so only a readable cache binds it.
        planned = leg_options.plan_leg(query, flight_store).rest
        assert planned == leg("".join(rest)).trip_destinations

    prices = fetched()

    assert prices == [
        (letter, 100 if source == ASKED else source)
        for letter, source in expected.items()
    ]
    assert transport.batches == ([leg("".join(rest)).trip_destinations] if rest else [])
    transport.calls.clear()
    assert fetched() == prices
    assert transport.calls == []
