"""The flight store: a SQLite cache that keeps every fetch as history (ADR 0017).

The statements live in ``sql/queries/*.sql`` and are called through aiosql
only from this module; the schema steps in ``sql/migrations/*.sql`` run here
too. A store belongs to one job: the command line opens one per run, the
browser server one per run, estimate and deep search.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

import aiosql
from pydantic import ValidationError

from flight_search.combine import OPTION_ADAPTER, FlightOption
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


def parse_duration(value: str) -> timedelta:
    """Parse ``12h``, ``30m``, ``45s`` or ``0`` into a timedelta.

    A negative duration is a ValueError.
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
    except ValueError as exc:
        raise ValueError(f"Invalid duration {value!r}") from exc
    if duration < timedelta(0):
        raise ValueError(f"Negative duration {value!r}")
    return duration


def now_utc() -> datetime:
    return datetime.now(UTC)


def _airports(codes: Sequence[str]) -> tuple[str, ...]:
    """The one form of a query's airports: upper case, unique, sorted."""
    return tuple(sorted({code.upper() for code in codes}))


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class LegQuery:
    """One query for the flight of one leg; its identity in the cache.

    The airports are named as the flight goes and kept upper case, without
    duplicates and sorted; the request to Google carries them in this order,
    as it asks the same in any order.
    """

    origins: tuple[str, ...]
    destinations: tuple[str, ...]
    day: date
    direction: Direction
    restrictions: HourBounds | None
    settings: SearchSettings
    provider: Provider = "fli"

    def __post_init__(self) -> None:
        object.__setattr__(self, "origins", _airports(self.origins))
        object.__setattr__(self, "destinations", _airports(self.destinations))

    @classmethod
    def for_trip(
        cls,
        trip_origins: Sequence[str],
        trip_destinations: Sequence[str],
        day: date,
        direction: Direction,
        restrictions: HourBounds | None,
        settings: SearchSettings,
    ) -> LegQuery:
        """The query of a trip leg; ``flight_airports`` turns the trip around."""
        origins, destinations = flight_airports(
            tuple(trip_origins), tuple(trip_destinations), direction
        )
        return cls(origins, destinations, day, direction, restrictions, settings)

    @property
    def trip_destinations(self) -> tuple[str, ...]:
        """The destinations of an outbound flight, the origins of a return one."""
        return self.destinations if self.direction == "out" else self.origins

    @property
    def single(self) -> bool:
        """Whether the query has exactly one trip destination."""
        return len(self.trip_destinations) == 1

    def _identity(self) -> dict[str, object]:
        bounds = restrictions_key(self.restrictions)
        return {
            "provider": self.provider,
            "origins": ",".join(self.origins),
            "destinations": ",".join(self.destinations),
            "day": self.day.isoformat(),
            "direction": self.direction,
            "restrictions": _canonical_json(bounds) if bounds else "",
            "settings": _canonical_json(self.settings.cache_key()),
        }


@dataclass(frozen=True, slots=True)
class FareQuery:
    """One query for the price of a real round-trip fare."""

    origins: tuple[str, ...]
    destinations: tuple[str, ...]
    depart_day: date
    return_day: date
    settings: SearchSettings

    def __post_init__(self) -> None:
        object.__setattr__(self, "origins", _airports(self.origins))
        object.__setattr__(self, "destinations", _airports(self.destinations))

    def _identity(self) -> dict[str, object]:
        return {
            "origins": ",".join(self.origins),
            "destinations": ",".join(self.destinations),
            "depart_day": self.depart_day.isoformat(),
            "return_day": self.return_day.isoformat(),
            "settings": _canonical_json(self.settings.cache_key()),
        }


@dataclass(frozen=True, slots=True)
class CachedLeg:
    """The options of the newest readable fetch of a query."""

    options: tuple[FlightOption, ...]
    fetched_at: datetime
    from_batch: bool


