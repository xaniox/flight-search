"""Thin, thread-safe wrappers around the ``fli`` search API.

The only module that imports ``fli``; its objects never leave it (ADR 0018).
Results leave as ``FlightOption`` values, airports as IATA code strings and
provider failures as ``ProviderError``.

Tests fake the provider at the public functions (``detail_results``,
``fetch_leg``, ``roundtrip_price``) with ``FlightOption`` values; only
``test_google_requests.py`` and ``test_provider_requests.py`` feed provider rows
through the conversion.
"""

from __future__ import annotations

import logging
import math
import re
import threading
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from fli.core import (
    build_flight_segments,
    format_validation_error,
    parse_cabin_class,
    parse_max_stops,
)
from fli.models import (
    Airline,
    Airport,
    FlightSearchFilters,
    MaxStops,
    PassengerInfo,
    SeatType,
    SortBy,
    TimeRestrictions,
)
from fli.search import SearchFlights
from fli.search.exceptions import SearchClientError, SearchHTTPError
from pydantic import ValidationError

from flight_search.combine import FlightOption, LegInfo
from flight_search.config import SearchSettings
from flight_search.transport import ProviderError

if TYPE_CHECKING:
    from flight_search.windows import HourBounds

# fli logs one warning per row that references an airport missing from its enum.
# Those rows are still usable by us, so keep the log clean.
logging.getLogger("fli").setLevel(logging.ERROR)

# The search page returned flight data for 4 + 10 airports but not 4 + 11.
# A single origin also worked with 10 targets and failed with 11–13.
MAX_AIRPORTS_PER_REQUEST = 14
MAX_DESTINATIONS_PER_BATCH = 10

# The only address a vendor's form may be posted to.
_VENDOR_CLICK_URL = "https://www.google.com/travel/clk"


class BudgetExceeded(RuntimeError):
    """Raised when the configured request budget would be exceeded."""


@dataclass(frozen=True, slots=True)
class Money:
    """An amount with its currency code."""

    amount: float
    currency: str


@dataclass(frozen=True, slots=True)
class VendorClick:
    """The form behind a vendor's button on Google's booking page: posting
    ``fields`` to ``url`` leads on to the vendor."""

    url: str
    fields: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class VendorOffer:
    """One bookable vendor row for an itinerary, without provider types.

    ``original`` is what the vendor charges when that is not ``currency``.
    """

    vendor: str | None
    price: float
    currency: str | None
    airline_direct: bool
    fare_name: str | None = None
    original: Money | None = None
    click: VendorClick | None = None


class RequestBudget:
    """Thread-safe budget for search requests before transport retries."""

    def __init__(self, limit: int | None = None) -> None:
        self.limit = limit
        self._count = 0
        self._lock = threading.Lock()

    def acquire(self, amount: int = 1) -> None:
        with self._lock:
            if self.limit is not None and self._count + amount > self.limit:
                raise BudgetExceeded(
                    f"Request budget of {self.limit} exhausted. "
                    "Narrow the date range, region or destinations, or raise --max-requests."
                )
            self._count += amount

    @property
    def used(self) -> int:
        with self._lock:
            return self._count


def _airport(code: str) -> Airport:
    try:
        return getattr(Airport, code.upper())
    except AttributeError as exc:
        raise ValueError(f"Unknown airport IATA code {code!r}") from exc


def resolve_airport(code: str) -> str:
    """The upper-case IATA code; ``ValueError`` when the provider does not know it."""
    return _airport(code).name


def known_airports() -> frozenset[str]:
    """The IATA codes of every airport the provider can query."""
    from fli.models.airport import AIRPORT_NAMES

    return frozenset(AIRPORT_NAMES)


def airlines() -> list[tuple[str, str]]:
    """The provider's airline catalogue as ``(code, name)`` pairs."""
    return [(item.name.removeprefix("_"), item.value) for item in Airline]


