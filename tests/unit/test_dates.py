"""The number of date pairs of a range, counted without building them, so a
range that is too long is refused at once. A unit test, because it is one rule
with many cases: weekdays, nights and edges of the range."""

from datetime import date

import pytest

from flight_search.dates import count_date_pairs, expand_date_pairs

ALL_DAYS = frozenset(range(7))
COUNT_CASES = [
    (date(2026, 11, 13), date(2026, 11, 30), {4}, {6}, 1, 4),
    (date(2026, 11, 13), date(2026, 11, 30), {3, 4}, {0, 6}, 2, 5),
    (date(2026, 11, 13), date(2026, 12, 20), ALL_DAYS, ALL_DAYS, 0, 3),
    (date(2026, 11, 13), date(2026, 11, 20), ALL_DAYS, ALL_DAYS, 0, 0),
    (date(2026, 11, 13), date(2026, 11, 20), {4}, {4}, 1, 100),
    (date(2026, 11, 13), date(2026, 11, 20), {4}, {6}, 30, 40),
    (date(2026, 11, 13), date(2026, 11, 13), ALL_DAYS, ALL_DAYS, 0, 3),
    (date(2026, 11, 13), date(2026, 11, 13), {4}, {4}, 1, 3),
    (date(2026, 11, 14), date(2026, 12, 1), {4}, {6}, 1, 4),
]


@pytest.mark.parametrize(
    ("start", "end", "depart", "ret", "min_nights", "max_nights"), COUNT_CASES
)
def test_count_date_pairs_equals_expanded_pairs(
    start, end, depart, ret, min_nights, max_nights
):
    args = (start, end, frozenset(depart), frozenset(ret), min_nights, max_nights)

    assert count_date_pairs(*args) == len(expand_date_pairs(*args))


def test_count_date_pairs_counts_a_huge_window_without_expanding_it():
    assert (
        count_date_pairs(
            date(2027, 1, 1), date(2035, 1, 1), ALL_DAYS, ALL_DAYS, 0, 3000
        )
        == 4_273_426
    )
