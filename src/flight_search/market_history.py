"""The results of a market comparison as rows of the history (ADR 0017)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from uuid import uuid4

from flight_search.booking_browser import BrowserBooking
from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.market_compare import (
    ComparisonTarget,
    MarketLeg,
    MarketResult,
    departure_hour_restriction,
)
from flight_search.store import (
    OPTION_FORMAT,
    canonical_json,
    option_columns,
    option_payload,
    seconds,
)


def comparison_rows(
    target: ComparisonTarget,
    results: Iterable[MarketResult],
    settings: SearchSettings,
    *,
    status: str,
    thorough: bool,
    started_at: datetime,
    finished_at: datetime,
    planned_markets: int,
    errors: Mapping[str, str | None],
) -> tuple[dict, dict[str, list[dict]]]:
    """An ended comparison as ``FlightStore.put_market_comparison`` takes it.

    ``errors`` holds ``error``, ``shopping_error`` and ``vendor_error``.
    """
    back = target.return_option
    comparison = {
        "attempt_id": str(uuid4()),
        "kind": target.kind,
        "status": status,
        "thorough": int(thorough),
        "started_at": seconds(started_at),
        "finished_at": seconds(finished_at),
        "planned_markets": planned_markets,
        "settings": canonical_json(settings.cache_key()),
        "option_format": OPTION_FORMAT,
        "target_out": option_payload(target.outbound),
        "target_ret": option_payload(back) if back else None,
        **_route(target),
        **errors,
    }
    rows: dict[str, list[dict]] = {
        "market_result": [],
        "market_leg": [],
        "market_shopping_option": [],
        "market_vendor_page": [],
        "market_vendor_offer": [],
    }
    for result in results:
        market = {"market": result.code}
        rows["market_result"].append(
            {
                **market,
                "name": result.name,
                "status": result.status,
                "shopping_total": result.total,
                "confirmed_total": result.confirmed_total,
                "ranking_total": result.best_total,
                "confirmation_status": result.confirmation_status,
                "vendor_eligible": int(result.vendor_eligible),
            }
        )
        out = {**market, "direction": "out"}
        _add_leg(rows, out, target.outbound, result.outbound, result.confirmed_outbound)
        if back is not None and result.return_leg is not None:
            ret = {**market, "direction": "ret"}
            _add_leg(rows, ret, back, result.return_leg, result.confirmed_return)
        _add_pages(rows, {**market, "direction": "both"}, result.confirmed_roundtrip)
    return comparison, rows


def _route(target: ComparisonTarget) -> dict:
    """The columns of a comparison that name its route and days."""
    back = target.return_date
    return {
        "origin": target.outbound.origin,
        "destination": target.outbound.destination,
        "out_day": target.outbound_date.isoformat(),
        "ret_day": back.isoformat() if back else None,
    }


def _add_leg(
    rows: dict[str, list[dict]],
    key: dict,
    flight: FlightOption,
    leg: MarketLeg,
    booking: BrowserBooking,
) -> None:
    asked_at = leg.shopping_finished_at
    if leg.raw_options is not None:
        fetch_state = "received"
    else:
        fetch_state = "not_requested" if asked_at is None else "request_failed"
    window = departure_hour_restriction(flight)
    rows["market_leg"].append(
        {
            **key,
            "departure_hour": window.earliest_departure if window else None,
            "shopping_fetch_state": fetch_state,
            "shopping_finished_at": seconds(asked_at) if asked_at else None,
            "shopping_status": leg.status,
            "shopping_error": leg.error,
            "vendor_status": booking.status,
            "vendor_error": booking.error,
        }
    )
    rows["market_shopping_option"] += [
        {
            **key,
            "position": position,
            **option_columns(option),
            "selected": int(position == leg.selected_position),
        }
        for position, option in enumerate(leg.raw_options or ())
    ]
    _add_pages(rows, key, booking)


def _add_pages(rows: dict[str, list[dict]], key: dict, booking: BrowserBooking) -> None:
    chosen = next(iter(booking.offers), None)
    for page in booking.pages:
        page_key = {**key, "page_no": page.page_no}
        rows["market_vendor_page"].append(
            {
                **page_key,
                "finished_at": seconds(page.finished_at),
                "outcome": page.outcome,
                "error": page.error,
            }
        )
        # Without the form that opens a vendor: it is large, and how long it holds
        # is unknown.
        rows["market_vendor_offer"] += [
            {
                **page_key,
                "position": position,
                "vendor": offer.vendor,
                "price": offer.price,
                "currency": offer.currency,
                "original_amount": offer.original.amount if offer.original else None,
                "original_currency": (
                    offer.original.currency if offer.original else None
                ),
                "airline_direct": int(offer.airline_direct),
                "fare_name": offer.fare_name,
                "chosen": int(offer is chosen),
            }
            for position, offer in enumerate(page.offers)
        ]
