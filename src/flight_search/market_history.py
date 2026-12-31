"""The market comparison in the history (ADR 0017), written and read.

Turns the results of a comparison into rows and back, and finds the stored
comparison that answers a new one.
"""

from __future__ import annotations

import logging
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from itertools import groupby
from operator import itemgetter
from uuid import uuid4

from flight_search.booking_browser import BookingPageObservation, BrowserBooking
from flight_search.combine import OPTION_ADAPTER, FlightOption
from flight_search.config import SearchSettings
from flight_search.fli_api import Money, VendorOffer
from flight_search.market_compare import (
    ComparisonTarget,
    MarketLeg,
    MarketResult,
    comparison_payload,
    departure_hour_restriction,
    matches_physical,
    target_for_flights,
    winner_code,
)
from flight_search.store import (
    MIN_READABLE_FORMAT,
    OPTION_FORMAT,
    FlightStore,
    canonical_json,
    option_columns,
    option_payload,
    seconds,
)

logger = logging.getLogger(__name__)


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


def stored_comparison(
    history: FlightStore, target: ComparisonTarget, settings: SearchSettings
) -> dict | None:
    """The last complete comparison of the target's flights for its adults, in the
    form of a finished one with ``stored_at``, or None.

    ``settings`` are those of the comparison. One without any price is passed
    over, and so is one this code cannot read. No vendor can be opened: the
    history keeps no forms.
    """
    for head in history.market_rows(
        "market_comparisons",
        **_route(target),
        **_selection(settings),
    ):
        try:
            if not _same_flights(target, head):
                continue
            results = _stored_results(history, head["id"], settings.currency)
        except ValueError as exc:
            _log_unreadable(head, exc)
            continue
        if winner_code(results) is None:
            continue
        return _stored_payload(head, target, results, settings)
    return None


def _log_unreadable(head: sqlite3.Row, exc: ValueError) -> None:
    cause = type(exc).__name__
    logger.debug("Unreadable market comparison %d: %s", head["id"], cause)


def _selection(settings: SearchSettings) -> dict:
    return {
        "adults": settings.adults,
        "cabin": settings.cabin,
        "country": settings.country,
        "currency": settings.currency,
        "min_format": MIN_READABLE_FORMAT,
    }


def _id_day(flight_id: str) -> str:
    return flight_id.split("@", 1)[1][:10]


def cached_flight(
    history: FlightStore, flight_id: str, settings: SearchSettings
) -> FlightOption | None:
    for row in history.market_rows(
        "flight_options_on", day=_id_day(flight_id), **_selection(settings)
    ):
        try:
            option = OPTION_ADAPTER.validate_json(row["payload"])
        except ValueError:
            continue
        if option.identity == flight_id:
            return option
    return None


def stored_comparison_by_id(
    history: FlightStore,
    outbound_id: str,
    return_id: str | None,
    settings: SearchSettings,
) -> dict | None:
    for head in history.market_rows(
        "market_comparisons_on",
        out_day=_id_day(outbound_id),
        ret_day=_id_day(return_id) if return_id is not None else None,
        **_selection(settings),
    ):
        try:
            outbound = OPTION_ADAPTER.validate_json(head["target_out"])
            if outbound.identity != outbound_id:
                continue
            returning = (
                OPTION_ADAPTER.validate_json(head["target_ret"])
                if return_id is not None
                else None
            )
            if returning is not None and returning.identity != return_id:
                continue
            results = _stored_results(history, head["id"], settings.currency)
        except ValueError as exc:
            _log_unreadable(head, exc)
            continue
        if winner_code(results) is not None:
            target = target_for_flights(outbound, returning, adults=settings.adults)
            return _stored_payload(head, target, results, settings)
    return None


def _stored_payload(
    head: sqlite3.Row,
    target: ComparisonTarget,
    results: list[MarketResult],
    settings: SearchSettings,
) -> dict:
    payload = comparison_payload(
        target,
        results,
        settings,
        status="done",
        finished_at=datetime.fromtimestamp(head["finished_at"], UTC),
        passes=2 if head["thorough"] else 1,
        error=head["error"],
        vendor_error=head["vendor_error"],
        vendor_forms=False,
    )
    return {**payload, "stored_at": payload["checked_at"]}


def _same_flights(target: ComparisonTarget, head: sqlite3.Row) -> bool:
    flights = [(target.outbound, head["target_out"])]
    if target.return_option is not None:
        flights.append((target.return_option, head["target_ret"]))
    for flight, payload in flights:
        stored = OPTION_ADAPTER.validate_json(payload)
        if flight.identity != stored.identity and not matches_physical(flight, stored):
            return False
    return True


def _stored_results(
    history: FlightStore, comparison_id: int, currency: str
) -> list[MarketResult]:
    pages: dict[tuple[str, str], list[BookingPageObservation]] = defaultdict(list)
    for (market, direction, page_no), group in groupby(
        history.market_rows("market_vendor_offers_of", comparison_id=comparison_id),
        itemgetter("market", "direction", "page_no"),
    ):
        rows = list(group)
        pages[market, direction].append(
            BookingPageObservation(
                page_no=page_no,
                finished_at=datetime.fromtimestamp(rows[0]["finished_at"], UTC),
                outcome=rows[0]["outcome"],
                offers=tuple(
                    _offer(row) for row in rows if row["position"] is not None
                ),
                error=rows[0]["error"],
            )
        )

    def booking(market: str, direction: str) -> BrowserBooking:
        return BrowserBooking(tuple(pages[market, direction]), currency)

    results = []
    for (market, name), group in groupby(
        history.market_rows("market_legs_of", comparison_id=comparison_id),
        itemgetter("market", "name"),
    ):
        legs = {row["direction"]: _leg(row) for row in group}
        results.append(
            MarketResult(
                market,
                name,
                legs["out"],
                legs.get("ret"),
                confirmed_outbound=booking(market, "out"),
                confirmed_return=booking(market, "ret"),
                confirmed_roundtrip=booking(market, "both"),
            )
        )
    return results


def _offer(row: sqlite3.Row) -> VendorOffer:
    amount = row["original_amount"]
    return VendorOffer(
        vendor=row["vendor"],
        price=row["price"],
        currency=row["currency"],
        airline_direct=bool(row["airline_direct"]),
        fare_name=row["fare_name"],
        original=None if amount is None else Money(amount, row["original_currency"]),
    )


def _leg(row: sqlite3.Row) -> MarketLeg:
    payload = row["payload"]
    return MarketLeg(
        row["shopping_status"],
        option=None if payload is None else OPTION_ADAPTER.validate_json(payload),
        error=row["shopping_error"],
    )
