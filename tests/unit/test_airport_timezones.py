"""A local time at an airport names one moment, or none if that is unsure.

A unit test because the rule has many cases of its own, codes and clock
changes, of which a search shows one at a time (ADR 0013); that a stay is
counted in such moments is in test_results_view.py.
"""

from datetime import UTC, datetime

import pytest

from flight_search.airport_timezones import utc_timestamp


@pytest.mark.parametrize(
    ("code", "utc_hour"),
    [
        ("FRA", 11),
        ("ATH", 10),
        ("LHR", 12),
        # The source has no entry for these, or another airport.
        ("HBE", 10),
        ("RUS", 1),
        ("OUI", 11),
        ("GOY", 5),
        ("ZZZ", None),
    ],
)
def test_noon_at_an_airport_follows_its_time_zone(code, utc_hour):
    noon = utc_timestamp("2027-01-15T12:00", code)
    if utc_hour is None:
        assert noon is None
    else:
        assert noon == datetime(2027, 1, 15, utc_hour, tzinfo=UTC).timestamp()


@pytest.mark.parametrize(
    ("local", "utc"),
    [
        ("2027-03-27T12:00", datetime(2027, 3, 27, 10, tzinfo=UTC)),
        ("2027-03-28T12:00", datetime(2027, 3, 28, 9, tzinfo=UTC)),
        ("2027-03-28T03:30", None),
        ("2027-10-31T03:30", None),
    ],
    ids=["winter", "summer", "skipped-hour", "hour-that-comes-twice"],
)
def test_a_clock_change_moves_a_moment_or_makes_it_unsure(local, utc):
    assert utc_timestamp(local, "ATH") == (utc and utc.timestamp())
