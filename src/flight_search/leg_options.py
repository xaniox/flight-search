"""Cache-backed fetch of the unfiltered flight options of one leg.

Google Flights answers first; for a single fetch it answered empty, the paid
fallback providers of ``fallbacks`` are asked in order (ADR 0018). The stored
answers of every paid provider are read, active or not.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from threading import Event
from typing import TYPE_CHECKING, Literal

from flight_search import fli_api
from flight_search.combine import FlightOption
from flight_search.fli_api import RequestBudget
from flight_search.settings_file import PAID_PROVIDERS
from flight_search.transport import LegTransport

if TYPE_CHECKING:
    # store imports this module for Direction and flight_airports; fallbacks
    # imports it for check_cancelled.
    from flight_search.coverage import CacheCoverage
    from flight_search.fallbacks import Fallbacks
    from flight_search.store import FlightStore, LegQuery, Provider, StoredFetch

Direction = Literal["out", "ret"]
"""Whether a leg goes away from the trip's origins (``out``) or back to them
(``ret``)."""


class SearchCancelled(RuntimeError):
    """A cancelled search cannot start another fetch."""


class OnewayCancelled(SearchCancelled):
    """The one-way search was cancelled; no partial result is published."""


def check_cancelled(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise SearchCancelled


def flight_airports(
    trip_origins: tuple[str, ...],
    trip_destinations: tuple[str, ...],
    direction: Direction,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The (origins, destinations) of the flight of one leg of a trip.

    The flight goes away from the trip's origins for ``out`` and back to them
    for ``ret``.
    """
    if direction == "out":
        return trip_origins, trip_destinations
    return trip_destinations, trip_origins


@dataclass(frozen=True, slots=True)
class LegResolution:
    """What the cache answers for a leg query and what still needs a request.

    ``rest`` names the trip destinations a request would still have to ask;
    after ``fetch_leg_options`` without ``coverage`` it is empty.
    ``fallback_pending``: the query
    has one trip destination, no entry of it has flights, and an active
    provider was not asked yet; always False without fallbacks. While the
    destination is in ``rest``, it tells what holds once Google answers it
    empty.
    """

    options: tuple[FlightOption, ...]
    rest: tuple[str, ...]
    fallback_pending: bool = False


def trip_destination(option: FlightOption, direction: Direction) -> str:
    """The trip destination of an option: where it lands outbound, where a
    return flight starts."""
    return option.destination if direction == "out" else option.origin


def entry_answers(provider: Provider, has_flights: bool) -> bool:
    """Whether an own entry answers its trip destination: a fli entry also
    when empty, a paid one only with flights (ADR 0018).

    The one predicate of ``plan_leg``, so run, lookup and estimate agree
    (ADR 0017).
    """
    return provider == "fli" or has_flights


def _own_entry(
    entries: dict[Provider, StoredFetch], active: tuple[Provider, ...]
) -> tuple[StoredFetch | None, bool]:
    """The entry that answers a destination, and whether its fallback is open.

    The first non-empty answering entry in the order fli, then every paid
    provider, active or not; else the first answering one, the empty fli
    entry. Open: no entry with flights and an ``active`` provider not asked
    yet; without a fli entry the destination is still for Google to answer.
    """
    answering = [
        entry
        for name in ("fli", *PAID_PROVIDERS)
        if (entry := entries.get(name)) is not None
        and entry_answers(name, entry.option_count > 0)
    ]
    entry = next((e for e in answering if e.option_count), None)
    if entry is not None:
        return entry, False
    pending = any(name not in entries for name in active)
    return next(iter(answering), None), pending


@dataclass(frozen=True, slots=True)
class LegPlan:
    """What the cache answers for a leg query, decided on fetch metadata alone.

    ``parts`` are the stored fetches that answer, each with the trip
    destinations whose rows it leaves out; ``rest`` names the trip
    destinations a request would still have to ask; ``fallback_pending`` is
    that of ``LegResolution``.
    """

    parts: tuple[tuple[StoredFetch, frozenset[str]], ...]
    rest: tuple[str, ...]
    fallback_pending: bool = False


