"""Comparisons as the market history keeps them (ADR 0017).

``comparison()`` is a pair comparison over three markets with every kind of
answer: a matched option among other options, a currency mismatch, an empty
answer, a failed request and one never sent; the vendor check has a chosen
offer on its second page, a page in another currency and a failed page.
``oneway_comparison()`` is a broken-off comparison of one direction whose
booking page gave no answer. Both are results of the job, mapped by
``history_record``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from fake_flights import flight_leg, flight_option

from flight_search.booking_browser import BookingPageObservation
from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.fli_api import Money, VendorOffer
from flight_search.market_compare import (
    ComparisonTarget,
    ConfirmedLeg,
    MarketLeg,
    MarketResult,
)
from flight_search.market_history import history_record
from flight_search.store import MarketComparisonRecord

DAY = date(2027, 3, 25)
RETURN_DAY = date(2027, 3, 27)
# The own market is Germany, the reference currency the euro.
SETTINGS = SearchSettings(currency="EUR", country="DE", language="de-DE")
ATTEMPT = UUID("0b6f3c1e-8f0a-4c55-9d7e-2a1b3c4d5e6f")
STARTED = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)
SHOPPED = STARTED + timedelta(minutes=1)
PAGE_READ = STARTED + timedelta(minutes=5)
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


TARGET = ComparisonTarget(
    kind="pair",
    id="row",
    label="FRA → LIS",
    currency="EUR",
    outbound=OUT,
    return_option=RET,
    outbound_date=DAY,
    return_date=RETURN_DAY,
    outbound_id="out",
    return_id="ret",
)


def answer(
    status: str, options: tuple[FlightOption, ...] = (), matched: int | None = None
) -> MarketLeg:
    """A leg whose request was answered with ``options``."""
    return MarketLeg(
        status,
        option=None if matched is None else options[matched],
        raw_options=options,
        selected_position=matched,
        shopping_finished_at=SHOPPED,
    )


def page(
    page_no: int, *offers: VendorOffer, outcome="parsed", error: str | None = None
) -> BookingPageObservation:
    return BookingPageObservation(
        page_no=page_no,
        finished_at=PAGE_READ,
        outcome=outcome,
        offers=offers,
        error=error,
    )


UNREACHABLE = MarketLeg(
    "failed", error="RuntimeError: market unavailable", shopping_finished_at=SHOPPED
)
NEVER_SENT = MarketLeg("failed", error="cancelled")

GERMANY = MarketResult(
    "DE",
    "Germany",
    answer("priced", (OTHER_OUT, OUT), 1),
    answer("priced", (RET,), 0),
    confirmed_outbound=ConfirmedLeg(
        "full",
        price=90.0,
        currency="EUR",
        pages=(
            page(
                1,
                VendorOffer("TAP", 95.0, "EUR", True, "Basic"),
                VendorOffer("Opodo", 99.0, "EUR", False),
            ),
            page(2, VendorOffer("Kiwi", 90.0, "EUR", False)),
        ),
        chosen=(2, 0),
    ),
    confirmed_return=ConfirmedLeg(
        "partial",
        pages=(
            page(1, VendorOffer("Opodo", 80.0, "USD", False)),
            page(2, outcome="failed", error="RuntimeError: second context failed"),
        ),
    ),
)
UNITED_STATES = MarketResult(
    "US",
    "United States",
    answer("currency_mismatch", (OUT_USD,), 0),
    answer("not_seen"),
)
FRANCE = MarketResult("FR", "France", UNREACHABLE, NEVER_SENT)


def comparison(**changes) -> MarketComparisonRecord:
    record = history_record(
        TARGET,
        [GERMANY, UNITED_STATES, FRANCE],
        SETTINGS,
        attempt_id=ATTEMPT,
        status="done",
        thorough=True,
        started_at=STARTED,
        finished_at=FINISHED,
        planned_markets=5,
        errors={"error": None, "shopping_error": "aborted", "vendor_error": None},
    )
    return replace(record, **changes)


def round_trip_comparison() -> MarketComparisonRecord:
    """``comparison()`` whose own market also sells both flights as one ticket: the
    cheaper offer is on the second load, and the third got no answer."""
    ticket = ConfirmedLeg(
        "full",
        price=170.0,
        currency="EUR",
        pages=(
            page(1, VendorOffer("TAP", 185.0, "EUR", True, "Basic")),
            page(
                2,
                VendorOffer("Opodo", 175.0, "EUR", False),
                VendorOffer("Kiwi", 170.0, "EUR", False, original=Money(146.0, "GBP")),
            ),
            page(3, outcome="failed", error="RuntimeError: third context failed"),
        ),
        chosen=(2, 1),
    )
    return history_record(
        TARGET,
        [replace(GERMANY, confirmed_roundtrip=ticket), UNITED_STATES],
        SETTINGS,
        attempt_id=ATTEMPT,
        status="done",
        thorough=True,
        started_at=STARTED,
        finished_at=FINISHED,
        planned_markets=2,
        errors={},
    )


def oneway_comparison() -> MarketComparisonRecord:
    unanswered = ConfirmedLeg(
        "failed", error="no booking response", pages=(page(1, outcome="no_response"),)
    )
    return history_record(
        replace(
            TARGET, kind="oneway", return_option=None, return_date=None, return_id=None
        ),
        [
            MarketResult(
                "DE",
                "Germany",
                answer("priced", (OUT,), 0),
                None,
                confirmed_outbound=unanswered,
            )
        ],
        SETTINGS,
        attempt_id=ATTEMPT,
        status="error",
        thorough=False,
        started_at=STARTED,
        finished_at=FINISHED,
        planned_markets=2,
        errors={"error": "broken", "shopping_error": None, "vendor_error": "blocked"},
    )


def with_leg(
    record: MarketComparisonRecord, market: int, index: int, **changes
) -> MarketComparisonRecord:
    """``record`` with the fields of leg ``index`` of market ``market`` changed."""
    markets = list(record.markets)
    legs = list(markets[market].legs)
    legs[index] = replace(legs[index], **changes)
    markets[market] = replace(markets[market], legs=tuple(legs))
    return replace(record, markets=tuple(markets))
