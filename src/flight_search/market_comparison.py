"""Run and record one planned market comparison (ADR 0006, ADR 0017)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Event
from typing import Any, Literal

from filelock import FileLock, Timeout

from flight_search import market_compare, market_history
from flight_search.booking_browser import MEAN_PAUSE_SECONDS
from flight_search.config import SearchSettings
from flight_search.store import FlightStore, StoreError

logger = logging.getLogger(__name__)


class ComparisonBusy(RuntimeError):
    """The cache already has an active market comparison."""


@contextmanager
def comparison_slot(history: FlightStore) -> Generator[None]:
    """Allow one comparison per cache at a time, across the CLI and the browser."""
    if not history.active:
        yield
        return
    lock = FileLock(
        history.path.with_name("market-comparison.lock"),
        blocking=False,
        # The browser server releases the slot in the thread of the job.
        thread_local=False,
    )
    try:
        lock.acquire()
    except Timeout as exc:
        raise ComparisonBusy("A market comparison is already running.") from exc
    except OSError as exc:
        raise StoreError(f"Could not lock market comparison: {exc}") from exc
    try:
        yield
    finally:
        lock.release()


def estimated_seconds(vendor_requests: int) -> int:
    """A minute for shopping, followed by the pauses between vendor pages."""
    return 60 + round(vendor_requests * MEAN_PAUSE_SECONDS)


@dataclass(frozen=True, slots=True)
class ComparisonOutcome:
    """Completed market data and the selected adapter's checked projection."""

    status: Literal["done", "cancelled", "error"]
    results: tuple[market_compare.MarketResult, ...]
    payload: dict[str, Any]


def run_market_comparison(
    plan: market_compare.MarketComparisonPlan,
    settings: SearchSettings,
    *,
    history: FlightStore,
    started_at: datetime,
    concurrency: int,
    thorough: bool,
    all_markets: bool,
    cancel: Event,
    on_phase: Callable[[str, int, int], None],
    settle: Callable[[], bool],
    vendor_forms: bool = True,
) -> ComparisonOutcome:
    """Finish a job and record its available prices before returning its result.

    The caller owns the store and the comparison slot. Its ``settle`` closes the
    cancellation window and says whether cancellation arrived before that close.
    """
    target = plan.target
    status: Literal["done", "cancelled", "error"] = "done"
    error = None
    stopped = False
    job: market_compare.MarketComparisonJob | None = None
    try:
        job = market_compare.MarketComparisonJob(
            plan,
            settings,
            workers=concurrency,
            browser_concurrency=concurrency,
            thorough=thorough,
            all_markets=all_markets,
        )
        job.run(cancel=cancel, on_phase=on_phase)
        if settle():
            status = "cancelled"
        elif job.stopped_at_own_market:
            stopped = True
        elif job.results and all(result.status == "failed" for result in job.results):
            status = "error"
            error = "No market could be compared."
    except Exception as exc:
        logger.exception("Market comparison failed")
        settle()
        status = "error"
        error = str(exc) or type(exc).__name__

    results = job.results if job is not None else []
    vendor_error = job.vendor_error if job is not None else None
    shopping_error = job.shopping_error if job is not None else None
    finished_at = datetime.now(UTC)

    try:
        payload = market_compare.comparison_payload(
            target,
            results,
            settings,
            status=status,
            finished_at=finished_at,
            passes=plan.passes,
            error=error,
            vendor_error=vendor_error,
            shopping_error=shopping_error,
            stopped=stopped,
            vendor_forms=vendor_forms,
        )
    except Exception as exc:
        logger.exception("Market comparison finalisation failed")
        # Browser and history both end as error (ADR 0017).
        status = "error"
        error = str(exc) or type(exc).__name__
        payload = {
            "status": status,
            "phase": "done",
            "error": error,
            "winner": None,
            "current": settings.country,
            "checked_at": finished_at.isoformat(),
        }

    if history.active:
        payload["history_save_failed"] = False
        if results:
            try:
                history.put_market_comparison(
                    *market_history.comparison_rows(
                        target,
                        results,
                        settings,
                        status=status,
                        thorough=thorough,
                        started_at=started_at,
                        finished_at=finished_at,
                        planned_markets=len(plan.markets),
                        errors={
                            "error": error,
                            "shopping_error": (
                                market_compare.OWN_MARKET_STOP
                                if stopped
                                else shopping_error
                            ),
                            "vendor_error": vendor_error,
                        },
                    )
                )
            except Exception:
                logger.exception("Market comparison not saved to history")
                payload["history_save_failed"] = True
    return ComparisonOutcome(status, tuple(results), payload)
