"""Flight option normalisation, open-jaw combination and ranking."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from itertools import product
from typing import Any

from pydantic import TypeAdapter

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
    operating_airline: str = ""
    """IATA code of the operating airline; the selling ``airline`` when empty."""
    operating_airline_reported: bool = False
    """Whether the provider reported an operator instead of falling back to the seller."""
    overnight: bool = False

    def __post_init__(self) -> None:
        if not self.operating_airline:
            object.__setattr__(self, "operating_airline", self.airline)


@dataclass(frozen=True, slots=True)
class FlightOption:
    """One bookable one-way itinerary."""

    price: float
    currency: str
    departure: str
    arrival: str
    stops: int
    duration: int
    self_transfer: bool = False
    legs: tuple[LegInfo, ...] = field(default_factory=tuple)
    # When the price was fetched: set on a read from the store and on a fresh
    # fetch, never stored in the payload (ADR 0017). Not compared: options that
    # differ only in it are equal.
    fetched_at: datetime | None = field(default=None, compare=False)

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
    def identity(self) -> tuple[str, str, str, str, tuple[str, ...]]:
        """What makes two options the same flight, whatever their price."""
        return (
            self.origin,
            self.destination,
            self.departure,
            self.arrival,
            self.signature,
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


# Field order is the output order of every dict dumped through these adapters.
LEG_ADAPTER = TypeAdapter(LegInfo)
OPTION_ADAPTER = TypeAdapter(FlightOption)
_MOMENT_ADAPTER = TypeAdapter(datetime | None)


def moment_json(moment: datetime | None) -> str | None:
    """A fetch time as the output writes it, like ``2027-01-15T09:00:00Z``."""
    return _MOMENT_ADAPTER.dump_python(moment, mode="json")


def older_fetch(*options: FlightOption) -> datetime | None:
    """The oldest fetch time of ``options``; None when none is known."""
    known = [option.fetched_at for option in options if option.fetched_at is not None]
    return min(known, default=None)


def is_stale(
    fetched_at: datetime | None, *, now: datetime, stale_after: timedelta
) -> bool:
    """Whether a price fetched at ``fetched_at`` is older than ``stale_after``.

    A price without a fetch time is never stale.
    """
    return fetched_at is not None and now - fetched_at > stale_after


StaleCheck = Callable[[datetime | None], bool]
"""Whether a price of this fetch time counts as stale, at one fixed now."""


def never_stale(_fetched_at: datetime | None) -> bool:
    return False


def one_offer_per_flight(options: Iterable[FlightOption]) -> list[FlightOption]:
    """One option per flight identity, at the place of the flight's first one.

    The newer fetch wins, at the same fetch time the cheaper option; one
    without a fetch time counts as older than any with one.
    """
    kept: dict[tuple, FlightOption] = {}
    for option in options:
        current = kept.get(option.identity)
        if current is None or _supersedes(option, current):
            kept[option.identity] = option
    return list(kept.values())


def _supersedes(option: FlightOption, current: FlightOption) -> bool:
    if option.fetched_at == current.fetched_at:
        return option.price < current.price
    if option.fetched_at is None or current.fetched_at is None:
        return current.fetched_at is None
    return option.fetched_at > current.fetched_at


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
    def fetched_at(self) -> datetime | None:
        """The older fetch time of the two flights."""
        return older_fetch(self.out, self.ret)

    @property
    def nights(self) -> int:
        return (self.return_date - self.depart_date).days

    @property
    def open_jaw_origin(self) -> bool:
        return self.out.origin != self.ret.destination

    @property
    def open_jaw_destination(self) -> bool:
        return self.out.destination != self.ret.origin

    @property
    def open_jaw_label(self) -> str:
        if self.open_jaw_origin and self.open_jaw_destination:
            return "both"
        if self.open_jaw_origin:
            return "origin"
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
            "fetched_at": moment_json(self.fetched_at),
            "open_jaw": {
                "origin": self.open_jaw_origin,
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
    (``OPTION_ADAPTER``, also the cache payload) does not change for them.
    """
    data = OPTION_ADAPTER.dump_python(option, mode="json")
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

    itineraries = [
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
        for outbound, inbound in combinations
    ]
    itineraries.sort(key=lambda item: item.sort_key)
    return itineraries