def known_airlines() -> frozenset[str]:
    """The IATA codes of every airline in the provider's catalogue."""
    return frozenset(code for code, _ in airlines())


def validate_settings(settings: SearchSettings) -> None:
    """Check the request settings as the transport will check them.

    Raises ``ValueError`` with a message prefixed by the setting's name.
    """
    for name, validator, value in (
        ("max_stops", parse_max_stops, settings.max_stops),
        ("cabin", parse_cabin_class, settings.cabin),
    ):
        try:
            validator(value)
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from exc
    try:
        PassengerInfo(adults=settings.adults)
    except ValidationError as exc:
        raise ValueError(f"adults: {format_validation_error(exc)}") from exc


_STOP_COUNTS = {
    MaxStops.ANY: None,
    MaxStops.NON_STOP: 0,
    MaxStops.ONE_STOP_OR_FEWER: 1,
    MaxStops.TWO_OR_FEWER_STOPS: 2,
}


def max_stop_count(settings: SearchSettings) -> int | None:
    """The most stops ``settings.max_stops`` allows as the transport reads it;
    None for any number. Raises ``ValueError`` for a value it rejects."""
    return _STOP_COUNTS[parse_max_stops(settings.max_stops)]


def normalize_stop_limit(value: str) -> str:
    """One spelling per limit, so that all share a cache entry (ADR 0005)."""
    # "2+" is the name the CLI offers for fli's "2".
    stops = "2" if value == "2+" else value.upper()
    try:
        count = _STOP_COUNTS[parse_max_stops(stops)]
    except ValueError:
        return stops
    return "ANY" if count is None else str(count)


def _time_restrictions(bounds: HourBounds | None) -> TimeRestrictions | None:
    if bounds is None:
        return None
    return TimeRestrictions(
        earliest_departure=bounds.earliest_departure,
        latest_departure=bounds.latest_departure,
        earliest_arrival=bounds.earliest_arrival,
        latest_arrival=bounds.latest_arrival,
    )


def max_destinations(origin_count: int) -> int:
    return max(
        1, min(MAX_DESTINATIONS_PER_BATCH, MAX_AIRPORTS_PER_REQUEST - origin_count)
    )


def destination_batch_size(origin_count: int, requested: int | None = None) -> int:
    maximum = max_destinations(origin_count)
    return max(1, min(requested, maximum)) if requested else maximum


def _detail_filters(
    origins: list[Airport],
    destinations: list[Airport],
    travel_date: date,
    restrictions: HourBounds | None,
    settings: SearchSettings,
    return_date: date | None = None,
) -> FlightSearchFilters:
    segments, trip_type = build_flight_segments(
        origins,
        destinations,
        travel_date.isoformat(),
        return_date=return_date.isoformat() if return_date else None,
        time_restrictions=_time_restrictions(restrictions),
    )
    return FlightSearchFilters(
        trip_type=trip_type,
        passenger_info=PassengerInfo(adults=settings.adults),
        flight_segments=segments,
        stops=parse_max_stops(settings.max_stops),
        seat_type=parse_cabin_class(settings.cabin),
        sort_by=SortBy.CHEAPEST,
    )


def _search_results(
    origins: list[str],
    destinations: list[str],
    travel_date: date,
    restrictions: HourBounds | None,
    settings: SearchSettings,
    *,
    return_date: date | None = None,
    top_n: int = 1,
) -> list[Any]:
    """The provider's raw result rows; they never leave this module."""
    filters = _detail_filters(
        [_airport(c) for c in origins],
        [_airport(c) for c in destinations],
        travel_date,
        restrictions,
        settings,
        return_date=return_date,
    )
    return (
        SearchFlights().search(
            filters,
            top_n=top_n,
            currency=settings.currency,
            language=settings.language,
            country=settings.country,
        )
        or []
    )


def _provider_error(exc: SearchClientError) -> ProviderError:
    status_code = exc.status_code if isinstance(exc, SearchHTTPError) else None
    return ProviderError(str(exc), status_code=status_code, kind=type(exc).__name__)


