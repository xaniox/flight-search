"""The airports and the first query of the browser server under test."""

from dataclasses import replace
from datetime import date, timedelta
from typing import Any

from airport_factory import airport

from flight_search.config import EUROPE, Coordinate, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.roundtrip import RoundtripQuery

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
