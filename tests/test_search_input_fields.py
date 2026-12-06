"""Each input error of the core names the query field it concerns and reads as
an English sentence.

The core sets ``field`` (the attribute name of the query) on
the exception; ``None`` means the error concerns several fields.
The web form shows the text at the field, the CLI prints the
same text. Each case checks the text together with its field, so a text stays
tied to its check.
"""

from datetime import date

import pytest
from search_inputs import FOURTEEN_ORIGINS, NINE_ORIGINS, oneway_error, roundtrip_error

from flight_search.config import SearchSettings
from flight_search.dates import DateError, count_date_pairs, expand_date_pairs
from flight_search.destinations import BrowserDestinationChoice, DestinationChoice

ALL_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAYS = "Use mon,tue,wed,thu,fri,sat,sun."
EMPTY_WINDOW = (
    "Departure window crosses midnight or is empty: 18:00–10:00. "
    "Windows must stay inside one day."
)


def field_and_text(error) -> tuple:
    return getattr(error, "field", "<no field>"), str(error)


@pytest.mark.parametrize(
    ("changes", "field", "text"),
    [
        ({"today": date(2026, 12, 5)}, "start", "Start date is in the past."),
        (
            {"start": "04.12.2026"},
            "start",
            "Invalid date '04.12.2026': expected YYYY-MM-DD",
        ),
        (
            {"end": "13.12.2026"},
            "end",
            "Invalid date '13.12.2026': expected YYYY-MM-DD",
        ),
        (
            {"start": "2026-12-14", "end": "2026-12-13"},
            "end",
            "End date is before the start date.",
        ),
        ({"depart_days": ()}, "depart_days", "At least one weekday is required."),
        ({"return_days": ()}, "return_days", "At least one weekday is required."),
        (
            {"return_days": ("someday",)},
            "return_days",
            f"Unknown weekday 'someday'. {WEEKDAYS}",
        ),
        ({"min_nights": -1}, "min_nights", "Min. nights must be 0 or more."),
        (
            {"min_nights": 3, "max_nights": 1},
            "max_nights",
            "Max. nights must not be less than min. nights.",
        ),
        (
            {"depart_after": "25:00"},
            "depart_after",
            "Invalid time '25:00': out of range",
        ),
        (
            {"depart_before": "00:00"},
            "depart_before",
            "A latest departure of 00:00 is not meaningful.",
        ),
        (
            {"depart_before": "00:30"},
            "depart_before",
            "A latest departure before 01:00 is not supported.",
        ),
        (
            {"depart_after": "18:00", "depart_before": "10:00"},
            "depart_before",
            EMPTY_WINDOW,
        ),
        (
            {"return_depart_after": "noon"},
            "return_depart_after",
            "Invalid time 'noon': expected HH or HH:MM",
        ),
        (
            {"return_arrive_before": "00:00"},
            "return_arrive_before",
            (
                "A latest arrival of 00:00 is not meaningful; "
                "use 23:59 for 'before midnight'."
            ),
        ),
        (
            {"return_arrive_before": "00:30"},
            "return_arrive_before",
            "A latest arrival before 01:00 is not supported.",
        ),
        ({"origins": ()}, "origins", "At least one origin airport is required."),
        (
            {"origins": NINE_ORIGINS},
            "origins",
            (
                "At most 8 origin airports can be searched at once; "
                "Google accepts 14 airports per request."
            ),
        ),
        ({"origins": ("FRA", "XXQ")}, "origins", "Unknown origin airport code XXQ."),
        (
            {"destination": DestinationChoice(codes=("ZZZ",))},
            "destination",
            "No destination airports selected.",
        ),
        # Friday to Saturday: no Sunday return inside the range.
        (
            {"end": "2026-12-05"},
            None,
            "No departure and return dates in the range match the weekdays and nights.",
        ),
        # More date pairs than one search builds (RoundtripDatePairError).
        (
            {
                "end": "2036-12-04",
                "depart_days": ALL_DAYS,
                "return_days": ALL_DAYS,
                "min_nights": 0,
                "max_nights": 3000,
            },
            None,
            (
                "Date pairs (6464154) exceed the limit (100000). "
                "Narrow the date range or the nights."
            ),
        ),
    ],
    ids=[
        "start-in-the-past",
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
        "depart-before-one",
        "depart-window-empty",
        "bad-return-depart-after",
        "arrive-before-midnight",
        "arrive-before-one",
        "no-origin",
        "too-many-origins",
        "unknown-origin",
        "no-destination",
        "no-date-pairs",
        "too-many-date-pairs",
    ],
)
def test_roundtrip_error_names_the_query_field_in_a_sentence(changes, field, text):
    assert field_and_text(roundtrip_error(**changes)) == (field, text)


@pytest.mark.parametrize(
    ("changes", "field", "text"),
    [
        (
            {"start": "2027-03-31", "end": "2027-04-02"},
            "start",
            "Start date is in the past.",
        ),
        (
            {"start": "16.04.2027"},
            "start",
            "Invalid date '16.04.2027': expected YYYY-MM-DD",
        ),
        (
            {"end": "20.04.2027"},
            "end",
            "Invalid date '20.04.2027': expected YYYY-MM-DD",
        ),
        (
            {"start": "2027-04-20", "end": "2027-04-16"},
            "end",
            "End date is before the start date.",
        ),
        (
            {"depart_days": ("someday",)},
            "depart_days",
            f"Unknown weekday 'someday'. {WEEKDAYS}",
        ),
        (
            {"depart_after": "25:00"},
            "depart_after",
            "Invalid time '25:00': out of range",
        ),
        (
            {"depart_before": "00:00"},
            "depart_before",
            "A latest departure of 00:00 is not meaningful.",
        ),
        (
            {"depart_after": "18:00", "depart_before": "10:00"},
            "depart_before",
            EMPTY_WINDOW,
        ),
        ({"origins": ()}, "origins", "At least one origin airport is required."),
        (
            {"origins": FOURTEEN_ORIGINS},
            "origins",
            "At most 13 origin airports can be searched at once.",
        ),
        ({"origins": ("LCA", "XXQ")}, "origins", "Unknown origin airport code XXQ."),
        (
            {"destination": BrowserDestinationChoice()},
            "destination",
            "No destination airports selected.",
        ),
        (
            {"start": "2027-04-16", "end": "2027-04-16", "depart_days": ("mon",)},
            None,
            "No departure day in the range matches the weekdays.",
        ),
        (
            {"settings": SearchSettings(cabin="LUXURY")},
            None,
            (
                "cabin: Invalid cabin_class value: 'LUXURY'. "
                "Valid values: ECONOMY, PREMIUM_ECONOMY, BUSINESS, FIRST"
            ),
        ),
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
        "no-destination",
        "no-departure-day",
        "settings",
    ],
)
def test_oneway_error_names_the_query_field_in_a_sentence(changes, field, text):
    assert field_and_text(oneway_error(**changes)) == (field, text)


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