def _clean_code(value: str) -> str:
    return value.removeprefix("_")


def _operating_code(leg: Any) -> str:
    """The operator's cleaned code, or "" when fli reports none."""
    operator = getattr(leg, "operating_airline", None)
    return _clean_code(operator.name) if operator is not None else ""


def _option_from_result(result: Any, currency: str) -> FlightOption | None:
    if result is None or isinstance(result, tuple):
        return None
    if getattr(result, "price", None) is None:
        return None
    legs = getattr(result, "legs", None) or []
    if not legs:
        return None
    leg_infos: list[LegInfo] = []
    for leg in legs:
        leg_infos.append(
            LegInfo(
                airline=_clean_code(leg.airline.name),
                airline_name=leg.airline.value,
                flight_number=str(leg.flight_number),
                origin=leg.departure_airport.name,
                destination=leg.arrival_airport.name,
                departure=leg.departure_datetime.isoformat(),
                arrival=leg.arrival_datetime.isoformat(),
                duration=int(leg.duration),
                aircraft=getattr(leg, "aircraft", None),
                overnight=bool(getattr(leg, "overnight", False)),
                operating_airline=_operating_code(leg),
                operating_airline_reported=(
                    getattr(leg, "operating_airline", None) is not None
                ),
            )
        )
    return FlightOption(
        price=float(result.price),
        currency=result.currency or currency,
        departure=leg_infos[0].departure,
        arrival=leg_infos[-1].arrival,
        stops=int(result.stops),
        duration=int(result.duration),
        legs=tuple(leg_infos),
        self_transfer=bool(getattr(result, "self_transfer", False)),
    )


def options_from_results(results: Iterable[Any], currency: str) -> list[FlightOption]:
    """The priced one-way rows of ``results`` as ``FlightOption`` values; a row
    that names no currency is in ``currency``, the one asked for."""
    options: list[FlightOption] = []
    for result in results:
        option = _option_from_result(result, currency)
        if option is not None:
            options.append(option)
    return options


def detail_results(
    origins: list[str],
    destinations: list[str],
    travel_date: date,
    restrictions: HourBounds | None,
    settings: SearchSettings,
) -> list[FlightOption]:
    """The one-way options for one date and direction."""
    try:
        rows = _search_results(
            origins, destinations, travel_date, restrictions, settings
        )
    except SearchClientError as exc:
        raise _provider_error(exc) from exc
    return options_from_results(rows, settings.currency)


def fetch_leg(
    origins: Iterable[str],
    destinations: Iterable[str],
    day: date,
    restrictions: HourBounds | None,
    settings: SearchSettings,
) -> list[FlightOption]:
    """The one-way options of one flight from ``origins`` to ``destinations``."""
    return detail_results(
        list(origins), list(destinations), day, restrictions, settings
    )


def roundtrip_price(
    origins: list[str],
    destinations: list[str],
    depart_date: date,
    return_date: date,
    settings: SearchSettings,
) -> float | None:
    """Cheapest conventional round-trip price for the same city and dates."""
    try:
        results = _search_results(
            origins,
            destinations,
            depart_date,
            None,
            settings,
            return_date=return_date,
            top_n=1,
        )
    except SearchClientError as exc:
        raise _provider_error(exc) from exc
    best: float | None = None
    for item in results:
        # Round-trip searches return (outbound, inbound) tuples; Google puts the
        # full trip price on the outbound leg.
        price = (
            item[0].price if isinstance(item, tuple) else getattr(item, "price", None)
        )
        if price is None:
            continue
        if best is None or price < best:
            best = float(price)
    return best


def _booking_rows(node: Any) -> Iterator[tuple[list[Any], Any]]:
    """Every booking row inside ``node`` with fli's reading of it.

    fli's own walk returns only its reading, which drops the original amount
    and the form fields.
    """
    from fli.search._decoders import _try_parse_booking_row

    if not isinstance(node, list):
        return
    option = _try_parse_booking_row(node)
    if option is not None:
        yield node, option
        return
    for child in node:
        yield from _booking_rows(child)


