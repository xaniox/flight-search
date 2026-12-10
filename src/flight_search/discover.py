"""Phase 1: discover cheap prices for every destination airport and date.

The upstream calendar endpoint (``GetCalendarGraph``) is gated, so the current
transport fetches a page per date and batch. A batch includes all origins
and up to 10 destinations, with a limit of 14 airports in total. The cheapest
rows returned from each batch are used to rank cities by price.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date
from threading import Event
from time import monotonic

from flight_search import fli_api
from flight_search.cache import Cache
from flight_search.combine import (
    FlightOption,
    filter_airlines,
    filter_departures,
    filter_return_legs,
)
from flight_search.config import SearchSettings
from flight_search.fli_api import RequestBudget
from flight_search.leg_options import (
    Direction,
    LegTransport,
    SearchCancelled,
    fetch_leg_options,
)
from flight_search.windows import (
    DepartureWindow,
    HourBounds,
    ReturnWindow,
    restrictions_key,
)

logger = logging.getLogger(__name__)


class DiscoveryAborted(RuntimeError):
    """Raised when too many discovery batches fail to continue usefully."""


@dataclass(slots=True)
class AirportScreen:
    """Cheapest price seen per date for one destination airport."""

    iata: str
    out: dict[str, float] = field(default_factory=dict)
    ret: dict[str, float] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.out or self.ret)


SingleKey = tuple[str, date, Direction]
"""(airport code, day, direction) of one single fetch of an explicit airport."""
FetchKey = tuple[str, date, Direction]
"""(airport code, day, direction) of an airport in one fetch, batch or single."""
OutboundPriceKey = tuple[str, str, date]
"""(origin, destination airport, day) of an observed outbound price."""


@dataclass(slots=True)
class DiscoveryResult:
    screens: dict[str, AirportScreen]
    failures: list[str]
    requests: int
    singles: dict[SingleKey, tuple[FlightOption, ...]] = field(default_factory=dict)
    """The unfiltered options of each successful single fetch."""
    outbound_prices: dict[OutboundPriceKey, float] = field(default_factory=dict)
    """The cheapest outbound price per actual departure airport, destination
    airport and day, from every successful outbound fetch."""
    failed: set[FetchKey] = field(default_factory=set)
    """Each airport, day and direction of a fetch that failed, batch or single;
    ``failures`` holds the messages."""


def batch_codes(codes: Iterable[str], size: int) -> list[tuple[str, ...]]:
    ordered = list(codes)
    if size < 1:
        raise ValueError("batch size must be >= 1")
    return [tuple(ordered[i : i + size]) for i in range(0, len(ordered), size)]


def plan_batches(
    codes: Iterable[str], explicit: Collection[str], size: int
) -> tuple[list[tuple[str, ...]], list[str]]:
    """Split destination codes into sorted batches of ``size`` and single fetches.

    Every code in ``explicit`` is fetched alone; the others share batches.
    Each search mode plans and counts its fetches here, so the estimate, the
    progress and the run agree.
    """
    unique = set(codes)
    batches = batch_codes(sorted(unique.difference(explicit)), size)
    return batches, sorted(unique.intersection(explicit))


# Version of the discovery batch cache key. Both phases also reject payloads
# with missing required fields through options_from_cache.
CACHE_FORMAT = 3


def batch_key(
    origins: tuple[str, ...],
    batch: tuple[str, ...],
    day: date,
    direction: Direction,
    settings: SearchSettings,
    restrictions,
) -> dict:
    return {
        "phase": "discover",
        "format": CACHE_FORMAT,
        # Keeps its name "home", so the entries already cached stay valid and
        # save their requests (ADR 0005).
        "home": list(origins),
        "batch": list(batch),
        "date": day.isoformat(),
        "direction": direction,
        "restrictions": restrictions_key(restrictions),
        "settings": settings.cache_key(),
    }


DiscoveryJob = tuple[Direction, date, tuple[str, ...], dict]
"""(direction, day, destination codes, cache key) of one discovery fetch."""


def discovery_jobs(
    origins: tuple[str, ...],
    batches: list[tuple[str, ...]],
    singles: list[str],
    depart_dates: Iterable[date],
    return_dates: Iterable[date],
    settings: SearchSettings,
    depart_window: DepartureWindow,
    return_window: ReturnWindow,
) -> list[DiscoveryJob]:
    """Every discovery fetch with its cache key, for the run and the estimate.

    The batches, then the single fetches, for every departure date and then
    every return date.
    """
    groups = [*batches, *((code,) for code in singles)]
    legs: list[tuple[Direction, date, HourBounds | None]] = [
        *(("out", day, depart_window.restrictions()) for day in depart_dates),
        *(("ret", day, return_window.restrictions()) for day in return_dates),
    ]
    return [
        (
            direction,
            day,
            group,
            batch_key(origins, group, day, direction, settings, restrictions),
        )
        for direction, day, restrictions in legs
        for group in groups
    ]


def run_discovery(
    destinations: tuple[str, ...],
    origins: tuple[str, ...],
    depart_dates: list[date],
    return_dates: list[date],
    depart_window: DepartureWindow,
    return_window: ReturnWindow,
    settings: SearchSettings,
    cache: Cache,
    budget: RequestBudget,
    *,
    batch_size: int | None = None,
    concurrency: int = 6,
    progress: Callable[[int], None] | None = None,
    failure_ratio: float = 0.1,
    min_consecutive_failures: int = 8,
    airlines: frozenset[str] = frozenset(),
    allow_codeshare: bool = False,
    explicit: frozenset[str] = frozenset(),
    cancel: Event | None = None,
    transport: LegTransport | None = None,
) -> DiscoveryResult:
    """Price all destination airports for every distinct departure/return date.

    Only options that pass the airline check give a price; the cache keeps the
    unchecked options, so every airline list shares the same entries. Each
    ``explicit`` destination is fetched alone per date and direction, the rest
    in batches (ADR 0004); the result keeps the unfiltered options of
    the successful single fetches for the confirmation.
    """
    per_request = fli_api.destination_batch_size(len(origins), batch_size)
    batches, singles = plan_batches(destinations, explicit, per_request)
    explicit = frozenset(singles)
    jobs = discovery_jobs(
        origins,
        batches,
        singles,
        depart_dates,
        return_dates,
        settings,
        depart_window,
        return_window,
    )

    out_restrictions = depart_window.restrictions()
    ret_restrictions = return_window.restrictions()

    screens = {code: AirportScreen(code) for code in destinations}
    failures: list[str] = []
    failure_counts: Counter[str] = Counter()
    failure_examples: dict[str, str] = {}
    singles: dict[SingleKey, tuple[FlightOption, ...]] = {}
    outbound_prices: dict[OutboundPriceKey, float] = {}
    failed: set[FetchKey] = set()

    discovery_started = monotonic()
    logger.debug(
        "Starting %d batches from %s · up to %d destinations per batch · workers: %d",
        len(jobs),
        ", ".join(origins),
        per_request,
        concurrency,
    )
    done = 0
    request_count = 0

    def worker(direction: Direction, day: date, batch: tuple[str, ...], key: dict):
        nonlocal request_count
        started = monotonic()
        restrictions = out_restrictions if direction == "out" else ret_restrictions
        source = "cache"
        error = None
        received = within_window = matched = 0
        prices: dict[str, float] = {}
        origin_prices: dict[OutboundPriceKey, float] = {}
        unfiltered: tuple[FlightOption, ...] | None = None

        def charge() -> None:
            nonlocal source
            source = "request budget"

        def send() -> None:
            nonlocal source, request_count
            source = "Google"
            request_count += 1

        try:
            options = fetch_leg_options(
                key,
                trip_origins=origins,
                trip_destinations=batch,
                day=day,
                direction=direction,
                restrictions=restrictions,
                settings=settings,
                cache=cache,
                budget=budget,
                transport=transport,
                cancel=cancel,
                before_acquire=charge,
                before_request=send,
            )
            received = len(options)
            if len(batch) == 1 and batch[0] in explicit:
                unfiltered = tuple(options)
            if direction == "out":
                options = filter_departures(options, depart_window)
            else:
                options = filter_return_legs(options, return_window, day)
            within_window = len(options)
            options = filter_airlines(options, airlines, allow_codeshare)
            matched = len(options)
            wanted = set(batch)
            for option in options:
                code = option.destination if direction == "out" else option.origin
                if code not in wanted:
                    continue
                previous = prices.get(code)
                if previous is None or option.price < previous:
                    prices[code] = option.price
                if direction == "out":
                    route = (option.origin, code, day)
                    origin_prices[route] = min(
                        origin_prices.get(route, option.price), option.price
                    )
        except SearchCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - one bad batch must not kill the run
            kind = (
                exc.kind
                if isinstance(exc, fli_api.ProviderError)
                else type(exc).__name__
            )
            message = (
                str(exc)
                if isinstance(exc, fli_api.BudgetExceeded)
                else f"{kind}: {exc}"
            )
            if isinstance(exc, fli_api.ProviderError) and exc.status_code is not None:
                kind = f"HTTP {exc.status_code}"
            error = (kind, message)
            prices.clear()
            unfiltered = None
        route = "Outbound" if direction == "out" else "Return"
        airports = ", ".join(batch)
        elapsed_ms = (monotonic() - started) * 1000
        if error:
            logger.debug(
                "%s %s · %s · %s failed after %.0f ms · %s",
                route,
                day,
                airports,
                source,
                elapsed_ms,
                error[1],
            )
        else:
            logger.debug(
                "%s %s · %s · %s in %.0f ms · options: %d → %d (time) → %d (airline) "
                "· priced airports: %d",
                route,
                day,
                airports,
                source,
                elapsed_ms,
                received,
                within_window,
                matched,
                len(prices),
            )
        return direction, day, batch, prices, error, unfiltered, origin_prices

    consecutive = 0
    aborted = False
    all_jobs = list(jobs)

    def handle(result) -> None:
        nonlocal done, consecutive
        direction, day, batch, prices, error, unfiltered, origin_prices = result
        done += 1
        if progress:
            progress(done)
        if error:
            kind, message = error
            failure = f"{direction} {day} {','.join(batch)}: {message}"
            failures.append(failure)
            failure_counts[kind] += 1
            failure_examples.setdefault(kind, failure)
            consecutive += 1
            for code in batch:
                screens[code].errors.append(message)
                failed.add((code, day, direction))
            return
        consecutive = 0
        if unfiltered is not None:
            singles[(batch[0], day, direction)] = unfiltered
        outbound_prices.update(origin_prices)
        day_key = day.isoformat()
        for code, price in prices.items():
            screen = screens[code]
            target = screen.out if direction == "out" else screen.ret
            previous = target.get(day_key)
            if previous is None or price < previous:
                target[day_key] = float(price)

    if concurrency <= 1:
        for job in all_jobs:
            handle(worker(*job))
            if failures and consecutive >= min_consecutive_failures:
                aborted = True
                break
    else:
        with ThreadPoolExecutor(
            max_workers=concurrency, thread_name_prefix="discovery"
        ) as pool:
            try:
                futures = {pool.submit(worker, *job): job for job in all_jobs}
                for future in as_completed(futures):
                    handle(future.result())
                    if failures:
                        failure_ratio_now = len(failures) / max(done, 1)
                        if consecutive >= min_consecutive_failures or (
                            done >= 20 and failure_ratio_now > failure_ratio
                        ):
                            aborted = True
                            for pending in futures:
                                pending.cancel()
                            break
            except BaseException:
                # Ctrl-C, also while submitting: drop the queued requests;
                # running ones end on their own.
                pool.shutdown(cancel_futures=True)
                raise

    logger.debug(
        "%s in %.0f ms · %d/%d batches processed, %d failed · Google requests: %d",
        "Aborted" if aborted else "Finished",
        (monotonic() - discovery_started) * 1000,
        done,
        len(jobs),
        len(failures),
        request_count,
    )
    if aborted:
        counts = failure_counts.most_common()
        summary = ", ".join(f"{kind}: {count}" for kind, count in counts)
        examples = "\n".join(
            f"Example ({kind}): {failure_examples[kind]}" for kind, _ in counts[:3]
        )
        raise DiscoveryAborted(
            f"{len(failures)} of {done} processed discovery batches failed. "
            f"Causes: {summary}.\n{examples}\n"
            "Use --debug to show per-batch diagnostics."
        )

    return DiscoveryResult(
        screens=screens,
        failures=failures,
        requests=request_count,
        singles=singles,
        outbound_prices=outbound_prices,
        failed=failed,
    )
