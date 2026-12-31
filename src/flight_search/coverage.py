"""Interpret planned and completed fetches for price matrix cells."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flight_search.leg_options import Direction
    from flight_search.store import LegQuery


class CacheCoverage:
    """Track what a cache-only search could answer, including empty answers."""

    def __init__(self) -> None:
        self._remaining: dict[LegQuery, tuple[str, ...]] = {}

    def record(self, query: LegQuery, remaining: tuple[str, ...]) -> None:
        self._remaining[query] = remaining

    def reread(self, remaining: Callable[[LegQuery], tuple[str, ...]]) -> None:
        """Ask the open queries again after a job put answers into the cache."""
        for query, still_open in self._remaining.items():
            if still_open:
                self._remaining[query] = remaining(query)

    @property
    def status(self) -> str:
        if all(
            len(still_open) == len(query.trip_destinations)
            for query, still_open in self._remaining.items()
        ):
            return "empty"
        return "partial" if any(self._remaining.values()) else "complete"

    def missing(self, code: str, day: date, direction: Direction) -> bool:
        return any(
            code in still_open and (query.day, query.direction) == (day, direction)
            for query, still_open in self._remaining.items()
        )


def cell_state(
    *,
    allowed: bool,
    price: float | None,
    failed: bool,
    estimate: float | None = None,
    missing: bool = False,
) -> str:
    """Known prices take precedence over a failure fetching other options."""
    if not allowed:
        return "excluded"
    if price is not None:
        return "found"
    if estimate is not None:
        return "estimate"
    if failed:
        return "failed"
    return "uncached" if missing else "empty"
