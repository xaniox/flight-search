"""The flight store: a SQLite cache that keeps every fetch as history (ADR 0017).

The statements live in ``sql/queries/*.sql`` and are called through aiosql
only from this module; the schema steps in ``sql/migrations/*.sql`` run here
too. A store belongs to one job: the command line opens one per run, the
browser server one per run, estimate, deep search and market comparison.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from collections import defaultdict
from collections.abc import Callable, Collection, Generator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import aiosql
from pydantic import ValidationError

from flight_search.combine import OPTION_ADAPTER, FlightOption, StaleCheck, is_stale
from flight_search.config import SearchSettings
from flight_search.leg_options import Direction, flight_airports
from flight_search.windows import HourBounds, restrictions_key

logger = logging.getLogger(__name__)

_SQL = Path(__file__).with_name("sql")
CACHE_FILE = "cache.sqlite3"

# Read at call time, so a test can wrap or extend them.
QUERIES = aiosql.from_path(_SQL / "queries", "sqlite3")
MIGRATIONS: tuple[Path, ...] = tuple(sorted((_SQL / "migrations").glob("*.sql")))

Provider = Literal["fli", "serpapi", "searchapi"]

BUSY_TIMEOUT = timedelta(seconds=10)

# How old a hit may be to be reused, and from what age its price is shown as
# stale; the defaults of --cache-ttl and --stale-after (ADR 0017).
DEFAULT_CACHE_TTL = "30d"
DEFAULT_STALE_AFTER = "24h"

# The payload format of the stored options. A new field whose default is right
# for older fetches changes nothing. A new field whose default would be wrong
# for them, or an incompatible change, raises both numbers: older fetches then
# read as missing and stay visible to SQL.
OPTION_FORMAT = 1
MIN_READABLE_FORMAT = 1


class StoreError(RuntimeError):
    """Reading or writing the cache failed; a run ends with this cause."""


class StoreUnavailable(StoreError):
    """The enabled cache cannot be opened; nothing is sent to the provider."""


@dataclass(slots=True)
class CacheStats:
    hits: int = 0
    misses: int = 0
    writes: int = 0


def default_data_dir() -> Path:
    """``$XDG_DATA_HOME/flight-search``, else ``~/.local/share/flight-search``.

    A data directory, not a cache directory: the history is meant to last.
    """
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "flight-search"


class DurationError(ValueError):
    """A duration option or config value is invalid."""


def parse_duration(value: str) -> timedelta:
    """Parse ``12h``, ``30m``, ``45s`` or ``0`` into a timedelta.

    A value that is no duration, too long for a timedelta, or negative is a
    DurationError.
    """
    text = value.strip().lower()
    if text in {"0", "off", "none"}:
        return timedelta(0)
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    if text[-1:] in units:
        number = text[:-1]
        unit = units[text[-1]]
    else:
        number, unit = text, 3600
    try:
        duration = timedelta(seconds=float(number) * unit)
    except (ValueError, OverflowError) as exc:
        raise DurationError(f"Invalid duration {value!r}") from exc
    if duration < timedelta(0):
        raise DurationError(f"Negative duration {value!r}")
    return duration


def parse_stale_after(value: str) -> timedelta:
    """``--stale-after`` or ``stale_after``: a positive duration, else a
    DurationError; ``0``, ``off`` and ``none`` turn nothing off here."""
    duration = parse_duration(value)
    if duration <= timedelta(0):
        raise DurationError(f"{value!r} is not a positive duration")
    return duration


def now_utc() -> datetime:
    return datetime.now(UTC)


def _current_time() -> datetime:
    # Looks ``now_utc`` up at call time, so a test can fix the clock of every
    # store and of the stale check at once.
    return now_utc()


def stale_check(stale_after: timedelta) -> StaleCheck:
    """Whether a price counts as stale, measured from the current time."""
    now = now_utc()
    return partial(is_stale, now=now, stale_after=stale_after)


def _airports(codes: Sequence[str]) -> tuple[str, ...]:
    """The one form of a query's airports: upper case, unique, sorted."""
    return tuple(sorted({code.upper() for code in codes}))


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class LegQuery:
    """One query for the flight of one leg; its identity in the cache.

    It names the trip's sides: ``trip_origins`` where the trip starts,
    ``trip_destinations`` the destinations it asks for, both kept upper case,
    without duplicates and sorted. ``origins`` and ``destinations`` name the
    airports as the flight goes (``flight_airports``); the request to Google
    carries them in this order, as it asks the same in any order.
    """

    trip_origins: tuple[str, ...]
    trip_destinations: tuple[str, ...]
    day: date
    direction: Direction
    restrictions: HourBounds | None
    settings: SearchSettings
    provider: Provider = "fli"

    def __post_init__(self) -> None:
        object.__setattr__(self, "trip_origins", _airports(self.trip_origins))
        object.__setattr__(self, "trip_destinations", _airports(self.trip_destinations))

    @property
    def origins(self) -> tuple[str, ...]:
        """The departure airports of the flight."""
        return flight_airports(
            self.trip_origins, self.trip_destinations, self.direction
        )[0]

    @property
    def destinations(self) -> tuple[str, ...]:
        """The arrival airports of the flight."""
        return flight_airports(
            self.trip_origins, self.trip_destinations, self.direction
        )[1]

    @property
    def single(self) -> bool:
        """Whether the query has exactly one trip destination."""
        return len(self.trip_destinations) == 1

    def for_fallback(self, provider: Provider) -> LegQuery:
        """The same query asked of a paid ``provider``, without a window.

        A paid entry answers every window of its flight (ADR 0018).
        """
        return replace(self, provider=provider, restrictions=None)

    def without_destinations(self, codes: Collection[str]) -> LegQuery:
        """The same query without the trip destinations ``codes``.

        The trip's origins stay whole, so the rest of a batch never exceeds
        them.
        """
        return replace(
            self,
            trip_destinations=tuple(
                c for c in self.trip_destinations if c not in codes
            ),
        )

    def _identity(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "trip_origins": ",".join(self.trip_origins),
            "trip_destinations": ",".join(self.trip_destinations),
            "day": self.day.isoformat(),
            "direction": self.direction,
            "restrictions": _canonical_json(restrictions_key(self.restrictions) or {}),
            "settings": _canonical_json(self.settings.cache_key()),
        }


