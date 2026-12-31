"""Searches against a fake provider that records every call.

``Recorder`` stands in for Google, ``flights_of`` is its answer from a table.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from fake_flights import (
    fake_detail_results,
    fixture_flight_number,
    flight_leg,
    flight_option,
    use_provider,
)

from flight_search.combine import FlightOption

# --- The recording provider --------------------------------------------------


class Recorder:
    """Stands in for the provider and records every call.

    ``answer`` takes the provider's arguments and returns the options; a test
    may replace it between two runs.
    """

    def __init__(self, answer=fake_detail_results):
        self.answer = answer
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...], date]] = []
        self._lock = threading.Lock()

    def __call__(self, origins, destinations, travel_date, *args, **kwargs):
        with self._lock:
            self.calls.append((tuple(origins), tuple(destinations), travel_date))
        return self.answer(origins, destinations, travel_date, *args, **kwargs)

    @property
    def batches(self) -> list[tuple[str, ...]]:
        """The destinations of each call."""
        return [codes for _, codes, _ in self.calls]

    @property
    def destinations(self) -> set[str]:
        return {code for codes in self.batches for code in codes}

    @property
    def days(self) -> set[date]:
        return {day for _, _, day in self.calls}


def recording(monkeypatch, answer=fake_detail_results) -> Recorder:
    """A ``Recorder`` behind the public provider functions of ``fli_api``."""
    recorder = Recorder(answer)
    use_provider(monkeypatch, recorder)
    return recorder


@dataclass(frozen=True)
class Row:
    """One flight of ``flights_of``: its price, local departure and stops."""

    price: float
    departs: str = "09:00"
    stops: int = 0


VIAS = ("IST", "VIE", "MUC")


def _row_option(origin: str, destination: str, day: date, row: Row) -> FlightOption:
    """The flight of ``row`` with two hours per leg and one hour between two."""
    points = [origin, *VIAS[: row.stops], destination]
    start = datetime.combine(day, time.fromisoformat(row.departs))
    service = (start.hour * 60 + start.minute) * (len(VIAS) + 1)
    legs = [
        flight_leg(
            points[index],
            points[index + 1],
            start + timedelta(hours=3 * index),
            number=fixture_flight_number(
                points[index], points[index + 1], service + index
            ),
        )
        for index in range(row.stops + 1)
    ]
    return flight_option(legs, price=row.price)


def flights_of(rows):
    """An answer for ``recording`` from a table; what it lacks has no flight.

    ``rows`` maps (origin, destination, day), or for flights from or to any
    airport (airport, day), to the ``Row`` of each flight.
    """

    def answer(origins, destinations, day, *_args, **_kwargs):
        return [
            _row_option(origin, destination, day, row)
            for origin in origins
            for destination in destinations
            for key in ((origin, destination, day), (destination, day), (origin, day))
            for row in rows.get(key, ())
        ]

    return answer


# --- City keys ---------------------------------------------------------------

BARCELONA = "metro:barcelona"
PALMA = "city:ES:palma"
LISBON = "city:PT:lisbon"
