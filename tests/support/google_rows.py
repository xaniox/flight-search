"""Result rows as fli returns them, before ``fli_api`` converts them."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any


def provider_leg(
    origin: str,
    destination: str,
    when: datetime,
    airline: tuple[str, str] = ("LH", "Lufthansa"),
    **fields: Any,
) -> SimpleNamespace:
    """One flight of two hours. ``fields`` are those fli reports only at times,
    such as ``operating_airline``; an airline is a ``carrier``."""
    return SimpleNamespace(
        airline=carrier(*airline),
        flight_number="100",
        departure_airport=SimpleNamespace(name=origin),
        arrival_airport=SimpleNamespace(name=destination),
        departure_datetime=when,
        arrival_datetime=when + timedelta(hours=2),
        duration=120,
        **fields,
    )


def carrier(code: str, name: str) -> SimpleNamespace:
    """An airline of fli's catalogue: its code is the name, its name the value."""
    return SimpleNamespace(name=code, value=name)


def provider_result(
    *legs: SimpleNamespace, price: float | None = 50.0, **fields: Any
) -> SimpleNamespace:
    """A priced connection over ``legs``; ``fields`` as in ``provider_leg``."""
    return SimpleNamespace(
        legs=list(legs),
        price=price,
        currency="EUR",
        duration=sum(leg.duration for leg in legs),
        stops=len(legs) - 1,
        **fields,
    )


def provider_row(
    origin: str, destination: str, when: datetime, *, price: float | None = 50.0
) -> SimpleNamespace:
    """A direct flight at ``when``."""
    return provider_result(provider_leg(origin, destination, when), price=price)
