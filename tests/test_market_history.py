"""What the market comparison keeps for its history: raw answers, the job's
snapshot and the record it maps to the store (market history)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from threading import Event

import pytest
from market_records import ATTEMPT, FINISHED, SHOPPED, STARTED, leg, offer, page
from test_market_compare import (
    DAY,
    MARKET_DE,
    MARKET_US,
    RETURN_DAY,
    SETTINGS,
    option,
    target,
)

from flight_search import fli_api, market_compare
from flight_search.booking_browser import BookingPageObservation, BrowserBooking
from flight_search.market_compare import (
    ConfirmedLeg,
    MarketComparisonJob,
    MarketLeg,
    MarketResult,
    fetch_market_leg,
    history_record,
    plan_market_comparison,
)
from flight_search.store import (
    MarketComparisonRecord,
    MarketResultRecord,
)

MATCH = option()
# The same physical flight sold under another flight number, as dear as MATCH.
CODESHARE = option(airline=("TP", "TAP"), number="200")
OTHER = option(number="999", operating=("FR", "Ryanair"), price=60.0)
MATCH_USD = option(currency="USD", price=90.0)


def answer(*options):
    return lambda *args: list(options)


def unreachable(*args):
    raise RuntimeError("market unavailable")


@pytest.mark.parametrize(
    ("transport", "matching_fails", "status", "raw", "selected"),
    [
        (answer(), False, "not_seen", (), None),
        (answer(OTHER, MATCH_USD), False, "currency_mismatch", (OTHER, MATCH_USD), 1),
        (
            answer(OTHER, MATCH, CODESHARE),
            False,
            "priced",
            (OTHER, MATCH, CODESHARE),
            1,
        ),
        (unreachable, False, "failed", None, None),
        (answer(OTHER, MATCH), True, "failed", (OTHER, MATCH), None),
    ],
    ids=[
        "empty",
        "foreign-currency",
        "two-equal-matches",
        "transport-error",
        "matching-error",
    ],
)
def test_fetch_market_leg_keeps_the_raw_answer_and_the_selected_position(
    monkeypatch, transport, matching_fails, status, raw, selected
):
    if matching_fails:

        def broken(target, candidate):
            raise RuntimeError("matching broke")

        monkeypatch.setattr(market_compare, "matches_physical", broken)

    fetched = fetch_market_leg(MATCH, DAY, MARKET_DE, SETTINGS, transport=transport)

    assert fetched.status == status
    assert fetched.raw_options == raw
    assert fetched.selected_position == selected
    assert isinstance(fetched.shopping_finished_at, datetime)
    if selected is not None:
        assert fetched.raw_options is not None
        assert fetched.option is fetched.raw_options[selected]
    if status == "failed":
        assert fetched.error and "RuntimeError" in fetched.error


class Untouched:
    """A booking provider the test never lets the job reach."""

    def price_many(self, items, *, cancel, progress):
        raise AssertionError("the vendor phase must not start after a cancel")


def test_the_snapshot_keeps_accepted_markets_and_ignores_a_worker_after_cancel(
    monkeypatch,
):
    plan = plan_market_comparison(target(MATCH), markets=(MARKET_DE, MARKET_US))
    cancel, blocked, release, finished = Event(), Event(), Event(), Event()

    def transport(origins, destinations, day, restrictions, settings):
        if settings.country == "US":
            blocked.set()
            assert release.wait(5)
        return [MATCH]

    real_compare = market_compare.compare_market

    def tracked(target, market, *args, **kwargs):
        try:
            return real_compare(target, market, *args, **kwargs)
        finally:
            if market == MARKET_US:
                finished.set()

    monkeypatch.setattr(market_compare, "compare_market", tracked)
    job = MarketComparisonJob(
        plan, SETTINGS, transport=transport, booking_provider=Untouched(), workers=2
    )
    at_progress = []

    def progress(result):
        # The job records an accepted answer before it tells the browser.
        at_progress.append(job.observed_results())
        assert blocked.wait(5)
        cancel.set()

    try:
        results = job.run(cancel=cancel, progress=progress)
        snapshot = job.observed_results()
    finally:
        release.set()
    assert finished.wait(5)

    assert isinstance(snapshot, tuple)
    assert [result.code for result in snapshot] == ["DE"]
    assert at_progress == [snapshot]
    assert list(snapshot) == results
    assert job.observed_results() == snapshot


def test_the_snapshot_keeps_a_confirmed_outbound_of_a_market_cancelled_mid_vendor():
    inbound = option(origin="LIS", destination="FRA", number="101")
    pair = replace(
        target(MATCH),
        kind="pair",
        return_option=inbound,
        return_date=DAY,
        return_id="ret",
    )
    plan = plan_market_comparison(pair, markets=(MARKET_DE,))
    pages = (
        BookingPageObservation(
            page_no=1,
            finished_at=SHOPPED,
            outcome="parsed",
            offers=(fli_api.VendorOffer("OTA", 80.0, "EUR", False),),
            error=None,
        ),
    )
    cancel = Event()

    class OutboundThenCancel:
        def price_many(self, items, *, cancel, progress):
            booking = BrowserBooking(
                "full",
                price=80.0,
                currency="EUR",
                vendor="OTA",
                airline_direct=False,
                pages=pages,
                chosen=(1, 0),
            )
            progress(items[0], booking)
            outer_cancel.set()
            return [booking]

    outer_cancel = cancel
    job = MarketComparisonJob(
        plan,
        SETTINGS,
        transport=lambda origins, *args: [MATCH if origins == ["FRA"] else inbound],
        booking_provider=OutboundThenCancel(),
    )

    job.run(cancel=cancel, progress=lambda result: None)

    [market] = job.observed_results()
    assert market.confirmed_outbound is not None
    assert market.confirmed_outbound.status == "full"
    assert market.confirmed_outbound.pages == pages
    assert market.confirmed_outbound.chosen == (1, 0)
    assert market.confirmed_return is None


# --- history_record ----------------------------------------------------------

OUT = option()
OUT_OTHER = option(hour=18, number="777", operating=("FR", "Ryanair"), price=85.0)
RET = option(origin="LIS", destination="FRA", hour=10, number="101")
OUT_USD = option(currency="USD", price=110.0)
PAGE_TIME = SHOPPED + timedelta(minutes=5)


def observation(page_no, offers=(), outcome="parsed", error=None):
    return BookingPageObservation(
        page_no=page_no,
        finished_at=PAGE_TIME,
        outcome=outcome,
        offers=tuple(offers),
        error=error,
    )


def vendor(name, price, currency="EUR", direct=False, fare=None):
    # Vendor links are never stored (they come only from Google's answer).
    return fli_api.VendorOffer(
        name, price, currency, direct, fare, booking_url=f"https://{name}.test/x"
    )


def pair_target():
    return replace(
        target(OUT),
        kind="pair",
        return_option=RET,
        return_date=RETURN_DAY,
        return_id="ret",
    )


def test_history_record_maps_a_pair_comparison():
    germany = MarketResult(
        "DE",
        "Germany",
        MarketLeg(
            "priced",
            option=OUT,
            raw_options=(OUT_OTHER, OUT),
            selected_position=1,
            shopping_finished_at=SHOPPED,
        ),
        MarketLeg(
            "priced",
            option=RET,
            raw_options=(RET,),
            selected_position=0,
            shopping_finished_at=SHOPPED,
        ),
        confirmed_outbound=ConfirmedLeg(
            "full",
            price=90.0,
            currency="EUR",
            vendor="Kiwi",
            airline_direct=False,
            booking_url="https://Kiwi.test/x",
            pages=(
                observation(1, [vendor("TAP", 95.0, direct=True, fare="Basic")]),
                observation(2, [vendor("Kiwi", 90.0)]),
            ),
            chosen=(2, 0),
        ),
        confirmed_return=ConfirmedLeg(
            "partial",
            pages=(
                observation(1, [vendor("Opodo", 80.0, "USD")]),
                observation(2, outcome="failed", error="RuntimeError: broken"),
            ),
        ),
    )
    united_states = MarketResult(
        "US",
        "United States",
        MarketLeg(
            "currency_mismatch",
            option=OUT_USD,
            raw_options=(OUT_USD,),
            selected_position=0,
            shopping_finished_at=SHOPPED,
        ),
        MarketLeg("not_seen", raw_options=(), shopping_finished_at=SHOPPED),
    )

    record = history_record(
        pair_target(),
        [germany, united_states],
        SETTINGS,
        attempt_id=ATTEMPT,
        status="done",
        thorough=True,
        started_at=STARTED,
        finished_at=FINISHED,
        planned_markets=3,
        errors={"error": None, "shopping_error": "aborted", "vendor_error": None},
    )

    assert record.markets[0].ranking_total == germany.ranking_total
    assert record == MarketComparisonRecord(
        attempt_id=ATTEMPT,
        kind="pair",
        status="done",
        thorough=True,
        started_at=STARTED,
        finished_at=FINISHED,
        planned_markets=3,
        settings=SETTINGS,
        out_day=DAY,
        ret_day=RETURN_DAY,
        target_out=OUT,
        target_ret=RET,
        markets=(
            MarketResultRecord(
                market="DE",
                name="Germany",
                status="priced",
                shopping_total=germany.total,
                confirmed_total=germany.confirmed_total,
                ranking_total=germany.ranking_total,
                confirmation_status="partial",
                vendor_eligible=True,
                legs=(
                    leg(
                        "out",
                        [OUT_OTHER, OUT],
                        1,
                        departure_hour=18,
                        status="priced",
                        vendor_status="full",
                        pages=(
                            page(
                                1,
                                [offer("TAP", 95.0, direct=True, fare="Basic")],
                                finished_at=PAGE_TIME,
                            ),
                            page(2, [offer("Kiwi", 90.0)], finished_at=PAGE_TIME),
                        ),
                        chosen=(2, 0),
                    ),
                    leg(
                        "ret",
                        [RET],
                        0,
                        departure_hour=10,
                        status="priced",
                        vendor_status="partial",
                        pages=(
                            page(
                                1, [offer("Opodo", 80.0, "USD")], finished_at=PAGE_TIME
                            ),
                            page(
                                2,
                                outcome="failed",
                                error="RuntimeError: broken",
                                finished_at=PAGE_TIME,
                            ),
                        ),
                    ),
                ),
            ),
            MarketResultRecord(
                market="US",
                name="United States",
                status="currency_mismatch",
                shopping_total=None,
                confirmed_total=None,
                ranking_total=None,
                confirmation_status="none",
                vendor_eligible=False,
                legs=(
                    leg(
                        "out",
                        [OUT_USD],
                        0,
                        departure_hour=18,
                        status="currency_mismatch",
                    ),
                    leg("ret", [], None, departure_hour=10, status="not_seen"),
                ),
            ),
        ),
        error=None,
        shopping_error="aborted",
        vendor_error=None,
    )


def test_history_record_maps_a_oneway_comparison_with_failed_and_skipped_fetches():
    germany = MarketResult(
        "DE",
        "Germany",
        MarketLeg(
            "priced",
            option=OUT,
            raw_options=(OUT,),
            selected_position=0,
            shopping_finished_at=SHOPPED,
        ),
        None,
        confirmed_outbound=ConfirmedLeg(
            "failed",
            error="no booking response",
            pages=(observation(1, outcome="no_response"),),
        ),
    )
    unreachable_market = MarketResult(
        "US",
        "United States",
        MarketLeg(
            "failed",
            error="RuntimeError: market unavailable",
            shopping_finished_at=SHOPPED,
        ),
        None,
    )
    skipped = MarketResult(
        "GB", "United Kingdom", MarketLeg("failed", error="cancelled"), None
    )

    record = history_record(
        target(OUT),
        [germany, unreachable_market, skipped],
        SETTINGS,
        attempt_id=ATTEMPT,
        status="cancelled",
        thorough=False,
        started_at=STARTED,
        finished_at=FINISHED,
        planned_markets=5,
        errors={"error": None, "shopping_error": None, "vendor_error": None},
    )

    assert (record.kind, record.status, record.ret_day, record.target_ret) == (
        "oneway",
        "cancelled",
        None,
        None,
    )
    assert record.target_out == OUT
    assert [market.ranking_total for market in record.markets] == [
        germany.ranking_total,
        None,
        None,
    ]
    assert [market.legs for market in record.markets] == [
        (
            leg(
                "out",
                [OUT],
                0,
                departure_hour=18,
                status="priced",
                vendor_status="failed",
                vendor_error="no booking response",
                pages=(page(1, outcome="no_response", finished_at=PAGE_TIME),),
            ),
        ),
        (
            leg(
                "out",
                [],
                None,
                departure_hour=18,
                status="failed",
                fetch_state="request_failed",
                shopping_error="RuntimeError: market unavailable",
            ),
        ),
        (
            leg(
                "out",
                [],
                None,
                departure_hour=18,
                status="failed",
                fetch_state="not_requested",
                shopping_error="cancelled",
            ),
        ),
    ]