@dataclass(frozen=True, slots=True)
class FareQuery:
    """One query for the price of a real round-trip fare."""

    origins: tuple[str, ...]
    destinations: tuple[str, ...]
    out_day: date
    ret_day: date
    settings: SearchSettings

    def __post_init__(self) -> None:
        object.__setattr__(self, "origins", _airports(self.origins))
        object.__setattr__(self, "destinations", _airports(self.destinations))

    def _identity(self) -> dict[str, object]:
        return {
            "origins": ",".join(self.origins),
            "destinations": ",".join(self.destinations),
            "out_day": self.out_day.isoformat(),
            "ret_day": self.ret_day.isoformat(),
            "settings": _canonical_json(self.settings.cache_key()),
        }


@dataclass(frozen=True, slots=True)
class StoredFetch:
    """One stored fetch of a leg query, without its flights."""

    fetch_id: int
    fetched_at: datetime
    option_count: int


# --- market history records (ADR 0017) ----------------------------------------

ComparisonKind = Literal["pair", "combination", "oneway"]
ComparisonStatus = Literal["done", "cancelled", "error"]
ShoppingStatus = Literal["priced", "not_seen", "currency_mismatch", "failed"]
ConfirmationStatus = Literal["full", "partial", "none"]
ShoppingFetchState = Literal["not_requested", "request_failed", "received"]
VendorStatus = Literal["full", "partial", "failed"]
PageOutcome = Literal["parsed", "no_response", "failed"]


@dataclass(frozen=True, slots=True)
class MarketVendorOfferRecord:
    """One vendor offer of a booking page; the form to open it is not kept."""

    vendor: str | None
    price: float
    currency: str | None
    airline_direct: bool
    fare_name: str | None
    original_amount: float | None
    original_currency: str | None


@dataclass(frozen=True, slots=True)
class MarketVendorPageRecord:
    """One evaluated load of a booking page; ``page_no`` counts from 1."""

    page_no: int
    finished_at: datetime
    outcome: PageOutcome
    offers: tuple[MarketVendorOfferRecord, ...]
    error: str | None


@dataclass(frozen=True, slots=True)
class MarketVendorCheckRecord:
    """The vendor check of one flight or of the ticket for both flights.

    ``chosen`` is the (page_no, position) of the offer the comparison took.
    """

    vendor_status: VendorStatus | None
    vendor_error: str | None
    pages: tuple[MarketVendorPageRecord, ...]
    chosen: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class MarketLegRecord(MarketVendorCheckRecord):
    """One direction of a market: the shopping answer and the vendor check.

    ``selected_position`` points into ``options``, the whole answer when the
    record is written; one read back holds the selected option alone.
    """

    direction: Direction
    departure_hour: int | None
    shopping_fetch_state: ShoppingFetchState
    shopping_finished_at: datetime | None
    shopping_status: ShoppingStatus
    shopping_error: str | None
    options: tuple[FlightOption, ...]
    selected_position: int | None