def _option_row(fetch_id: int, position: int, option: FlightOption) -> dict:
    return {
        "fetch_id": fetch_id,
        "position": position,
        "origin": option.origin,
        "destination": option.destination,
        "departure": option.departure,
        "arrival": option.arrival,
        "price": float(option.price),
        "currency": option.currency,
        "stops": option.stops,
        "duration": option.duration,
        "airlines": ",".join(leg.airline for leg in option.legs),
        "payload": OPTION_ADAPTER.dump_json(option).decode(),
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
    def directory(self) -> Path:
        return self._directory

    @property
    def ttl(self) -> timedelta:
        return self._ttl

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def active(self) -> bool:
        """Whether the configuration turns the cache on; never set by a failure."""
        return self._enabled and self._ttl.total_seconds() > 0

    @property
    def path(self) -> Path:
        return self._directory / CACHE_FILE

    # --- legs ---------------------------------------------------------------

    def leg(self, query: LegQuery) -> CachedLeg | None:
        """The newest readable fetch within the TTL, or None (counted as a miss)."""
        with self._lock:
            cached = self._read_leg(query)
            if cached is None:
                self.stats.misses += 1
            else:
                self.stats.hits += 1
            return cached

    def _read_leg(self, query: LegQuery) -> CachedLeg | None:
        if self._connection is None:
            return None
        connection = self._connection
        with self._errors():
            fetch = self._latest_fetch(connection, query)
            if fetch is None:
                return None
            payloads = [
                row["payload"]
                for row in QUERIES.option_payloads(connection, fetch_id=fetch["id"])
            ]
            try:
                options = tuple(OPTION_ADAPTER.validate_json(p) for p in payloads)
            except ValidationError as exc:
                # A payload this code cannot read is a miss; the run fetches
                # it again (ADR 0017).
                logger.debug(
                    "Ignoring an unreadable cache entry (%d errors) · %s %s %s → %s",
                    exc.error_count(),
                    query.direction,
                    query.day,
                    ",".join(query.origins),
                    ",".join(query.destinations),
                )
                return None
            return CachedLeg(
                options=options,
                fetched_at=datetime.fromtimestamp(fetch["fetched_at"], UTC),
                from_batch=not query.single,
            )

    def put_leg(self, query: LegQuery, options: Sequence[FlightOption]) -> None:
        """Append a fetch, also an empty one, in one transaction."""
        with self._lock:
            connection = self._connection
            if connection is None:
                return
            with self._errors(), self._transaction(connection):
                query_id = QUERIES.upsert_leg_query(
                    connection, single=int(query.single), **query._identity()
                )["id"]
                fetch_id = QUERIES.insert_leg_fetch(
                    connection,
                    query_id=query_id,
                    fetched_at=self._now(),
                    format=OPTION_FORMAT,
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

    def fresh(self, query: LegQuery) -> bool:
        """Whether a readable fetch lies within the TTL; SQL only, not counted.

        The payloads are not read: only the estimate asks this.
        """
        with self._lock:
            if self._connection is None:
                return False
            with self._errors():
                return self._latest_fetch(self._connection, query) is not None

    def fresh_destinations(self, query: LegQuery) -> frozenset[str]:
        """The trip destinations with a fresh fli entry of their own; SQL only."""
        identity = query._identity()
        home = query.origins if query.direction == "out" else query.destinations
        with self._lock:
            if self._connection is None:
                return frozenset()
            with self._errors():
                rows = QUERIES.fresh_single_destinations(
                    self._connection,
                    home=",".join(home),
                    trip_destinations=json.dumps(query.trip_destinations),
                    day=identity["day"],
                    direction=identity["direction"],
                    restrictions=identity["restrictions"],
                    settings=identity["settings"],
                    oldest=self._oldest(),
                    min_format=MIN_READABLE_FORMAT,
                )
                return frozenset(row["destination"] for row in rows)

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

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    # --- internals ------------------------------------------------------------

    def _now(self) -> int:
        return int(self._clock().timestamp())

    def _oldest(self) -> int:
        return int((self._clock() - self._ttl).timestamp())

    def _latest_fetch(
        self, connection: sqlite3.Connection, query: LegQuery
    ) -> sqlite3.Row | None:
        return QUERIES.latest_leg_fetch(
            connection,
            oldest=self._oldest(),
            min_format=MIN_READABLE_FORMAT,
            **query._identity(),
        )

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
    """``--cache-ttl`` or ``cache_ttl``: ``parse_duration``, and a ValueError
    for a lifetime the store cannot subtract from now to find the oldest
    usable fetch (``_oldest``)."""
    ttl = parse_duration(value)
    try:
        now_utc() - ttl
    except OverflowError as exc:
        raise ValueError(f"Duration {value!r} is too long") from exc
    return ttl


def open_store(
    directory: Path,
    *,
    ttl: timedelta,
    enabled: bool = True,
    clock: Callable[[], datetime] = now_utc,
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
