"""The airports and the first query of the browser server under test."""

from dataclasses import replace
from datetime import date, timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from airport_factory import airport

from flight_search.airports import AirportInfo
from flight_search.config import EUROPE, Coordinate, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.oneway import OnewayError, OnewayQuery, prepare_oneway
from flight_search.roundtrip import RoundtripError, RoundtripQuery, prepare_roundtrip

# The tests' home coordinate, Karlsruhe city centre: where within_km counts from.
KARLSRUHE = Coordinate(49.013, 8.404)
# What the browser server knows without a list of its own.
AIRPORTS = (
    airport("FRA", municipality="Frankfurt"),
    airport("BCN", "ES", municipality="Barcelona"),
    airport("LIS", "PT", municipality="Lisbon"),
    airport("PMI", "ES", municipality="Palma"),
)


def roundtrip_query(**changes) -> RoundtripQuery:
    query = RoundtripQuery(
        start="2026-12-04",
        end="2026-12-13",
        depart_days=("fri",),
        return_days=("sun",),
        min_nights=2,
        max_nights=2,
        origins=("FRA",),
        destination=DestinationChoice(codes=("LIS",)),
        center=KARLSRUHE,
        settings=SearchSettings(),
        max_requests=20,
        max_candidates=3,
    )
    return replace(query, **changes)


def next_friday() -> date:
    """The first Friday at least two weeks ahead of today: the real day at import and
    in browser tests, the fixed day inside an integration test."""
    start = date.today() + timedelta(days=14)
    return start + timedelta(days=(4 - start.weekday()) % 7)


def weekend_query(start: date, *, weekends: int = 3, **changes) -> RoundtripQuery:
    """Fridays to Sundays in Europe over ``weekends`` weekends from ``start``."""
    values: dict[str, Any] = {
        "start": start.isoformat(),
        "end": (start + timedelta(days=7 * weekends - 5)).isoformat(),
        "destination": DestinationChoice(regions={"europe": EUROPE}),
        "settings": SearchSettings(currency="EUR"),
        "max_requests": 1,
        "max_candidates": 60,
        "per_city": 1,
        "concurrency": 1,
    }
    return roundtrip_query(**{**values, **changes})


TODAY = date(2026, 12, 1)


ONEWAY_TODAY = date(2027, 4, 1)


LISBON = AirportInfo(
    "LIS", "Lisbon Airport", "Lisbon", "PT", "large_airport", "EU", 38.77, -9.13
)


NINE_ORIGINS = ("FRA", "STR", "MUC", "BER", "HAM", "CGN", "DUS", "NUE", "LEJ")


FOURTEEN_ORIGINS = (
    *("LCA", "PFO", "FRA", "STR", "MUC", "BER", "HAM"),
    *("CGN", "DUS", "LHR", "CDG", "AMS", "FCO", "CIA"),
)


CATALOGUE = (
    airport("LCA", "CY", "AS"),
    airport("PFO", "CY", "AS"),
    airport("ATH", "GR", "EU"),
)


def roundtrip_error(today=TODAY, **changes) -> RoundtripError:
    """The error ``prepare_roundtrip`` raises for the query with ``changes``."""
    with pytest.raises(RoundtripError) as caught:
        prepare_roundtrip(
            roundtrip_query(**changes),
            today=today,
            airport_loader=Mock(return_value=(LISBON,)),
        )
    return caught.value


def oneway_error(today=ONEWAY_TODAY, **changes) -> OnewayError:
    """The error ``prepare_oneway`` raises for the query with ``changes``."""
    values: dict[str, Any] = {
        "origins": ("LCA", "PFO"),
        "start": "2027-04-16",
        "end": "2027-04-20",
        "destination": DestinationChoice(countries=frozenset({"GR"})),
    }
    values.update(changes)
    with pytest.raises(OnewayError) as caught:
        prepare_oneway(
            OnewayQuery(**values),
            today=today,
            airport_loader=lambda *, include_small: CATALOGUE,
        )
    return caught.value