@dataclass(frozen=True, slots=True)
class MarketResultRecord:
    """One market of a comparison as the result showed it at the end.

    ``roundtrip`` is None where the ticket for both flights was not checked.
    """

    market: str
    name: str
    status: ShoppingStatus
    shopping_total: float | None
    confirmed_total: float | None
    ranking_total: float | None
    confirmation_status: ConfirmationStatus
    vendor_eligible: bool
    legs: tuple[MarketLegRecord, ...]
    roundtrip: MarketVendorCheckRecord | None


@dataclass(frozen=True, slots=True)
class MarketComparisonRecord:
    """One market comparison with every market that finished."""

    attempt_id: UUID
    kind: ComparisonKind
    status: ComparisonStatus
    thorough: bool
    started_at: datetime
    finished_at: datetime
    planned_markets: int
    settings: SearchSettings
    out_day: date
    ret_day: date | None
    target_out: FlightOption
    target_ret: FlightOption | None
    markets: tuple[MarketResultRecord, ...]
    error: str | None
    shopping_error: str | None
    vendor_error: str | None


def _seconds(moment: datetime) -> int:
    return int(moment.timestamp())


def _check_leg(market: str, leg: MarketLegRecord) -> None:
    """The rules across the leg's tables that a SQLite CHECK cannot see."""
    where = f"market {market} {leg.direction}"
    if leg.shopping_fetch_state != "received" and leg.options:
        raise ValueError(f"{where}: options without a received answer")
    selectable = leg.shopping_status in ("priced", "currency_mismatch")
    if selectable != (leg.selected_position is not None):
        raise ValueError(f"{where}: a selected option only for a matched flight")
    if leg.selected_position is not None and not (
        0 <= leg.selected_position < len(leg.options)
    ):
        raise ValueError(f"{where}: no option at {leg.selected_position}")
    _check_vendors(where, leg)


def _check_vendors(where: str, check: MarketVendorCheckRecord) -> None:
    pages = {page.page_no: page for page in check.pages}
    if len(pages) != len(check.pages):
        raise ValueError(f"{where}: a page number twice")
    for page in check.pages:
        if page.offers and page.outcome != "parsed":
            raise ValueError(f"{where}: offers on a page that was not parsed")
    if (check.vendor_status == "full") != (check.chosen is not None):
        raise ValueError(f"{where}: a chosen offer only for a full vendor check")
    if check.chosen is not None:
        page_no, position = check.chosen
        page = pages.get(page_no)
        if page is None or not 0 <= position < len(page.offers):
            raise ValueError(f"{where}: no offer at {check.chosen}")


def _check_comparison(record: MarketComparisonRecord) -> None:
    oneway = record.kind == "oneway"
    if oneway != (record.target_ret is None) or oneway != (record.ret_day is None):
        raise ValueError("a return target exactly for a pair or a combination")
    directions = ["out"] if oneway else ["out", "ret"]
    codes = [market.market for market in record.markets]
    if len(set(codes)) != len(codes):
        raise ValueError("a market twice")
    for market in record.markets:
        if sorted(leg.direction for leg in market.legs) != directions:
            raise ValueError(f"market {market.market}: legs are not {directions}")
        for leg in market.legs:
            _check_leg(market.market, leg)
        if market.roundtrip is not None:
            _check_vendors(f"market {market.market} round trip", market.roundtrip)


def _vendor_rows(
    key: dict, check: MarketVendorCheckRecord
) -> tuple[list[dict], list[dict]]:
    """The page and the offer rows of one vendor check, each with ``key``."""
    pages, offers = [], []
    for page in check.pages:
        pages.append(
            {
                **key,
                "page_no": page.page_no,
                "finished_at": _seconds(page.finished_at),
                "outcome": page.outcome,
                "error": page.error,
            }
        )
        for position, offer in enumerate(page.offers):
            offers.append(
                {
                    **key,
                    "page_no": page.page_no,
                    "position": position,
                    "vendor": offer.vendor,
                    "price": float(offer.price),
                    "currency": offer.currency,
                    "airline_direct": int(offer.airline_direct),
                    "fare_name": offer.fare_name,
                    "original_amount": offer.original_amount,
                    "original_currency": offer.original_currency,
                    "chosen": int((page.page_no, position) == check.chosen),
                }
            )
    return pages, offers


