"""A deterministic, offline stand-in for the flight provider.

Tests fake the provider at the public functions of ``fli_api``:
``use_provider`` answers ``fli_api.detail_results`` (and through it
``fetch_leg``) and ``fli_api.roundtrip_price`` from one search callable that
returns ``FlightOption`` values. Only ``test_google_requests`` and
``test_provider_requests`` see provider rows.

The fake options depend only on the origins, the destinations and the day
(plus the return day of a round-trip search), never on the time restrictions:
like Google's permissive whole-hour bound, the fake also returns options that
the local window filter must drop. Every leg from an origin in
``ORIGIN_OFFSET`` to a foreign airport has a cheap 07:10 departure and a dearer
18:40 departure, so ``--depart-after 15`` (or 17) drops the cheap one. Every
leg back has a 10:15 and a 20:05 departure.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta

from flight_search import fli_api
from flight_search.combine import FlightOption, LegInfo

# Cheapest one-way base price per foreign airport; unknown codes cost 90.
BASE_PRICE = {
    "BCN": 58.0,
    "GRO": 55.0,
    "REU": 38.0,
    "LIS": 46.0,
    "FCO": 50.0,
    "CIA": 44.0,
    "PMI": 45.0,
    "AMS": 52.0,
}
ORIGIN_OFFSET = {"FRA": 0.0, "STR": 6.0}
AIRLINES = (("LH", "Lufthansa"), ("FR", "Ryanair"), ("VY", "Vueling"))


def use_provider(monkeypatch, search) -> None:
    """Answer the public provider functions of ``fli_api`` from ``search``.

    ``search(origins, destinations, day, restrictions, settings, *,
    return_date=None, top_n=1)`` returns ``FlightOption`` values; for a
    round trip each option's price is the whole trip's price.
    """

    def detail_results(origins, destinations, travel_date, restrictions, settings):
        return list(search(origins, destinations, travel_date, restrictions, settings))

    def roundtrip_price(origins, destinations, depart_date, return_date, settings):
        options = search(
            origins,
            destinations,
            depart_date,
            None,
            settings,
            return_date=return_date,
            top_n=1,
        )
        return min((float(option.price) for option in options), default=None)

    monkeypatch.setattr(fli_api, "detail_results", detail_results)
    monkeypatch.setattr(fli_api, "roundtrip_price", roundtrip_price)


def flight_leg(
    origin,
    destination,
    when: datetime,
    minutes: int = 120,
    airline=("LH", "Lufthansa"),
    number: str = "100",
    *,
    operating=None,
) -> LegInfo:
    """One leg; ``operating`` is an ``(code, name)`` pair or None for the seller."""
    return LegInfo(
        airline=airline[0],
        airline_name=airline[1],
        flight_number=str(number),
        origin=origin,
        destination=destination,
        departure=when.isoformat(),
        arrival=(when + timedelta(minutes=minutes)).isoformat(),
        duration=int(minutes),
        operating_airline=operating[0] if operating else "",
        operating_airline_reported=operating is not None,
    )


def flight_option(
    legs, price: float = 50.0, *, self_transfer: bool = False
) -> FlightOption:
    """An option over ``legs``, departing with the first and arriving with the last."""
    legs = tuple(legs)
    return FlightOption(
        price=float(price),
        currency="EUR",
        departure=legs[0].departure,
        arrival=legs[-1].arrival,
        stops=len(legs) - 1,
        duration=sum(leg.duration for leg in legs),
        legs=legs,
        self_transfer=self_transfer,
    )


def timed_leg(
    origin,
    destination,
    departure: str,
    arrival: str,
    airline=("LH", "Lufthansa"),
    number: str = "100",
    *,
    operating=None,
) -> LegInfo:
    """One leg between two local ISO times; the clock gives its duration."""
    start = datetime.fromisoformat(departure)
    minutes = (datetime.fromisoformat(arrival) - start) // timedelta(minutes=1)
    return flight_leg(
        origin, destination, start, minutes, airline, number, operating=operating
    )


def direct_flight(
    origin,
    destination,
    departure: str,
    arrival: str,
    price: float = 100.0,
    airline=("LH", "Lufthansa"),
    number: str = "100",
    *,
    operating=None,
) -> FlightOption:
    """A direct option between two local ISO times."""
    leg = timed_leg(
        origin, destination, departure, arrival, airline, number, operating=operating
    )
    return flight_option([leg], price)


def fake_option(origin, destination, price, when, slot) -> FlightOption:
    """A direct option whose airline, duration and number follow from the codes."""
    code_sum = sum(ord(ch) for ch in origin + destination)
    airline = AIRLINES[code_sum % len(AIRLINES)]
    minutes = 95 + code_sum % 60
    number = str(100 + code_sum % 800 + slot)
    return flight_option(
        [flight_leg(origin, destination, when, minutes, airline, number)], price
    )


def _at(day: date, hour: int, minute: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute)


def one_way_price(origin: str, destination: str, day: date) -> float:
    """The dearer of the two daily prices of a leg (the evening outbound)."""
    if origin in ORIGIN_OFFSET:
        start, foreign = origin, destination
    else:
        start, foreign = destination, origin
    swing = (day.toordinal() + sum(ord(ch) for ch in foreign)) % 5 * 9.0
    return BASE_PRICE.get(foreign, 90.0) + ORIGIN_OFFSET.get(start, 3.0) + swing


def _leg_rows(origin: str, destination: str, day: date) -> list[FlightOption]:
    price = one_way_price(origin, destination, day)
    if origin in ORIGIN_OFFSET:
        # The cheap early outbound lies outside a "depart after 15/17" window.
        return [
            fake_option(origin, destination, price - 12.0, _at(day, 7, 10), 0),
            fake_option(origin, destination, price, _at(day, 18, 40), 1),
        ]
    return [
        fake_option(origin, destination, price + 3.0, _at(day, 10, 15), 0),
        fake_option(origin, destination, price - 2.0, _at(day, 20, 5), 1),
    ]


def fake_detail_results(
    origins,
    destinations,
    travel_date,
    restrictions,
    settings,
    *,
    return_date=None,
    top_n=1,
):
    """The search behind ``use_provider``: one-way options, or for a
    ``return_date`` one option per pair priced for the whole round trip."""
    if return_date is not None:
        rows = []
        for origin in origins:
            for destination in destinations:
                price = (
                    one_way_price(origin, destination, travel_date)
                    + one_way_price(destination, origin, return_date)
                    - 9.0
                )
                rows.append(
                    fake_option(origin, destination, price, _at(travel_date, 9, 0), 2)
                )
        return rows
    rows = []
    for origin in origins:
        for destination in destinations:
            rows.extend(_leg_rows(origin, destination, travel_date))
    return rows


def empty_detail_results(*args, **kwargs):
    """Google answers every request without a single flight."""
    return []


def with_airline(option, code, name, *, price=None) -> FlightOption:
    """``option`` sold and operated by another airline, at ``price`` if given."""
    legs = tuple(
        replace(leg, airline=code, airline_name=name, operating_airline=code)
        for leg in option.legs
    )
    return replace(option, legs=legs, price=option.price if price is None else price)


FAILING_BATCH = frozenset({"LIS", "PMI"})


FAILING_DAY = date(2027, 3, 12)


def failing_batch_detail_results(
    origins,
    destinations,
    travel_date,
    restrictions,
    settings,
    *,
    return_date=None,
    top_n=1,
):
    """Like ``fake_detail_results``, but the outbound discovery batch of exactly
    LIS and PMI fails on 12 March 2027 (by codes and day, not by call order)."""
    if set(destinations) == FAILING_BATCH and travel_date == FAILING_DAY:
        raise RuntimeError("fake outage for this batch")
    return fake_detail_results(
        origins,
        destinations,
        travel_date,
        restrictions,
        settings,
        return_date=return_date,
        top_n=top_n,
    )