def _original_amount(row: list[Any]) -> Money | None:
    """The amount at ``row[8][0]``, such as ``["GBP", 109]``."""
    match row[8:9]:
        case [[[str(currency), int(amount) | float(amount), *_], *_]] if (
            re.fullmatch("[A-Z]{3}", currency) and math.isfinite(amount) and amount >= 0
        ):
            return Money(amount=float(amount), currency=currency)
    return None


def _vendor_click(row: list[Any]) -> VendorClick | None:
    """The form at ``row[5][2]``, such as ``[url, [["u", token], ["v", "1"]]]``."""
    match row[5]:
        case [_, _, [str(url), [_, *_] as pairs, *_], *_] if url.startswith(
            _VENDOR_CLICK_URL
        ):
            fields = []
            for pair in pairs:
                match pair:
                    case [str(name), str(value)]:
                        fields.append((name, value))
                    case _:
                        return None
            return VendorClick(url=url, fields=tuple(fields))
    return None


def parse_booking_offers(
    body: str | bytes | Sequence[str | bytes] | None,
) -> list[VendorOffer]:
    """Parse one or more ``GetBookingResults`` bodies into priced vendor rows.

    The browser transport receives the bodies; this is the only module that
    knows their wire format. Unpriced or malformed rows are ignored.
    """
    if not body:
        return []
    from fli.search._wire import iter_wrb_chunks

    bodies = [body] if isinstance(body, (str, bytes)) else list(body)
    offers: list[VendorOffer] = []
    try:
        for item in bodies:
            if not item:
                continue
            for chunk in iter_wrb_chunks(item):
                for row, option in _booking_rows(chunk):
                    if option.price is None:
                        continue
                    offers.append(
                        VendorOffer(
                            vendor=option.vendor_name,
                            price=float(option.price),
                            currency=option.currency,
                            airline_direct=bool(option.is_airline_direct),
                            fare_name=option.fare_name,
                            original=_original_amount(row),
                            click=_vendor_click(row),
                        )
                    )
    except SearchClientError as exc:
        raise _provider_error(exc) from exc
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError(f"Unreadable booking response: {exc}") from exc
    return offers


def socs_cookie() -> str:
    """The consent cookie the provider's page expects in the browser."""
    from fli.search.client import SOCS_COOKIE

    return SOCS_COOKIE


def _seat_value(cabin: str) -> int:
    try:
        return SeatType[cabin.upper()].value
    except KeyError:
        return SeatType.ECONOMY.value


def booking_token(
    segments: list[list[dict[str, str]]], *, is_one_way: bool, settings: SearchSettings
) -> str:
    """The Google Flights ``tfs`` token for itinerary segments of flight legs.

    Each leg is a dict with ``origin``, ``dep_date``, ``dest``, ``airline`` and
    ``flight_number``.
    """
    from fli.search._proto import LegSpec, build_tfs_token, passenger_codes

    return build_tfs_token(
        [[LegSpec(**leg) for leg in segment] for segment in segments],
        is_one_way=is_one_way,
        passengers=passenger_codes(PassengerInfo(adults=settings.adults)),
        seat=_seat_value(settings.cabin),
    )


def with_locale(url: str, settings: SearchSettings) -> str:
    """``url`` with the currency, language and country of ``settings``."""
    from fli.core.links import with_locale_params

    return with_locale_params(
        url, settings.currency, settings.language, settings.country
    )


def search_url(
    origin: str, destination: str, day: str, settings: SearchSettings
) -> str:
    """A Google Flights route and date search link."""
    from fli.core.links import google_flights_url

    return google_flights_url(
        origin,
        destination,
        day,
        currency=settings.currency,
        language=settings.language,
        country=settings.country,
    )