def plan_leg(
    query: LegQuery,
    store: FlightStore,
    unreadable: Collection[int] = (),
    *,
    fallbacks: Fallbacks | None = None,
) -> LegPlan:
    """The one rule for run, lookup and estimate (ADR 0017), on metadata only.

    Each trip destination takes its first non-empty own entry in the order
    fli, then every paid provider, active or not (ADR 0018), else its empty
    fli entry; only whether a fallback is open depends on the active
    providers of ``fallbacks``, so the estimate needs none. A destination with an own entry keeps its rule: with the
    cached batch of several destinations, a non-empty own entry not older
    than the batch replaces its rows; without the batch, the own entry
    answers, also an empty one. Each other destination is answered by the
    newest cached batch of a part of the query that holds it, when that is
    newer than the batch or there is no batch; else by the batch, or it
    stays open. A part's rows of the destinations it does not answer are
    left out; of two parts of one second the later stored wins. A fetch
    named in ``unreadable`` counts as absent. Reads no payload, so the
    estimate can ask it on every form change; counts nothing.
    """
    active = fallbacks.names if fallbacks else ()
    found = {
        code: {
            name: fetch
            for name, fetch in entries.items()
            if fetch.fetch_id not in unreadable
        }
        for code, entries in store.single_fetches(
            query, ("fli", *PAID_PROVIDERS)
        ).items()
    }
    own: dict[str, StoredFetch] = {}
    # A single destination without any entry is open once Google answers it
    # empty.
    pending = query.single and not any(found.values()) and bool(active)
    for code, entries in found.items():
        entry, open_fallback = _own_entry(entries, active)
        if entry is not None:
            own[code] = entry
        pending = pending or (open_fallback and query.single)
    # A single query's batch is its own fli entry, already weighed above.
    batch = None if query.single else store.latest_fetch(query)
    if batch is not None and batch.fetch_id in unreadable:
        batch = None
    parts = {
        codes: fetch
        for codes, fetch in store.batch_parts(query).items()
        if fetch.fetch_id not in unreadable
        and (batch is None or fetch.fetched_at > batch.fetched_at)
    }
    # Each destination without an own entry goes to the newest part holding it.
    assigned: dict[tuple[str, ...], set[str]] = {}
    for code in query.trip_destinations:
        holding = [codes for codes in parts if code in codes]
        if code not in own and holding:
            newest = max(
                holding,
                key=lambda codes: (parts[codes].fetched_at, parts[codes].fetch_id),
            )
            assigned.setdefault(newest, set()).add(code)
    answered = frozenset().union(*assigned.values())
    from_parts = tuple(
        (parts[codes], frozenset(codes) - mine) for codes, mine in assigned.items()
    )
    if batch is not None:
        newer = {
            code: single
            for code, single in own.items()
            if single.option_count and single.fetched_at >= batch.fetched_at
        }
        replaced = tuple((single, frozenset()) for single in newer.values())
        left_out = frozenset(newer) | answered
        return LegPlan(((batch, left_out), *replaced, *from_parts), (), pending)
    singles = tuple((single, frozenset()) for single in own.values())
    rest = tuple(
        code
        for code in query.trip_destinations
        if code not in own and code not in answered
    )
    return LegPlan((*singles, *from_parts), rest, pending)


def resolve(
    query: LegQuery, store: FlightStore, fallbacks: Fallbacks | None = None
) -> LegResolution:
    """The options of the fetches ``plan_leg`` chooses; reads their payloads.

    A fetch whose payload cannot be read counts as absent and the plan is made
    again, so a run fetches it again (ADR 0017). Counts nothing.
    """
    unreadable: set[int] = set()
    while True:
        plan = plan_leg(query, store, unreadable, fallbacks=fallbacks)
        flights = store.flights([fetch for fetch, _ in plan.parts])
        failed = {fetch.fetch_id for fetch, _ in plan.parts} - flights.keys()
        if not failed:
            options = (
                option
                for fetch, left_out in plan.parts
                for option in flights[fetch.fetch_id]
                if trip_destination(option, query.direction) not in left_out
            )
            return LegResolution(tuple(options), plan.rest, plan.fallback_pending)
        unreadable |= failed


