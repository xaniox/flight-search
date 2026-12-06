"""Flight option normalisation, open-jaw combination and ranking."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import product
from typing import Any

from flight_search.windows import DepartureWindow, ReturnWindow


@dataclass(frozen=True, slots=True)
class LegInfo:
    airline: str
    airline_name: str
    flight_number: str
    origin: str
    destination: str
    departure: str
    arrival: str
    duration: int
    aircraft: str | None = None
    overnight: bool = False
    operating_airline: str = ""
    """IATA code of the operating airline; the selling ``airline`` when empty."""
    operating_airline_reported: bool = False
    """Whether the provider reported an operator instead of falling back to the seller."""

    def __post_init__(self) -> None:
        if not self.operating_airline:
            object.__setattr__(self, "operating_airline", self.airline)

    def to_dict(self) -> dict[str, Any]:
        return {
            "airline": self.airline,
            "airline_name": self.airline_name,
            "flight_number": self.flight_number,
            "origin": self.origin,
            "destination": self.destination,
            "departure": self.departure,
            "arrival": self.arrival,
            "duration": self.duration,
            "aircraft": self.aircraft,
            "operating_airline": self.operating_airline,
            "operating_airline_reported": self.operating_airline_reported,
            "overnight": self.overnight,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LegInfo:
        """Raises KeyError for a leg written before it carried its operator."""
        if "operating_airline" not in data:
            raise KeyError("operating_airline")
        values = {
            key: value
            for key, value in data.items()
            if key != "operating_airline_reported"
        }
        return cls(
            **values,
            operating_airline_reported=bool(
                data.get("operating_airline_reported", False)
            ),
        )


@dataclass(frozen=True, slots=True)
class FlightOption:
    """One bookable one-way itinerary."""

    price: float
    currency: str
    departure: str
    arrival: str
    stops: int
    duration: int
    legs: tuple[LegInfo, ...] = field(default_factory=tuple)
    self_transfer: bool = False

    @property
    def origin(self) -> str:
        return self.legs[0].origin if self.legs else ""

    @property
    def destination(self) -> str:
        return self.legs[-1].destination if self.legs else ""

    @property
    def signature(self) -> tuple[str, ...]:
        return tuple(
            f"{leg.airline}{leg.flight_number}@{leg.departure}" for leg in self.legs
        )

    @property
    def layovers(self) -> tuple[tuple[str, int], ...]:
        """Airport and minutes of each connection between two consecutive legs."""
        return tuple(
            (
                earlier.destination,
                int(
                    (
                        datetime.fromisoformat(later.departure)
                        - datetime.fromisoformat(earlier.arrival)
                    ).total_seconds()
                    // 60
                ),
            )
            for earlier, later in zip(self.legs, self.legs[1:])
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "price": self.price,
            "currency": self.currency,
            "departure": self.departure,
            "arrival": self.arrival,
            "stops": self.stops,
            "duration": self.duration,
            "self_transfer": self.self_transfer,
            "legs": [leg.to_dict() for leg in self.legs],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FlightOption:
        """Raise KeyError for missing self-transfer or operating airline data."""
        return cls(
            price=float(data["price"]),
            currency=data["currency"],
            departure=data["departure"],
            arrival=data["arrival"],
            stops=int(data["stops"]),
            duration=int(data["duration"]),
            legs=tuple(LegInfo.from_dict(leg) for leg in data.get("legs", [])),
            self_transfer=bool(data["self_transfer"]),
        )


def options_from_cache(cached: Any) -> list[FlightOption] | None:
    """The cached options, or None when the entry is absent or unreadable.

    An entry written in an older shape is unreadable, so the caller fetches
    afresh instead of using it.
    """
    if not isinstance(cached, list):
        return None
    try:
        return [FlightOption.from_dict(item) for item in cached]
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def filter_departures(
    options: Iterable[FlightOption], window: DepartureWindow
) -> list[FlightOption]:
    if not window.active:
        return list(options)
    return [
        option
        for option in options
        if window.matches(datetime.fromisoformat(option.departure))
    ]


def filter_return_legs(
    options: Iterable[FlightOption],
    window: ReturnWindow,
    return_date: date,
) -> list[FlightOption]:
    if not window.active:
        return list(options)
    return [
        option
        for option in options
        if window.matches(
            datetime.fromisoformat(option.departure),
            datetime.fromisoformat(option.arrival),
            return_date,
        )
    ]


def matches_airlines(
    option: FlightOption, airlines: frozenset[str], allow_codeshare: bool
) -> bool:
    """Whether every leg is sold, and unless ``allow_codeshare`` also operated,
    by one of ``airlines``; an empty ``airlines`` lets every option pass."""
    if not airlines:
        return True
    return all(
        leg.airline in airlines
        and (allow_codeshare or leg.operating_airline in airlines)
        for leg in option.legs
    )


def filter_airlines(
    options: Iterable[FlightOption], airlines: frozenset[str], allow_codeshare: bool
) -> list[FlightOption]:
    return [
        option
        for option in options
        if matches_airlines(option, airlines, allow_codeshare)
    ]


def reduce_best(options: Iterable[FlightOption]) -> dict[tuple[str, str], FlightOption]:
    """Cheapest option per (origin, destination) airport pair.

    The two legs are separate tickets, so for a given airport pairing the
    optimal total is always the cheapest outbound plus the cheapest return.
    """
    best: dict[tuple[str, str], FlightOption] = {}
    for option in options:
        key = (option.origin, option.destination)
        current = best.get(key)
        if current is None or option_rank(option) < option_rank(current):
            best[key] = option
    return best


def option_rank(option: FlightOption) -> tuple[float, int, int, str]:
    """The core rank of one option: price, then stops, duration and departure."""
    return (option.price, option.stops, option.duration, option.departure)


@dataclass(slots=True)
class Itinerary:
    city_key: str
    city: str
    country: str
    city_codes: tuple[str, ...]
    depart_date: date
    return_date: date
    out: FlightOption
    ret: FlightOption
    roundtrip_price: float | None = None
    booking_url: str | None = None
    outbound_url: str | None = None
    return_url: str | None = None

    @property
    def total(self) -> float:
        return self.out.price + self.ret.price

    @property
    def sort_key(self) -> tuple[float, int, date, date]:
        """Total price, then the stops of both directions, then the dates."""
        return (
            self.total,
            self.out.stops + self.ret.stops,
            self.depart_date,
            self.return_date,
        )

    @property
    def nights(self) -> int:
        return (self.return_date - self.depart_date).days

    @property
    def open_jaw_home(self) -> bool:
        return self.out.origin != self.ret.destination

    @property
    def open_jaw_destination(self) -> bool:
        return self.out.destination != self.ret.origin

    @property
    def open_jaw_label(self) -> str:
        if self.open_jaw_home and self.open_jaw_destination:
            return "both"
        if self.open_jaw_home:
            return "home"
        if self.open_jaw_destination:
            return "dest"
        return ""

    @property
    def roundtrip_delta(self) -> float | None:
        if self.roundtrip_price is None:
            return None
        return self.total - self.roundtrip_price

    def to_dict(self) -> dict[str, Any]:
        return {
            "city": self.city,
            "country": self.country,
            "depart_date": self.depart_date.isoformat(),
            "return_date": self.return_date.isoformat(),
            "nights": self.nights,
            "total": round(self.total, 2),
            "currency": self.out.currency,
            "open_jaw": {
                "home": self.open_jaw_home,
                "destination": self.open_jaw_destination,
                "label": self.open_jaw_label,
            },
            "outbound": direction_dict(self.out),
            "return": direction_dict(self.ret),
            "roundtrip_price": self.roundtrip_price,
            "roundtrip_delta": self.roundtrip_delta,
            "booking_url": self.booking_url,
            "outbound_url": self.outbound_url,
            "return_url": self.return_url,
        }


def direction_dict(option: FlightOption) -> dict[str, Any]:
    """The option's dict plus its segment count and connections, before its legs.

    Both are derived here at output time, so the stored option format
    (``FlightOption.to_dict``, also the cache payload) does not change for them.
    """
    data = option.to_dict()
    legs = data.pop("legs")
    data["segments"] = len(option.legs)
    data["layovers"] = [
        {"airport": airport, "minutes": minutes} for airport, minutes in option.layovers
    ]
    data["legs"] = legs
    return data


def _best_compatible_pairs(
    outbound_options: Iterable[FlightOption],
    return_options: Iterable[FlightOption],
    compatible: Callable[[FlightOption, FlightOption], bool],
) -> Iterable[tuple[FlightOption, FlightOption]]:
    best: dict[tuple[str, str, str, str], tuple[FlightOption, FlightOption]] = {}

    def rank(pair: tuple[FlightOption, FlightOption]) -> tuple:
        out, back = pair
        return (
            out.price + back.price,
            out.stops + back.stops,
            out.duration + back.duration,
            option_rank(out),
            option_rank(back),
        )

    for out, back in product(outbound_options, return_options):
        if compatible(out, back):
            key = (out.origin, out.destination, back.origin, back.destination)
            previous = best.get(key)
            if previous is None or rank((out, back)) < rank(previous):
                best[key] = (out, back)
    return best.values()


def combine_itineraries(
    *,
    city_key: str,
    city: str,
    country: str,
    city_codes: tuple[str, ...],
    depart_date: date,
    return_date: date,
    outbound_options: Iterable[FlightOption],
    return_options: Iterable[FlightOption],
    compatible: Callable[[FlightOption, FlightOption], bool] | None = None,
) -> list[Itinerary]:
    if compatible is None:
        combinations = product(
            reduce_best(outbound_options).values(), reduce_best(return_options).values()
        )
    else:
        all_outbound, all_return = tuple(outbound_options), tuple(return_options)
        best_pairs = tuple(
            product(
                reduce_best(all_outbound).values(), reduce_best(all_return).values()
            )
        )
        combinations = (
            best_pairs
            if all(compatible(out, back) for out, back in best_pairs)
            else _best_compatible_pairs(all_outbound, all_return, compatible)
        )

    itineraries: list[Itinerary] = []
    seen: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
    for outbound, inbound in combinations:
        signature = (outbound.signature, inbound.signature)
        if signature in seen:
            continue
        seen.add(signature)
        itineraries.append(
            Itinerary(
                city_key=city_key,
                city=city,
                country=country,
                city_codes=city_codes,
                depart_date=depart_date,
                return_date=return_date,
                out=outbound,
                ret=inbound,
            )
        )
    itineraries.sort(key=lambda item: item.sort_key)
    return itineraries
