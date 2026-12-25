"""The results of a market comparison as its history record (ADR 0017)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import cast
from uuid import UUID

from flight_search.booking_browser import BookingPageObservation
from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.leg_options import Direction
from flight_search.market_compare import (
    ComparisonTarget,
    ConfirmedLeg,
    MarketLeg,
    MarketResult,
    departure_hour_restriction,
)
from flight_search.store import (
    ComparisonKind,
    ComparisonStatus,
    ConfirmationStatus,
    MarketComparisonRecord,
    MarketLegRecord,
    MarketResultRecord,
    MarketVendorCheckRecord,
    MarketVendorOfferRecord,
    MarketVendorPageRecord,
    ShoppingStatus,
    VendorStatus,
)


def _page_record(page: BookingPageObservation) -> MarketVendorPageRecord:
    return MarketVendorPageRecord(
        page_no=page.page_no,
        finished_at=page.finished_at,
        outcome=page.outcome,
        # The form of a vendor is not kept: it is large and soon of no use.
        offers=tuple(
            MarketVendorOfferRecord(
                vendor=offer.vendor,
                price=offer.price,
                currency=offer.currency,
                airline_direct=offer.airline_direct,
                fare_name=offer.fare_name,
                original_amount=offer.original.amount if offer.original else None,
                original_currency=offer.original.currency if offer.original else None,
            )
            for offer in page.offers
        ),
        error=page.error,
    )


def _vendor_check(confirmed: ConfirmedLeg | None) -> MarketVendorCheckRecord:
    if confirmed is None:
        return MarketVendorCheckRecord(None, None, (), None)
    return MarketVendorCheckRecord(
        vendor_status=cast(VendorStatus, confirmed.status),
        vendor_error=confirmed.error,
        pages=tuple(_page_record(page) for page in confirmed.pages),
        chosen=confirmed.chosen,
    )


def _leg_record(
    direction: Direction,
    target: FlightOption,
    leg: MarketLeg,
    confirmed: ConfirmedLeg | None,
) -> MarketLegRecord:
    if leg.raw_options is not None:
        fetch_state = "received"
    elif leg.shopping_finished_at is not None:
        fetch_state = "request_failed"
    else:
        fetch_state = "not_requested"
    bounds = departure_hour_restriction(target)
    check = _vendor_check(confirmed)
    return MarketLegRecord(
        direction=direction,
        departure_hour=bounds.earliest_departure if bounds is not None else None,
        shopping_fetch_state=fetch_state,
        shopping_finished_at=leg.shopping_finished_at,
        shopping_status=cast(ShoppingStatus, leg.status),
        shopping_error=leg.error,
        options=leg.raw_options or (),
        selected_position=leg.selected_position,
        vendor_status=check.vendor_status,
        vendor_error=check.vendor_error,
        pages=check.pages,
        chosen=check.chosen,
    )


def history_record(
    target: ComparisonTarget,
    results: Iterable[MarketResult],
    settings: SearchSettings,
    *,
    attempt_id: UUID,
    status: str,
    thorough: bool,
    started_at: datetime,
    finished_at: datetime,
    planned_markets: int,
    errors: Mapping[str, str | None],
) -> MarketComparisonRecord:
    """Map a finished comparison to its history record; no I/O.

    ``errors`` holds ``error``, ``shopping_error`` and ``vendor_error``.
    """
    markets = []
    for result in results:
        legs = [
            _leg_record(
                "out", target.outbound, result.outbound, result.confirmed_outbound
            )
        ]
        if result.return_leg is not None and target.return_option is not None:
            legs.append(
                _leg_record(
                    "ret",
                    target.return_option,
                    result.return_leg,
                    result.confirmed_return,
                )
            )
        markets.append(
            MarketResultRecord(
                market=result.code,
                name=result.name,
                status=cast(ShoppingStatus, result.status),
                shopping_total=result.total,
                confirmed_total=result.confirmed_total,
                ranking_total=result.best_total,
                confirmation_status=cast(
                    ConfirmationStatus, result.confirmation_status
                ),
                vendor_eligible=result.vendor_eligible,
                legs=tuple(legs),
                roundtrip=(
                    _vendor_check(result.confirmed_roundtrip)
                    if result.confirmed_roundtrip is not None
                    else None
                ),
            )
        )
    return MarketComparisonRecord(
        attempt_id=attempt_id,
        kind=cast(ComparisonKind, target.kind),
        status=cast(ComparisonStatus, status),
        thorough=thorough,
        started_at=started_at,
        finished_at=finished_at,
        planned_markets=planned_markets,
        settings=settings,
        out_day=target.outbound_date,
        ret_day=target.return_date,
        target_out=target.outbound,
        target_ret=target.return_option,
        markets=tuple(markets),
        error=errors.get("error"),
        shopping_error=errors.get("shopping_error"),
        vendor_error=errors.get("vendor_error"),
    )