def _comparison_rows(record: MarketComparisonRecord) -> tuple[dict, list[list[dict]]]:
    """The head row and the rows of the child tables, without the id; the child
    tables in the order ``put_market_comparison`` fills them."""
    head = {
        "attempt_id": str(record.attempt_id),
        "kind": record.kind,
        "status": record.status,
        "thorough": int(record.thorough),
        "started_at": _seconds(record.started_at),
        "finished_at": _seconds(record.finished_at),
        "planned_markets": record.planned_markets,
        "settings": _canonical_json(record.settings.cache_key()),
        "option_format": OPTION_FORMAT,
        "origin": record.target_out.origin,
        "destination": record.target_out.destination,
        "out_day": record.out_day.isoformat(),
        "ret_day": record.ret_day.isoformat() if record.ret_day else None,
        "target_out": _payload(record.target_out),
        "target_ret": _payload(record.target_ret) if record.target_ret else None,
        "error": record.error,
        "shopping_error": record.shopping_error,
        "vendor_error": record.vendor_error,
    }
    results, legs, options, pages, offers = [], [], [], [], []
    roundtrips, roundtrip_pages, roundtrip_offers = [], [], []
    for market in record.markets:
        results.append(
            {
                "market": market.market,
                "name": market.name,
                "status": market.status,
                "shopping_total": market.shopping_total,
                "confirmed_total": market.confirmed_total,
                "ranking_total": market.ranking_total,
                "confirmation_status": market.confirmation_status,
                "vendor_eligible": int(market.vendor_eligible),
            }
        )
        for leg in market.legs:
            key = {"market": market.market, "direction": leg.direction}
            legs.append(
                {
                    **key,
                    "departure_hour": leg.departure_hour,
                    "shopping_fetch_state": leg.shopping_fetch_state,
                    "shopping_finished_at": (
                        _seconds(leg.shopping_finished_at)
                        if leg.shopping_finished_at
                        else None
                    ),
                    "shopping_status": leg.shopping_status,
                    "shopping_error": leg.shopping_error,
                    "vendor_status": leg.vendor_status,
                    "vendor_error": leg.vendor_error,
                }
            )
            for position, option in enumerate(leg.options):
                options.append(
                    {
                        **key,
                        "position": position,
                        **_option_columns(option),
                        "selected": int(position == leg.selected_position),
                    }
                )
            leg_pages, leg_offers = _vendor_rows(key, leg)
            pages += leg_pages
            offers += leg_offers
        if market.roundtrip is not None:
            key = {"market": market.market}
            roundtrips.append(
                {
                    **key,
                    "vendor_status": market.roundtrip.vendor_status,
                    "vendor_error": market.roundtrip.vendor_error,
                }
            )
            ticket_pages, ticket_offers = _vendor_rows(key, market.roundtrip)
            roundtrip_pages += ticket_pages
            roundtrip_offers += ticket_offers
    return head, [
        *(results, legs, options, pages, offers),
        *(roundtrips, roundtrip_pages, roundtrip_offers),
    ]


