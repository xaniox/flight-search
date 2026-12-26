"""The market comparison in the history (ADR 0017), written and read.

Maps the results of a comparison to its history record and back, and finds the
stored comparison that answers a new one.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import cast
from uuid import UUID

from flight_search.booking_browser import BookingPageObservation
from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.fli_api import Money, VendorOffer
from flight_search.leg_options import Direction
from flight_search.market_compare import (
    ComparisonTarget,
    ConfirmedLeg,
    MarketLeg,
    MarketResult,
    comparison_payload,
    departure_hour_restriction,
    matches_physical,
    winner_code,
)
from flight_search.store import (
    ComparisonKind,
    ComparisonStatus,
    ConfirmationStatus,
    FlightStore,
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
        # The form of a vendor is not kept: it is large, and how long it holds is
        # unknown.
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


def _page(record: MarketVendorPageRecord) -> BookingPageObservation:
    return BookingPageObservation(
        page_no=record.page_no,
        finished_at=record.finished_at,
        outcome=record.outcome,
        offers=tuple(
            VendorOffer(
                vendor=offer.vendor,
                price=offer.price,
                currency=offer.currency,
                airline_direct=offer.airline_direct,
                fare_name=offer.fare_name,
                original=(
                    Money(offer.original_amount, offer.original_currency)
                    if offer.original_amount is not None
                    and offer.original_currency is not None
                    else None
                ),
            )
            for offer in record.offers
        ),
        error=record.error,
    )


def _confirmed(check: MarketVendorCheckRecord | None) -> ConfirmedLeg | None:
    """The vendor check of a record, None where nothing was checked."""
    if check is None or check.vendor_status is None:
        return None
    pages = tuple(_page(page) for page in check.pages)
    price = currency = None
    if check.chosen is not None:
        page_no, position = check.chosen
        [offers] = [page.offers for page in pages if page.page_no == page_no]
        price, currency = offers[position].price, offers[position].currency
    return ConfirmedLeg(
        check.vendor_status,
        price=price,
        currency=currency,
        error=check.vendor_error,
        pages=pages,
        chosen=check.chosen,
    )


def _market_leg(record: MarketLegRecord) -> MarketLeg:
    # Without ``raw_options``: a record read back lacks the options not selected.
    position = record.selected_position
    return MarketLeg(
        record.shopping_status,
        option=None if position is None else record.options[position],
        error=record.shopping_error,
    )


def _market_result(record: MarketResultRecord) -> MarketResult:
    legs = {leg.direction: leg for leg in record.legs}
    back = legs.get("ret")
    return MarketResult(
        record.market,
        record.name,
        _market_leg(legs["out"]),
        _market_leg(back) if back is not None else None,
        confirmed_outbound=_confirmed(legs["out"]),
        confirmed_return=_confirmed(back),
        confirmed_roundtrip=_confirmed(record.roundtrip),
    )


def _answers(
    record: MarketComparisonRecord, target: ComparisonTarget, settings: SearchSettings
) -> bool:
    """Whether the record checked all markets for the same flights and travellers."""

    def asked(of: SearchSettings) -> tuple:
        return of.adults, of.cabin, of.country, of.currency

    if record.status != "done" or record.shopping_error is not None:
        return False
    if asked(record.settings) != asked(settings):
        return False
    if not matches_physical(target.outbound, record.target_out):
        return False
    if target.return_option is None or record.target_ret is None:
        return target.return_option is record.target_ret
    return matches_physical(target.return_option, record.target_ret)


def stored_comparison(
    history: FlightStore, target: ComparisonTarget, settings: SearchSettings
) -> dict | None:
    """The last complete comparison of the target's flights for its adults, in the
    form of a finished one with ``stored_at``, or None.

    ``settings`` are those of the comparison. A comparison without any price is
    passed over. No vendor can be opened: the history keeps no forms.
    """
    for record in history.market_comparisons(
        target.outbound.origin,
        target.outbound.destination,
        target.outbound_date,
        target.return_date,
    ):
        if not _answers(record, target, settings):
            continue
        results = [_market_result(market) for market in record.markets]
        if winner_code(results) is None:
            continue
        payload = comparison_payload(
            target,
            results,
            settings,
            status=record.status,
            finished_at=record.finished_at,
            passes=2 if record.thorough else 1,
            error=record.error,
            vendor_error=record.vendor_error,
        )
        return {**payload, "stored_at": payload["checked_at"]}
    return None
