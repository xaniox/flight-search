"""What every flight transport shares, Google's and the paid fallbacks'.

The call that fetches one flight (``LegTransport``) and its failure
(``ProviderError``). Provider-neutral, so a paid client imports neither
``fli_api`` nor the fetch core (ADR 0018).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.windows import HourBounds

LegTransport = Callable[
    [
        tuple[str, ...],
        tuple[str, ...],
        date,
        HourBounds | None,
        SearchSettings,
    ],
    list[FlightOption],
]
"""Fetches the one-way options of one flight: (origins, destinations, day,
restrictions, settings), the airports named as the flight goes."""


class ProviderError(RuntimeError):
    """A failure of the flight provider, with its HTTP status code if known."""

    def __init__(self, message: str, *, status_code: int | None, kind: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.kind = kind
        """The provider's name for the failure, used where no status code is known."""

    @property
    def key_rejected(self) -> bool:
        """The provider rejected the API key."""
        return self.status_code in (401, 403)

    @property
    def ends_job(self) -> bool:
        """A paid provider's status that will not change within a job: a
        rejected key, an account without searches (docs/behaviour.md, Paid
        fallbacks)."""
        return self.status_code in (401, 403, 429)
