"""Encode CLI result links using the browser's field names (ADR 0007)."""

from dataclasses import dataclass
from datetime import time
from typing import Any
from urllib.parse import urlencode

from flight_search.config import WEEKDAY_NAMES, SearchSettings
from flight_search.windows import DepartureWindow, ReturnWindow


@dataclass(frozen=True, slots=True)
class WebLink:
    url: str | None
    reason: str | None = None

    def fields(self) -> dict[str, str | None]:
        fields = {"web_url": self.url}
        if self.reason is not None:
            fields["web_url_reason"] = self.reason
        return fields


def _encoded(fields: dict[str, str]) -> str:
    return urlencode(fields, safe=",:")


def _clock(value: time | None) -> str:
    return value.isoformat(timespec="minutes") if value is not None else ""


def search_url(
    base: str,
    query: dict[str, Any],
    departure: DepartureWindow,
    returning: ReturnWindow | None = None,
) -> str:
    """Translate the effective query in the CLI payload into browser fields."""
    settings = query["settings"]
    fields = {
        "mode": "roundtrip" if returning is not None else "oneway",
        "origin": ",".join(query["origins"]),
        "start": query["start"],
        "end": query["end"],
        "region": ",".join(query["regions"] or ()),
        "countries": ",".join(query["countries"] or ()),
        "dest": ",".join(
            (*(query["dest"] or ()), *(query["added_destinations"] or ()))
        ),
        "airlines": ",".join(query["airlines"]),
        "depart_days": ",".join(WEEKDAY_NAMES[index] for index in query["depart_days"]),
        "adults": str(settings["adults"]),
        "max_stops": settings["max_stops"],
        "cabin": settings["cabin"],
        "depart_after": _clock(departure.after),
        "depart_before": _clock(departure.before),
        "allow_codeshare": "true" if query["allow_codeshare"] else "",
    }
    if returning is not None:
        fields.update(
            return_days=",".join(
                WEEKDAY_NAMES[index] for index in query["return_days"]
            ),
            min_nights=str(query["min_nights"]),
            max_nights=str(query["max_nights"]),
            return_depart_after=_clock(returning.depart_after),
            return_arrive_before=_clock(returning.arrive_before),
        )
    return (
        f"{base}/?{_encoded({name: value for name, value in fields.items() if value})}"
    )


def add_search_links(payload: dict[str, Any], link: WebLink) -> None:
    payload.update(link.fields())
    if link.url is None:
        return
    for key in ("results", "best_per_city"):
        for hit in payload[key]:
            flight = ",".join(
                hit[direction]["flight"]
                for direction in ("outbound", "return")
                if direction in hit
            )
            hit["web_url"] = f"{link.url}&{_encoded({'flight': flight})}"


def comparison_url(
    base: str, outbound: str, returning: str | None, settings: SearchSettings
) -> str:
    fields = {
        "flight": ",".join(filter(None, (outbound, returning))),
        "compare": "true",
        "adults": str(settings.adults),
        "cabin": settings.cabin,
    }
    return f"{base}/?{_encoded(fields)}"
