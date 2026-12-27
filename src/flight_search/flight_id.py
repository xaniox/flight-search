"""The readable identity shared by search results and flight lookups (ADR 0010)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date

_SEGMENT = re.compile(r"([A-Z0-9]{2})([0-9]+[A-Z]?)(?:@(\d{4}-\d{2}-\d{2}))?")


def _number(value: str) -> str:
    return re.sub(r"^0+(?=[0-9])", "", value.upper())


def format_flight_id(segments: Iterable[tuple[str, str, str]]) -> str:
    """Use each segment's local departure date only when it changes."""
    parts = []
    previous_day = None
    for airline, number, day in segments:
        part = f"{airline.upper()}{_number(number)}"
        if day != previous_day:
            part = f"{part}@{day}"
        parts.append(part)
        previous_day = day
    return "+".join(parts)


def normalize_flight_id(value: str) -> str:
    """Validate and canonicalize a typed ID for one flight or connection."""
    segments: list[tuple[str, str, str]] = []
    day = None
    for part in value.strip().upper().split("+"):
        match = _SEGMENT.fullmatch(part)
        if match is None:
            raise ValueError(f"Invalid flight ID: {value!r}.")
        airline, number, explicit_day = match.groups()
        if explicit_day is not None:
            try:
                day = date.fromisoformat(explicit_day).isoformat()
            except ValueError as exc:
                raise ValueError(f"Invalid flight ID: {value!r}.") from exc
        if day is None:
            raise ValueError(f"Invalid flight ID: {value!r}.")
        segments.append((airline, number, day))
    return format_flight_id(segments)