def _moment(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def _stored_checks(
    checks: Sequence[sqlite3.Row],
    pages: Sequence[sqlite3.Row],
    offers: Sequence[sqlite3.Row],
    *key: str,
) -> dict[tuple, dict[str, Any]]:
    """The fields of each stored vendor check, by its ``key`` columns."""

    def of(row: sqlite3.Row) -> tuple:
        return tuple(row[column] for column in key)

    page_offers: dict[tuple, list[MarketVendorOfferRecord]] = defaultdict(list)
    chosen: dict[tuple, tuple[int, int]] = {}
    for row in offers:
        page_offers[*of(row), row["page_no"]].append(
            MarketVendorOfferRecord(
                vendor=row["vendor"],
                price=row["price"],
                currency=row["currency"],
                airline_direct=bool(row["airline_direct"]),
                fare_name=row["fare_name"],
                original_amount=row["original_amount"],
                original_currency=row["original_currency"],
            )
        )
        if row["chosen"]:
            chosen[of(row)] = (row["page_no"], row["position"])
    check_pages: dict[tuple, list[MarketVendorPageRecord]] = defaultdict(list)
    for row in pages:
        check_pages[of(row)].append(
            MarketVendorPageRecord(
                page_no=row["page_no"],
                finished_at=_moment(row["finished_at"]),
                outcome=row["outcome"],
                offers=tuple(page_offers[*of(row), row["page_no"]]),
                error=row["error"],
            )
        )
    return {
        of(row): {
            "vendor_status": row["vendor_status"],
            "vendor_error": row["vendor_error"],
            "pages": tuple(check_pages[of(row)]),
            "chosen": chosen.get(of(row)),
        }
        for row in checks
    }


def _stored_comparison(
    head: sqlite3.Row, read: Callable[[Any], list[sqlite3.Row]]
) -> MarketComparisonRecord:
    """The comparison of a head row; ``read`` gives its rows of one query.

    Raises ValueError or TypeError for a payload or settings this code cannot
    read.
    """
    target_ret = head["target_ret"]
    record = MarketComparisonRecord(
        attempt_id=UUID(head["attempt_id"]),
        kind=head["kind"],
        status=head["status"],
        thorough=bool(head["thorough"]),
        started_at=_moment(head["started_at"]),
        finished_at=_moment(head["finished_at"]),
        planned_markets=head["planned_markets"],
        settings=SearchSettings(**json.loads(head["settings"])),
        out_day=date.fromisoformat(head["out_day"]),
        ret_day=date.fromisoformat(head["ret_day"]) if head["ret_day"] else None,
        target_out=OPTION_ADAPTER.validate_json(head["target_out"]),
        target_ret=OPTION_ADAPTER.validate_json(target_ret) if target_ret else None,
        markets=(),
        error=head["error"],
        shopping_error=head["shopping_error"],
        vendor_error=head["vendor_error"],
    )
    selected = {
        (row["market"], row["direction"]): OPTION_ADAPTER.validate_json(row["payload"])
        for row in read(QUERIES.selected_market_options_of)
    }
    leg_rows = read(QUERIES.market_legs_of)
    checks = _stored_checks(
        leg_rows,
        read(QUERIES.market_vendor_pages_of),
        read(QUERIES.market_vendor_offers_of),
        "market",
        "direction",
    )
    legs: dict[str, list[MarketLegRecord]] = defaultdict(list)
    for row in leg_rows:
        key = (row["market"], row["direction"])
        legs[row["market"]].append(
            MarketLegRecord(
                **checks[key],
                direction=row["direction"],
                departure_hour=row["departure_hour"],
                shopping_fetch_state=row["shopping_fetch_state"],
                shopping_finished_at=(
                    None
                    if row["shopping_finished_at"] is None
                    else _moment(row["shopping_finished_at"])
                ),
                shopping_status=row["shopping_status"],
                shopping_error=row["shopping_error"],
                options=(selected[key],) if key in selected else (),
                selected_position=0 if key in selected else None,
            )
        )
    roundtrips = _stored_checks(
        read(QUERIES.market_roundtrips_of),
        read(QUERIES.market_roundtrip_pages_of),
        read(QUERIES.market_roundtrip_offers_of),
        "market",
    )
    markets = tuple(
        MarketResultRecord(
            market=row["market"],
            name=row["name"],
            status=row["status"],
            shopping_total=row["shopping_total"],
            confirmed_total=row["confirmed_total"],
            ranking_total=row["ranking_total"],
            confirmation_status=row["confirmation_status"],
            vendor_eligible=bool(row["vendor_eligible"]),
            legs=tuple(legs[row["market"]]),
            roundtrip=(
                MarketVendorCheckRecord(**roundtrips[(row["market"],)])
                if (row["market"],) in roundtrips
                else None
            ),
        )
        for row in read(QUERIES.market_results_of)
    )
    return replace(record, markets=markets)


def _stored_fetch(row: sqlite3.Row) -> StoredFetch:
    return StoredFetch(
        fetch_id=row["fetch_id"],
        fetched_at=_moment(row["fetched_at"]),
        option_count=row["option_count"],
    )


def _options(
    fetch: StoredFetch, payloads: Sequence[str]
) -> tuple[FlightOption, ...] | None:
    """The options of one fetch, or None when a payload cannot be read."""
    try:
        return tuple(
            replace(OPTION_ADAPTER.validate_json(p), fetched_at=fetch.fetched_at)
            for p in payloads
        )
    except ValidationError as exc:
        # A payload this code cannot read is a miss; the run fetches it
        # again (ADR 0017).
        logger.debug(
            "Ignoring an unreadable cache entry (%d errors) · fetch %d",
            exc.error_count(),
            fetch.fetch_id,
        )
        return None


def _payload(option: FlightOption) -> str:
    # The fetch time lives in the fetch's row, not in each option.
    return OPTION_ADAPTER.dump_json(option, exclude={"fetched_at"}).decode()


def _option_columns(option: FlightOption) -> dict:
    """The columns both option tables share."""
    return {
        "origin": option.origin,
        "destination": option.destination,
        "departure": option.departure,
        "arrival": option.arrival,
        "price": float(option.price),
        "currency": option.currency,
        "stops": option.stops,
        "duration": option.duration,
        "payload": _payload(option),
    }


def _option_row(fetch_id: int, position: int, option: FlightOption) -> dict:
    return {
        "fetch_id": fetch_id,
        "position": position,
        **_option_columns(option),
        "airlines": ",".join(leg.airline for leg in option.legs),
    }


class FlightStore:
    """The cache of one job; inactive without a file when it is off."""

    def __init__(
        self,
        directory: Path,
        *,
        ttl: timedelta,
        enabled: bool,
        clock: Callable[[], datetime],
        connection: sqlite3.Connection | None,
    ) -> None:
        self._directory = Path(directory)
        self._ttl = ttl
        self._enabled = enabled
        self._clock = clock
        self._connection = connection
        self._lock = threading.Lock()
        self.stats = CacheStats()

    @property
    def active(self) -> bool:
        """Whether the configuration turns the cache on; never set by a failure."""
        return self._enabled and self._ttl.total_seconds() > 0

    @property
    def path(self) -> Path:
        return self._directory / CACHE_FILE

    # --- legs ---------------------------------------------------------------

    def count(self, *, hit: bool) -> None:
        """Count one answer as a hit or a miss."""
        with self._lock:
            if hit:
                self.stats.hits += 1
            else:
                self.stats.misses += 1

    def put_leg(
        self,
        query: LegQuery,
        options: Sequence[FlightOption],
        *,
        fetched_at: datetime | None = None,
    ) -> None:
        """Append a fetch, also an empty one, in one transaction.

        It is dated ``fetched_at``, by default the store's current time.
        """
        with self._lock:
            connection = self._connection
            if connection is None:
                return
            moment = self._now() if fetched_at is None else _seconds(fetched_at)
            with self._errors(), self._transaction(connection):
                query_id = QUERIES.upsert_leg_query(connection, **query._identity())[
                    "id"
                ]
                fetch_id = QUERIES.insert_leg_fetch(
                    connection,
                    query_id=query_id,
                    fetched_at=moment,
                    option_format=OPTION_FORMAT,
                    option_count=len(options),
                )
                QUERIES.insert_flight_options(
                    connection,
                    [
                        _option_row(fetch_id, position, option)
                        for position, option in enumerate(options)
                    ],
                )
            self.stats.writes += 1

    def latest_fetch(self, query: LegQuery) -> StoredFetch | None:
        """The newest readable fetch of ``query`` within the TTL; not counted."""
        with self._lock:
            if self._connection is None:
                return None
            with self._errors():
                row = QUERIES.latest_leg_fetch(
                    self._connection,
                    oldest=self._oldest(),
                    min_format=MIN_READABLE_FORMAT,
                    **query._identity(),
                )
        return None if row is None else _stored_fetch(row)

    def single_fetches(
        self, query: LegQuery, providers: Sequence[Provider]
    ) -> dict[str, dict[Provider, StoredFetch]]:
        """The own entry of each trip destination of ``query`` per provider.

        Each is the newest readable fetch within the TTL, also an empty one.
        A fli entry matches the query's window, a paid one has none
        (ADR 0018). Not counted.
        """
        with self._lock:
            if self._connection is None:
                return {}
            identity = query._identity()
            with self._errors():
                rows = QUERIES.single_entries(
                    self._connection,
                    trip_origins=identity["trip_origins"],
                    trip_destinations=json.dumps(query.trip_destinations),
                    providers=json.dumps(list(providers)),
                    day=identity["day"],
                    direction=identity["direction"],
                    restrictions=identity["restrictions"],
                    settings=identity["settings"],
                    oldest=self._oldest(),
                    min_format=MIN_READABLE_FORMAT,
                )
                found: dict[str, dict[Provider, StoredFetch]] = {}
                for row in rows:
                    found.setdefault(row["destination"], {})[row["provider"]] = (
                        _stored_fetch(row)
                    )
        return found

    def batch_parts(self, query: LegQuery) -> dict[tuple[str, ...], StoredFetch]:
        """The newest readable fetch within the TTL of each batch of a part of
        ``query``'s trip destinations, by those destinations.

        A batch has more than one trip destination and the identity of
        ``query`` otherwise; ``query`` itself is left out. Not counted.
        """
        with self._lock:
            if self._connection is None:
                return {}
            identity = query._identity()
            with self._errors():
                rows = QUERIES.batch_part_entries(
                    self._connection,
                    **{
                        **identity,
                        "trip_destinations": json.dumps(query.trip_destinations),
                    },
                    oldest=self._oldest(),
                    min_format=MIN_READABLE_FORMAT,
                )
                found = {
                    tuple(row["trip_destinations"].split(",")): _stored_fetch(row)
                    for row in rows
                }
        found.pop(query.trip_destinations, None)
        return found

    def flights(
        self, fetches: Collection[StoredFetch]
    ) -> dict[int, tuple[FlightOption, ...]]:
        """The options of each fetch by its id; one whose payload cannot be
        read is left out. Not counted."""
        payloads: dict[int, list[str]] = {fetch.fetch_id: [] for fetch in fetches}
        with self._lock:
            if self._connection is None or not payloads:
                return {}
            with self._errors():
                for row in QUERIES.options_of_fetches(
                    self._connection, fetch_ids=json.dumps(list(payloads))
                ):
                    payloads[row["fetch_id"]].append(row["payload"])
        found = {}
        for fetch in fetches:
            options = _options(fetch, payloads[fetch.fetch_id])
            if options is not None:
                found[fetch.fetch_id] = options
        return found

    # --- round-trip fares -----------------------------------------------------

    def roundtrip(self, query: FareQuery) -> tuple[bool, float | None]:
        """(asked, price) of the newest fare within the TTL; price None: no fare."""
        with self._lock:
            row = None
            if self._connection is not None:
                with self._errors():
                    row = QUERIES.latest_roundtrip_fetch(
                        self._connection, oldest=self._oldest(), **query._identity()
                    )
            if row is None:
                self.stats.misses += 1
                return False, None
            self.stats.hits += 1
            return True, row["price"]

    def put_roundtrip(self, query: FareQuery, price: float | None) -> None:
        """Append a fare fetch; ``None`` records that no fare was found."""
        with self._lock:
            connection = self._connection
            if connection is None:
                return
            with self._errors(), self._transaction(connection):
                QUERIES.insert_roundtrip_fetch(
                    connection,
                    fetched_at=self._now(),
                    price=price,
                    **query._identity(),
                )
            self.stats.writes += 1

    # --- market history ---------------------------------------------------------

    def put_market_comparison(self, record: MarketComparisonRecord) -> None:
        """Append one market comparison in one transaction.

        Inactive, the store writes nothing and checks nothing. Active, it
        raises ``ValueError`` for a structurally invalid record before
        anything is written; a value the schema rejects, a duplicate
        ``attempt_id`` or a failed insert raises ``StoreError`` and rolls the
        whole comparison back.
        """
        if self._connection is None:
            return
        _check_comparison(record)
        # Serialised before the lock: a full comparison is thousands of rows.
        head, children = _comparison_rows(record)
        with self._lock:
            connection = self._connection
            if connection is None:
                return
            with self._errors(), self._transaction(connection):
                comparison_id = QUERIES.insert_market_comparison(connection, **head)
                inserts = (
                    QUERIES.insert_market_results,
                    QUERIES.insert_market_legs,
                    QUERIES.insert_market_shopping_options,
                    QUERIES.insert_market_vendor_pages,
                    QUERIES.insert_market_vendor_offers,
                    QUERIES.insert_market_roundtrips,
                    QUERIES.insert_market_roundtrip_pages,
                    QUERIES.insert_market_roundtrip_offers,
                )
                for insert, rows in zip(inserts, children, strict=True):
                    if rows:
                        insert(
                            connection,
                            [{**row, "comparison_id": comparison_id} for row in rows],
                        )

    def market_comparisons(
        self, origin: str, destination: str, out_day: date, ret_day: date | None
    ) -> Iterator[MarketComparisonRecord]:
        """The comparisons of one route and its days, the newest first.

        ``ret_day`` is None for one-way comparisons. Each is read when it is
        asked for; one this code cannot read is left out.
        """

        def rows(query: Any, **values: Any) -> list[sqlite3.Row]:
            with self._lock:
                if self._connection is None:
                    return []
                with self._errors():
                    return list(query(self._connection, **values))

        for head in rows(
            QUERIES.market_comparisons,
            origin=origin,
            destination=destination,
            out_day=out_day.isoformat(),
            ret_day=ret_day.isoformat() if ret_day else None,
            min_format=MIN_READABLE_FORMAT,
        ):
            try:
                record = _stored_comparison(
                    head, partial(rows, comparison_id=head["id"])
                )
            except (TypeError, ValueError) as exc:
                logger.debug(
                    "Ignoring an unreadable market comparison (%s) · %d",
                    type(exc).__name__,
                    head["id"],
                )
                continue
            yield record

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def now(self) -> datetime:
        """The store's current time in whole seconds, as a fetch is dated."""
        return datetime.fromtimestamp(self._now(), UTC)

    # --- internals ------------------------------------------------------------

    def _now(self) -> int:
        return int(self._clock().timestamp())

    def _oldest(self) -> int:
        return int((self._clock() - self._ttl).timestamp())

    @contextmanager
    def _transaction(self, connection: sqlite3.Connection) -> Generator[None]:
        _begin(connection)
        try:
            yield
        except BaseException:
            _rollback(connection)
            raise
        _commit(connection)

    @contextmanager
    def _errors(self) -> Generator[None]:
        try:
            yield
        except sqlite3.Error as exc:
            raise StoreError(f"Cache {self.path}: {exc}") from exc


# Transaction control and the schema version are the store's own business
# (ADR 0017): BEGIN IMMEDIATE takes the write lock at once and waits through
# the busy timeout; a transaction that read first would get SQLITE_BUSY at
# once in WAL after another job's commit.


def _begin(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE")


def _commit(connection: sqlite3.Connection) -> None:
    connection.execute("COMMIT")


def _rollback(connection: sqlite3.Connection) -> None:
    if connection.in_transaction:
        connection.execute("ROLLBACK")


def _user_version(connection: sqlite3.Connection) -> int:
    return QUERIES.user_version(connection)


def _set_user_version(connection: sqlite3.Connection, version: int) -> None:
    # PRAGMA takes no bound parameters.
    connection.execute(f"PRAGMA user_version = {int(version)}")


def _migrate(connection: sqlite3.Connection, path: Path) -> None:
    """Run the missing schema steps, each once and in order, in one transaction.

    The version is read again inside the transaction, so a second process that
    waited for the first one's migration runs no step twice.
    """
    steps = MIGRATIONS
    _begin(connection)
    try:
        version = _user_version(connection)
        if version > len(steps):
            raise _unavailable(
                path,
                f"its version {version} is newer than this flight-search knows "
                f"({len(steps)})",
            )
        for number, step in enumerate(steps[version:], start=version + 1):
            # executescript keeps the open transaction with autocommit=True.
            connection.executescript(step.read_text(encoding="utf-8"))
            _set_user_version(connection, number)
    except BaseException:
        _rollback(connection)
        raise
    _commit(connection)


def _unavailable(path: Path, cause: str, *, corrupt: bool = False) -> StoreUnavailable:
    if corrupt:
        advice = (
            f"Rename it together with {path.name}-wal and {path.name}-shm, "
            "or use --no-cache."
        )
    else:
        advice = "Fix the cause, or use --no-cache."
    return StoreUnavailable(f"Cache {path} is unusable: {cause}. {advice}")


def parse_cache_ttl(value: str) -> timedelta:
    """``--cache-ttl`` or ``cache_ttl``: ``parse_duration``, and a DurationError
    for a lifetime the store cannot subtract from now to find the oldest
    usable fetch (``_oldest``)."""
    ttl = parse_duration(value)
    try:
        now_utc() - ttl
    except OverflowError as exc:
        raise DurationError(f"Duration {value!r} is too long") from exc
    return ttl


def open_store(
    directory: Path,
    *,
    ttl: timedelta,
    enabled: bool = True,
    clock: Callable[[], datetime] = _current_time,
    busy_timeout: timedelta = BUSY_TIMEOUT,
) -> FlightStore:
    """Open, migrate and check the cache of one job.

    Off (``enabled=False`` or TTL 0) it opens nothing and creates no file.
    A file that is corrupt, locked longer than ``busy_timeout``, unreadable,
    unwritable or newer than this code raises ``StoreUnavailable``; the file is
    never renamed, replaced or deleted.
    """
    directory = Path(directory)
    store = FlightStore(
        directory, ttl=ttl, enabled=enabled, clock=clock, connection=None
    )
    if not store.active:
        return store
    path = store.path
    connection = None
    try:
        # The history holds the user's routes and is never deleted
        # (docs/architecture.md, Data): what the store creates only its user
        # reads; SQLite gives its sidecars the mode of the file.
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
        connection = sqlite3.connect(
            path,
            timeout=busy_timeout.total_seconds(),
            check_same_thread=False,
            autocommit=True,
        )
        connection.row_factory = sqlite3.Row
        QUERIES.configure_connection(connection)
        _migrate(connection, path)
    except (sqlite3.Error, OSError, StoreUnavailable) as exc:
        if connection is not None:
            connection.close()
        if isinstance(exc, StoreUnavailable):
            raise
        corrupt = getattr(exc, "sqlite_errorname", "") in {
            "SQLITE_CORRUPT",
            "SQLITE_NOTADB",
        }
        raise _unavailable(path, str(exc), corrupt=corrupt) from exc
    return FlightStore(
        directory, ttl=ttl, enabled=enabled, clock=clock, connection=connection
    )
