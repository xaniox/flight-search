"""The paid fallback providers and their chain (ADR 0018).

``PAID_CLIENTS`` maps each name of ``settings_file.PAID_PROVIDERS`` to its
client module, which holds the provider's ``LABEL``, makes its
``LegTransport`` (``make_transport(api_key, stops)``) and reads the searches a key
has left (``balance(api_key)``). ``Fallbacks`` holds the active
providers of one job, with their limits and counts, and buys the answer of a
single fetch Google answered empty (``Fallbacks.buy``), the hook
``leg_options.fetch_leg_options`` calls.
"""

from __future__ import annotations

import copy
import logging
import weakref
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from threading import Event, Lock
from types import ModuleType
from typing import TYPE_CHECKING

from flight_search import searchapi_api, serpapi_api
from flight_search.combine import FlightOption
from flight_search.leg_options import check_cancelled
from flight_search.settings_file import PAID_PROVIDERS
from flight_search.transport import LegTransport, ProviderError

if TYPE_CHECKING:
    from flight_search.store import FlightStore, LegQuery, Provider

logger = logging.getLogger(__name__)

PAID_CLIENTS: dict[str, ModuleType] = dict(
    zip(PAID_PROVIDERS, (serpapi_api, searchapi_api), strict=True)
)
"""The client module of each paid provider. Its functions are looked up on
each call, so a test replaces them in the module."""


def label(name: str) -> str:
    """The name of the paid provider ``name`` in user-visible text."""
    return PAID_CLIENTS[name].LABEL


@dataclass(frozen=True, slots=True)
class FallbackProvider:
    """A paid provider of one job: its transport and its limit per job."""

    name: Provider
    transport: LegTransport
    max_requests: int


Warn = Callable[[str], None]
"""Shows a warning to the user; by default it is logged."""


def log_warning(message: str) -> None:
    logger.warning("%s", message)


class Fallbacks:
    """The active paid providers of one run or deep search, in asking order.

    Counts per provider the requests sent and those skipped at the limit;
    thread-safe, as the fetches of a run share it. ``warn`` shows the warning
    at a provider's limit; the CLI prints it like its other warnings.
    ``may_buy``: a fetch given these fallbacks may buy; a fetch that may only
    read their entries gets ``read_only(fallbacks)``.
    """

    def __init__(
        self, providers: tuple[FallbackProvider, ...] = (), warn: Warn = log_warning
    ) -> None:
        self.providers = tuple(providers)
        self.may_buy = True
        self.requested: Counter[str] = Counter()
        self.skipped: Counter[str] = Counter()
        self._warn = warn
        self._lock = Lock()
        self._ended: set[str] = set()

    @property
    def names(self) -> tuple[Provider, ...]:
        return tuple(provider.name for provider in self.providers)

    def try_acquire(self, name: str) -> bool:
        """Take one request of ``name``; False, and counted as skipped, at its
        limit. The first skip of a provider warns."""
        limit = next(p.max_requests for p in self.providers if p.name == name)
        with self._lock:
            if self.requested[name] < limit:
                self.requested[name] += 1
                return True
            self.skipped[name] += 1
            first = self.skipped[name] == 1
        if first:
            self._warn(
                f"{label(name)} limit of {limit} paid requests "
                "reached; it asks no more airports"
            )
        return False

    def end(self, name: str, status_code: int | None) -> None:
        """Ask ``name`` no more in this job; the first end warns."""
        with self._lock:
            if name in self._ended:
                return
            self._ended.add(name)
        self._warn(
            f"{label(name)} answered HTTP {status_code}; "
            "it is asked no more in this search"
        )

    def ended(self, name: str) -> bool:
        with self._lock:
            return name in self._ended

    def summary(self) -> str:
        """The paid requests sent and skipped per provider, for the run's log."""
        return " · ".join(
            f"{label(name)}: {self.requested[name]} requested, "
            f"{self.skipped[name]} skipped"
            for name in self.names
        )

    def buy(
        self, query: LegQuery, store: FlightStore, cancel: Event | None
    ) -> tuple[tuple[FlightOption, ...], bool]:
        """Ask the paid providers in order for the single ``query`` (ADR 0018).

        Returns the unfiltered options of the first provider with flights, or
        none, and whether a provider stays not asked. A provider already
        asked is read again after the lock, not asked twice. A failure is
        logged without key and request URL and stores nothing; an empty
        answer is stored as asked. Charges no Google budget.
        """
        (code,) = query.trip_destinations
        entry = _single_lock(query)
        with entry.lock:
            known = store.single_fetches(query, self.names).get(code, {})
            flights = store.flights(list(known.values()))
            pending = False
            for provider in self.providers:
                cached = known.get(provider.name)
                # An entry whose payload cannot be read is asked again
                # (ADR 0017).
                if cached is not None and cached.fetch_id in flights:
                    if flights[cached.fetch_id]:
                        return flights[cached.fetch_id], False
                    continue
                check_cancelled(cancel)
                if self.ended(provider.name):
                    pending = True
                    continue
                if not self.try_acquire(provider.name):
                    pending = True
                    continue
                asked = query.for_fallback(provider.name)
                name = label(provider.name)
                try:
                    fetched = provider.transport(
                        asked.origins,
                        asked.destinations,
                        asked.day,
                        None,
                        asked.settings,
                    )
                except Exception as exc:  # noqa: BLE001 - the next provider is asked
                    # The clients' messages carry no key and no request URL;
                    # no traceback, whose chain might.
                    logger.warning(
                        "%s failed for %s %s: %s",
                        name,
                        code,
                        asked.day,
                        str(exc) or type(exc).__name__,
                    )
                    if isinstance(exc, ProviderError) and exc.ends_job:
                        self.end(provider.name, exc.status_code)
                    pending = True
                    continue
                fetched_at = store.now()
                options = tuple(
                    replace(option, fetched_at=fetched_at) for option in fetched
                )
                store.put_leg(asked, options, fetched_at=fetched_at)
                logger.debug(
                    "%s %s %s · options: %d", name, code, asked.day, len(options)
                )
                if options:
                    return options, False
            return (), pending


def read_only(fallbacks: Fallbacks | None) -> Fallbacks | None:
    """``fallbacks`` for a fetch that reads their entries but never buys.

    Same providers, limits and counts; only ``may_buy`` is False.
    """
    if fallbacks is None:
        return None
    view = copy.copy(fallbacks)
    view.may_buy = False
    return view


class _SingleLock:
    """A lock that a weak dictionary can hold (``threading.Lock`` cannot)."""

    __slots__ = ("__weakref__", "lock")

    def __init__(self) -> None:
        self.lock = Lock()


# One lock per single identity, so two fetches of one process never buy the
# same airport twice; weak, so a long-running server does not collect them.
_single_locks: weakref.WeakValueDictionary[LegQuery, _SingleLock] = (
    weakref.WeakValueDictionary()
)
_single_locks_guard = Lock()


def _single_lock(query: LegQuery) -> _SingleLock:
    key = query.for_fallback("fli")
    with _single_locks_guard:
        entry = _single_locks.get(key)
        if entry is None:
            entry = _SingleLock()
            _single_locks[key] = entry
        return entry
