"""Hand-built records of the market history (ADR 0017).

``comparison()`` is a valid pair comparison over two markets with every kind of
row: a matched option among other options, a currency mismatch, an empty
answer, a vendor check over two pages with the chosen offer on the second one,
a page in another currency and a failed page. ``full_size()`` is a pair
comparison of the size the history must hold.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from fake_flights import flight_leg, flight_option

from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.store import (
    MarketComparisonRecord,
    MarketLegRecord,
    MarketResultRecord,
    MarketVendorOfferRecord,
    MarketVendorPageRecord,
)

DAY = date(2027, 3, 25)
RETURN_DAY = date(2027, 3, 27)
# The own market is Germany, the reference currency the euro.
SETTINGS = SearchSettings(currency="EUR", country="DE", language="de-DE")
ATTEMPT = UUID("0b6f3c1e-8f0a-4c55-9d7e-2a1b3c4d5e6f")
STARTED = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)
SHOPPED = STARTED + timedelta(minutes=1)
FINISHED = STARTED + timedelta(minutes=10)


def option(
    origin: str,
    destination: str,
    when: datetime,
    price: float = 100.0,
    *,
    currency: str = "EUR",
    number: str = "100",
) -> FlightOption:
    leg = flight_leg(origin, destination, when, number=number)
    return replace(flight_option([leg], price), currency=currency)


OUT = option("FRA", "LIS", datetime(2027, 3, 25, 18, 0))
OTHER_OUT = option("FRA", "LIS", datetime(2027, 3, 25, 18, 30), 85.0, number="777")
RET = option("LIS", "FRA", datetime(2027, 3, 27, 10, 0), number="101")
OUT_USD = replace(OUT, price=110.0, currency="USD")


def offer(
    vendor: str | None,
    price: float,
    currency: str | None = "EUR",
    *,
    direct: bool = False,
    fare: str | None = None,
) -> MarketVendorOfferRecord:
    return MarketVendorOfferRecord(
        vendor=vendor,
        price=price,
        currency=currency,
        airline_direct=direct,
        fare_name=fare,
    )


def page(
    page_no: int,
    offers=(),
    *,
    outcome: str = "parsed",
    error: str | None = None,
    finished_at: datetime = FINISHED,
) -> MarketVendorPageRecord:
    return MarketVendorPageRecord(
        page_no=page_no,
        finished_at=finished_at,
        outcome=outcome,  # ty: ignore[invalid-argument-type]
        offers=tuple(offers),
        error=error,
    )


def leg(
    direction: str,
    options=(),
    selected: int | None = None,
    *,
    status: str = "priced",
    fetch_state: str = "received",
    shopping_error: str | None = None,
    departure_hour: int | None = None,
    vendor_status: str | None = None,
    vendor_error: str | None = None,
    pages=(),
    chosen: tuple[int, int] | None = None,
) -> MarketLegRecord:
    return MarketLegRecord(
        direction=direction,  # ty: ignore[invalid-argument-type]
        departure_hour=departure_hour,
        shopping_fetch_state=fetch_state,  # ty: ignore[invalid-argument-type]
        shopping_finished_at=None if fetch_state == "not_requested" else SHOPPED,
        shopping_status=status,  # ty: ignore[invalid-argument-type]
        shopping_error=shopping_error,
        options=tuple(options),
        selected_position=selected,
        vendor_status=vendor_status,  # ty: ignore[invalid-argument-type]
        vendor_error=vendor_error,
        pages=tuple(pages),
        chosen=chosen,
    )


# Page 1 of the outbound lists an airline and an OTA, page 2 the cheaper OTA
# the comparison took; the return's page 1 quotes dollars only, page 2 failed.
GERMANY_PAGES = (
    page(1, [offer("TAP", 95.0, direct=True, fare="Basic"), offer("Opodo", 99.0)]),
    page(2, [offer("Kiwi", 90.0)]),
)
GERMANY_RETURN_PAGES = (
    page(1, [offer("Opodo", 80.0, "USD")]),
    page(2, outcome="failed", error="RuntimeError: second context failed"),
)


def germany() -> MarketResultRecord:
    return MarketResultRecord(
        market="DE",
        name="Germany",
        status="priced",
        shopping_total=200.0,
        confirmed_total=190.0,
        ranking_total=190.0,
        confirmation_status="partial",
        vendor_eligible=True,
        legs=(
            leg(
                "out",
                [OTHER_OUT, OUT],
                1,
                departure_hour=18,
                vendor_status="full",
                pages=GERMANY_PAGES,
                chosen=(2, 0),
            ),
            leg(
                "ret",
                [RET],
                0,
                departure_hour=10,
                vendor_status="partial",
                pages=GERMANY_RETURN_PAGES,
            ),
        ),
    )


def united_states() -> MarketResultRecord:
    return MarketResultRecord(
        market="US",
        name="United States",
        status="currency_mismatch",
        shopping_total=None,
        confirmed_total=None,
        ranking_total=None,
        confirmation_status="none",
        vendor_eligible=False,
        legs=(
            leg("out", [OUT_USD], 0, status="currency_mismatch", departure_hour=18),
            leg("ret", [], None, status="not_seen", departure_hour=10),
        ),
    )


def comparison(**changes) -> MarketComparisonRecord:
    record = MarketComparisonRecord(
        attempt_id=ATTEMPT,
        kind="pair",
        status="done",
        thorough=False,
        started_at=STARTED,
        finished_at=FINISHED,
        planned_markets=2,
        settings=SETTINGS,
        out_day=DAY,
        ret_day=RETURN_DAY,
        target_out=OUT,
        target_ret=RET,
        markets=(germany(), united_states()),
        error=None,
        shopping_error=None,
        vendor_error=None,
    )
    return replace(record, **changes)


def with_leg(
    record: MarketComparisonRecord, market: int, index: int, **changes
) -> MarketComparisonRecord:
    """``record`` with the fields of leg ``index`` of market ``market`` changed."""
    markets = list(record.markets)
    legs = list(markets[market].legs)
    legs[index] = replace(legs[index], **changes)
    markets[market] = replace(markets[market], legs=tuple(legs))
    return replace(record, markets=tuple(markets))


def market_codes(count: int) -> list[str]:
    return [f"{chr(65 + i // 26)}{chr(65 + i % 26)}" for i in range(count)]


def full_size(
    markets: int = 189, options: int = 10, pages: int = 2, offers: int = 10
) -> MarketComparisonRecord:
    """A pair comparison of the size the history must hold: every market
    priced and confirmed, ``options`` per answer, ``pages`` per leg with
    ``offers`` each."""

    def answer(target: FlightOption) -> list[FlightOption]:
        others = [
            replace(target, price=target.price + 10.0 + n, legs=target.legs)
            for n in range(options - 1)
        ]
        return [target, *others]

    def vendor_pages() -> tuple[MarketVendorPageRecord, ...]:
        return tuple(
            page(
                number,
                [offer(f"OTA {n}", 80.0 + n + number) for n in range(offers)],
            )
            for number in range(1, pages + 1)
        )

    results = tuple(
        MarketResultRecord(
            market=code,
            name=f"Market {code}",
            status="priced",
            shopping_total=200.0,
            confirmed_total=162.0,
            ranking_total=162.0,
            confirmation_status="full",
            vendor_eligible=True,
            legs=(
                leg(
                    "out",
                    answer(OUT),
                    0,
                    departure_hour=18,
                    vendor_status="full",
                    pages=vendor_pages(),
                    chosen=(1, 0),
                ),
                leg(
                    "ret",
                    answer(RET),
                    0,
                    departure_hour=10,
                    vendor_status="full",
                    pages=vendor_pages(),
                    chosen=(1, 0),
                ),
            ),
        )
        for code in market_codes(markets)
    )
    return comparison(planned_markets=markets, markets=results)
