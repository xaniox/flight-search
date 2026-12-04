"""Each input error of the core names the query field it concerns.

LOG-DECISION-43: the core sets ``field`` (the attribute name of the query) on
the exception; ``None`` means the error concerns several fields.
"""

from datetime import date

import pytest
from search_inputs import FOURTEEN_ORIGINS, NINE_HOMES, oneway_error, roundtrip_error

from flight_search.config import SearchSettings
from flight_search.dates import DateError, count_date_pairs, expand_date_pairs
from flight_search.destinations import DestinationChoice

ALL_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"start": "04.12.2026"}, "start"),
        ({"end": "13.12.2026"}, "end"),
        ({"start": "2026-12-14", "end": "2026-12-13"}, "end"),
        ({"depart_days": ()}, "depart_days"),
        ({"return_days": ()}, "return_days"),
        ({"return_days": ("someday",)}, "return_days"),
        ({"min_nights": -1}, "min_nights"),
        ({"min_nights": 3, "max_nights": 1}, "max_nights"),
        ({"depart_after": "25:00"}, "depart_after"),
        ({"depart_before": "00:00"}, "depart_before"),
        ({"depart_after": "18:00", "depart_before": "10:00"}, "depart_before"),
        ({"return_depart_after": "noon"}, "return_depart_after"),
        ({"return_arrive_before": "00:00"}, "return_arrive_before"),
        ({"home": ()}, "home"),
        ({"home": NINE_HOMES}, "home"),
        ({"home": ("FRA", "XXQ")}, "home"),
        ({"destination": DestinationChoice(codes=("ZZZ",))}, "destination"),
    ],
    ids=[
        "bad-start",
        "bad-end",
        "start-after-end",
        "no-departure-day",
        "no-return-day",
        "unknown-return-day",
        "negative-min-nights",
        "max-below-min-nights",
        "bad-depart-after",
        "depart-before-midnight",
        "depart-window-empty",
        "bad-return-depart-after",
        "arrive-before-midnight",
        "no-home",
        "too-many-homes",
        "unknown-home",
        "no-destination",
    ],
)
def test_roundtrip_error_names_the_query_field(changes, field):
    assert roundtrip_error(**changes).field == field


def test_roundtrip_start_in_the_past_names_the_start():
    assert roundtrip_error(today=date(2026, 12, 5)).field == "start"


@pytest.mark.parametrize(
    "changes",
    [
        # Friday to Saturday: no Sunday return inside the range.
        {"end": "2026-12-05"},
        # More date pairs than one search builds (RoundtripDatePairError).
        {
            "end": "2036-12-04",
            "depart_days": ALL_DAYS,
            "return_days": ALL_DAYS,
            "min_nights": 0,
            "max_nights": 3000,
        },
    ],
    ids=["no-date-pairs", "too-many-date-pairs"],
)
def test_roundtrip_error_of_several_fields_names_none(changes):
    error = roundtrip_error(**changes)
    assert hasattr(error, "field")
    assert error.field is None


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"start": "2027-03-31", "end": "2027-04-02"}, "start"),
        ({"start": "16.04.2027"}, "start"),
        ({"end": "20.04.2027"}, "end"),
        ({"start": "2027-04-20", "end": "2027-04-16"}, "end"),
        ({"depart_days": ("someday",)}, "depart_days"),
        ({"depart_after": "25:00"}, "depart_after"),
        ({"depart_before": "00:00"}, "depart_before"),
        ({"depart_after": "18:00", "depart_before": "10:00"}, "depart_before"),
        ({"origins": ()}, "origins"),
        ({"origins": FOURTEEN_ORIGINS}, "origins"),
        ({"origins": ("LCA", "XXQ")}, "origins"),
    ],
    ids=[
        "start-in-the-past",
        "bad-start",
        "bad-end",
        "start-after-end",
        "unknown-weekday",
        "bad-depart-after",
        "depart-before-midnight",
        "depart-window-empty",
        "no-origin",
        "too-many-origins",
        "unknown-origin",
    ],
)
def test_oneway_error_names_the_query_field(changes, field):
    assert oneway_error(**changes).field == field


def test_oneway_error_without_destination_names_the_regions():
    assert oneway_error(countries=frozenset()).field == "regions"


@pytest.mark.parametrize(
    "changes",
    [
        {"start": "2027-04-16", "end": "2027-04-16", "depart_days": ("mon",)},
        {"settings": SearchSettings(cabin="LUXURY")},
    ],
    ids=["no-departure-day", "settings"],
)
def test_oneway_error_of_several_fields_names_none(changes):
    error = oneway_error(**changes)
    assert hasattr(error, "field")
    assert error.field is None


@pytest.mark.parametrize("build", [count_date_pairs, expand_date_pairs])
@pytest.mark.parametrize(
    ("start", "end", "min_nights", "max_nights", "field"),
    [
        (date(2026, 12, 14), date(2026, 12, 13), 2, 2, "end"),
        (date(2026, 12, 4), date(2026, 12, 13), -1, 2, "min_nights"),
        (date(2026, 12, 4), date(2026, 12, 13), 3, 1, "max_nights"),
    ],
    ids=["start-after-end", "negative-min-nights", "max-below-min-nights"],
)
def test_date_range_error_names_the_field(
    build, start, end, min_nights, max_nights, field
):
    with pytest.raises(DateError) as caught:
        build(start, end, frozenset({4}), frozenset({6}), min_nights, max_nights)
    assert caught.value.field == field
