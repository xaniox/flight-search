"""Queries and their input errors for the tests of the error fields."""

from dataclasses import replace
from datetime import date
from typing import Any
from unittest.mock import Mock

import pytest
from airport_factory import airport

from flight_search.airports import AirportInfo
from flight_search.config import Coordinate, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.oneway import OnewayError, OnewayQuery, prepare_oneway
from flight_search.roundtrip import RoundtripError, RoundtripQuery, prepare_roundtrip

# The tests' home coordinate, Karlsruhe city centre: where within_km counts from.
KARLSRUHE = Coordinate(49.013, 8.404)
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
