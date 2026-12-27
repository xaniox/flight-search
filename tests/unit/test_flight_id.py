"""How a flight ID is read and which offer it stands for."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fake_flights import direct_flight

from flight_search.combine import one_offer_per_flight
from flight_search.flight_id import normalize_flight_id


@pytest.mark.parametrize(
    "destination",
    ["PMI", "FCO"],
    ids=["rescheduled", "number-reused-on-another-route"],
)
def test_a_repeated_flight_id_keeps_the_newest_fetch(destination):
    """A schedule change must not leave the old price selectable under that ID."""
    fetched_at = datetime(2027, 1, 15, 9, tzinfo=UTC)
    first = replace(
        direct_flight("FRA", "PMI", "2027-03-05T09:00", "2027-03-05T11:00"),
        fetched_at=fetched_at,
    )
    latest = replace(
        direct_flight(
            "FRA", destination, "2027-03-05T10:00", "2027-03-05T12:00", price=150
        ),
        fetched_at=fetched_at + timedelta(minutes=1),
    )

    for fetched in ([latest, first], [first, latest]):
        assert one_offer_per_flight(fetched) == [latest]


@pytest.mark.parametrize(
    ("typed", "canonical"),
    [
        ("lh0400@2027-03-05", "LH400@2027-03-05"),
        (
            "a300803@2027-03-05+oa00090@2027-03-06+lh0012",
            "A3803@2027-03-05+OA90@2027-03-06+LH12",
        ),
    ],
)
def test_typed_ids_normalize_airline_codes_and_flight_numbers(typed, canonical):
    """An alphanumeric airline code takes two characters before the number."""
    assert normalize_flight_id(typed) == canonical
