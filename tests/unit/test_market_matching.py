"""Whether a market sells the very flight that is compared.

A unit test, because the rule has many cases: a codeshare is the same flight
under another number, and providers do not always report who operates it. A wrong
match would compare the prices of two different flights (ADR 0015).
"""

from __future__ import annotations

import pytest
from fake_markets import option
from market_records import DAY

from flight_search.market_compare import departure_hour_restriction, matches_physical


@pytest.mark.parametrize(
    ("target_kwargs", "candidate_kwargs", "expected"),
    [
        (
            {"airline": ("LH", "Lufthansa"), "operating": ("LH", "Lufthansa")},
            {"airline": ("UA", "United"), "number": "200"},
            True,
        ),
        ({}, {"hour": 19}, False),
        (
            {"airline": ("A3", "Aegean"), "operating": None},
            {"airline": ("A3", "Aegean"), "operating": None},
            True,
        ),
        (
            {"airline": ("A3", "Aegean"), "operating": None},
            {"airline": ("A3", "Aegean"), "number": "200", "operating": None},
            False,
        ),
        (
            {"airline": ("UA", "United"), "operating": ("LH", "Lufthansa")},
            {"airline": ("LH", "Lufthansa"), "operating": ("UA", "United")},
            False,
        ),
        (
            {"airline": ("A3", "Aegean"), "operating": None},
            {
                "airline": ("LH", "Lufthansa"),
                "number": "200",
                "operating": ("A3", "Aegean"),
            },
            True,
        ),
        (
            {"airline": ("A3", "Aegean"), "operating": None},
            {"airline": ("UA", "United"), "operating": ("LH", "Lufthansa")},
            False,
        ),
        ({}, {"destination": "FCO"}, False),
    ],
    ids=[
        "codeshare-operator",
        "different-time",
        "no-operator-same-row",
        "no-operator-different-number",
        "different-operators",
        "one-operator-matches-seller",
        "shared-number-not-operator",
        "different-route",
    ],
)
def test_a_market_offers_the_same_flight_also_under_another_number(
    target_kwargs, candidate_kwargs, expected
):
    target = option(DAY, **target_kwargs)
    candidate = option(DAY, **candidate_kwargs)

    assert matches_physical(target, candidate) is expected


def test_a_flight_just_after_midnight_is_searched_without_a_window():
    """Google takes no window that ends at hour 0."""
    assert departure_hour_restriction(option(hour=0)) is None
