"""What Google answers, before ``fli_api`` converts it: result rows as fli
returns them, and the body of a booking page's ``GetBookingResults``."""

from __future__ import annotations

import base64
import json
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


# What Google encodes in the price block: a message that nests the currency.
EUR_TOKEN = base64.urlsafe_b64encode(b"\x1a\x05\x1a\x03EUR").decode()
# Where the button of a vendor on Google's booking page posts its form.
CLICK_URL = "https://www.google.com/travel/clk/f"


def booking_row(
    code: str,
    name: str,
    price: float | None,
    *,
    direct: bool = False,
    fare: str | None = None,
    original: tuple[str, float] | None = None,
    click: list[Any] | None = None,
) -> list[Any]:
    """One vendor row by the positions of a booking answer, priced in euros.

    ``original`` is the amount the vendor charges in its own currency, ``click``
    the address and the form fields of its button.
    """
    row: list[Any] = [None] * 22
    row[0] = 0
    row[1] = [[code, name, None, direct]]
    row[3] = [["LH", "1126"]]
    row[5] = [f"www.{code.lower()}.example/...", None, click]
    row[7] = [[None, price] if price is not None else [], EUR_TOKEN]
    row[8] = [list(original)] if original is not None else None
    row[21] = [None, None, None, fare]
    return row


def booking_answer(*rows: list[Any]) -> str:
    """The body of a booking answer with these vendor ``rows``."""
    chunk = json.dumps([["wrb.fr", None, json.dumps([None, [list(rows)]])]])
    return f")]}}'\n\n{len(chunk) + 2}\n{chunk}\n"