def cached_leg_options(
    query: LegQuery, store: FlightStore, fallbacks: Fallbacks | None = None
) -> list[FlightOption] | None:
    """The cached options of ``query``, or None while a destination is open.

    Open is a destination without an own entry or with an open fallback.
    Never sends a request. A missing or expired entry is not counted as a
    cache miss, as nothing was fetched instead.
    """
    resolution = resolve(query, store, fallbacks)
    if resolution.rest or resolution.fallback_pending:
        return None
    return list(resolution.options)


def cache_gaps(
    query: LegQuery, resolution: LegResolution, fallbacks: Fallbacks | None
) -> tuple[str, ...]:
    """The trip destinations a search would still ask Google or a provider for."""
    if resolution.fallback_pending and fallbacks and fallbacks.may_buy:
        return query.trip_destinations
    return resolution.rest


def fetch_leg_options(
    query: LegQuery,
    *,
    store: FlightStore,
    budget: RequestBudget,
    fallbacks: Fallbacks | None = None,
    transport: LegTransport | None = None,
    cancel: Event | None = None,
    before_acquire: Callable[[], None] | None = None,
    before_request: Callable[[], None] | None = None,
    coverage: CacheCoverage | None = None,
) -> LegResolution:
    """Return what the cache answers for ``query`` and fetch only the rest.

    The rest goes to Google as one request with all the trip's origins
    (AGENTS.md: origins are never split) and is cached under its own query. A
    call counts once: a hit when Google is not asked, else a miss. Before a
    Google request ``before_acquire`` runs before the budget is charged and
    ``before_request`` after it, right before the transport call.

    Only for one trip destination Google answered empty, and only when
    ``fallbacks`` may buy, are its providers asked (ADR 0018); a paid request
    runs neither hook nor charges the budget.

    With ``coverage`` it reads only the cache: it records there what stays
    open and neither counts, fetches nor buys.
    """
    check_cancelled(cancel)
    resolution = resolve(query, store, fallbacks)
    if coverage is not None:
        coverage.record(query, cache_gaps(query, resolution, fallbacks))
        return resolution
    store.count(hit=not resolution.rest)
    options = resolution.options
    if resolution.rest:
        options = (
            *options,
            *_fetch_google(
                query,
                resolution.rest,
                store,
                budget,
                transport,
                cancel,
                before_acquire,
                before_request,
            ),
        )
    if options or not (query.single and fallbacks and fallbacks.providers):
        return LegResolution(options, ())
    if not fallbacks.may_buy:
        # Nothing is bought; what stays open is the cache's state, so a later
        # fetch that may buy, a deep search, still finds it. Google's empty
        # answer changed no paid entry, so the resolution above still holds.
        return LegResolution(options, (), resolution.fallback_pending)
    bought, pending = fallbacks.buy(query, store, cancel)
    return LegResolution(bought, (), pending)


def _fetch_google(
    query: LegQuery,
    rest: tuple[str, ...],
    store: FlightStore,
    budget: RequestBudget,
    transport: LegTransport | None,
    cancel: Event | None,
    before_acquire: Callable[[], None] | None,
    before_request: Callable[[], None] | None,
) -> tuple[FlightOption, ...]:
    """One Google request for the ``rest`` of ``query``, cached under its query."""
    asked = query.without_destinations(set(query.trip_destinations) - set(rest))
    if before_acquire:
        before_acquire()
    check_cancelled(cancel)
    budget.acquire()
    if before_request:
        before_request()
    fetch = transport if transport is not None else fli_api.fetch_leg
    fetched = fetch(
        asked.origins, asked.destinations, asked.day, asked.restrictions, asked.settings
    )
    # Dated by the store's clock also with the cache off, like a read.
    fetched_at = store.now()
    options = tuple(replace(option, fetched_at=fetched_at) for option in fetched)
    store.put_leg(asked, options, fetched_at=fetched_at)
    return options
