"""How the vendor prices of a booking page are read: which offer counts, when a
page is loaded again, and what every load leaves for the history.

A unit test, because the tests may start no Chrome (it would load Google), and
because the reload rule and the choice of the vendor have many cases (ADR 0015).
"""

from __future__ import annotations

from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest
from fake_markets import FakeBrowser, FakeFactory, make_item, offer

from flight_search import booking_browser
from flight_search.booking_browser import (
    BookingBrowser,
    BookingBrowserUnavailable,
)
from flight_search.config import SearchSettings

FULL = (offer("Opodo", 134.0), offer("Kiwi", 120.0), offer("eDreams", 150.0))
# As long as a full list, but without a vendor beside the airline.
DIRECT = tuple(offer("TAP", price, direct=True) for price in (143.0, 163.0, 183.0))
SPARSE = (offer("Opodo", 100.0),)


@pytest.mark.parametrize(
    ("loads", "options", "outcomes", "chosen", "status", "error"),
    [
        ([FULL], {}, ["parsed"], (1, 1), "full", None),
        (
            [(offer("TAP", 90.0, direct=True), *FULL)],
            {},
            ["parsed"],
            (1, 0),
            "full",
            None,
        ),
        (
            [(offer("Gotogate", 90.0, "USD"), *FULL)],
            {},
            ["parsed"],
            (1, 2),
            "full",
            None,
        ),
        ([DIRECT, SPARSE], {}, ["parsed", "parsed"], (2, 0), "full", None),
        (
            [SPARSE, (offer("Kiwi", 120.0), offer("Gotogate", 100.0))],
            {},
            ["parsed", "parsed"],
            (1, 0),
            "full",
            None,
        ),
        ([(), SPARSE], {}, ["parsed", "parsed"], (2, 0), "full", None),
        ([None, SPARSE], {}, ["no_response", "parsed"], (2, 0), "full", None),
        (
            [SPARSE, RuntimeError("bot check")],
            {},
            ["parsed", "failed"],
            (1, 0),
            "full",
            None,
        ),
        ([(), ()], {}, ["parsed", "parsed"], None, "partial", None),
        (
            [RuntimeError("bot check")] * 2,
            {},
            ["failed", "failed"],
            None,
            "failed",
            "RuntimeError: bot check",
        ),
        (
            [FULL, (offer("Cheap", 50.0),)],
            {"thorough": True},
            ["parsed", "parsed"],
            (2, 0),
            "full",
            None,
        ),
    ],
    ids=[
        "full-list",
        "cheap-airline-beside-vendors",
        "cheaper-in-a-foreign-currency",
        "airline-only-then-vendors",
        "sparse-then-dearer-and-equal",
        "empty-then-vendors",
        "no-response-then-vendors",
        "second-load-fails",
        "twice-empty",
        "twice-failed",
        "thorough-reloads-a-full-list",
    ],
)
def test_a_thin_page_is_loaded_once_more_and_the_cheapest_offer_of_all_loads_wins(
    monkeypatch, loads, options, outcomes, chosen, status, error
):
    """The reload rule and vendor choice of ADR 0015; ADR 0017 keeps every load."""
    monkeypatch.setattr(
        booking_browser,
        "parse_booking_options",
        lambda body: body["offers"] if body else (),
    )
    remaining = iter(loads)

    async def loader(page, item, timeout):
        load = next(remaining)
        if isinstance(load, Exception):
            raise load
        return None if load is None else {"offers": load}

    browser = FakeBrowser()
    [booking] = BookingBrowser(
        SearchSettings(currency="EUR"),
        loader=loader,
        browser_factory=FakeFactory(browser),
        **options,
    ).price_many([make_item()], cancel=Event(), progress=lambda item, booking: None)

    assert [context.closed for context in browser.contexts] == [True] * len(loads)
    assert (booking.status, booking.error) == (status, error)
    assert [
        (page.page_no, page.outcome, page.offers, page.error) for page in booking.pages
    ] == [
        (
            number,
            outcome,
            load if outcome == "parsed" else (),
            f"RuntimeError: {load}" if outcome == "failed" else None,
        )
        for number, (outcome, load) in enumerate(
            zip(outcomes, loads, strict=True), start=1
        )
    ]
    assert booking.chosen == chosen
    if chosen is None:
        assert booking.price is None
    else:
        page_no, position = chosen
        picked = booking.pages[page_no - 1].offers[position]
        assert (booking.vendor, booking.price, booking.currency) == (
            picked.vendor,
            picked.price,
            "EUR",
        )


def test_each_market_is_reported_with_its_own_price(monkeypatch):
    prices = {"DE": 134.0, "GB": 120.0}
    monkeypatch.setattr(
        booking_browser,
        "parse_booking_options",
        lambda code: [offer(price=prices[code])],
    )
    reported = []

    async def loader(page, item, timeout):
        return item.market.code

    BookingBrowser(
        SearchSettings(),
        loader=loader,
        browser_factory=FakeFactory(FakeBrowser()),
    ).price_many(
        [make_item(code) for code in prices],
        cancel=Event(),
        progress=lambda item, booking: reported.append(
            (item.market.code, booking.price)
        ),
    )

    assert sorted(reported) == sorted(prices.items())


def test_cancel_stops_queued_pages(monkeypatch):
    monkeypatch.setattr(
        booking_browser,
        "parse_booking_options",
        lambda body: [
            offer("Opodo", 134.0),
            offer("Kiwi", 140.0),
            offer("eDreams", 150.0),
        ],
    )
    cancel = Event()
    calls = []
    progress = []

    async def loader(page, item, timeout):
        calls.append(1)
        cancel.set()
        return "body"

    BookingBrowser(
        SearchSettings(),
        concurrency=1,
        loader=loader,
        browser_factory=FakeFactory(FakeBrowser()),
    ).price_many(
        [make_item("DE"), make_item("GB")],
        cancel=cancel,
        progress=lambda item, booking: progress.append(booking),
    )

    assert len(calls) == 1
    assert len(progress) == 1


def test_broken_browser_factory_raises_install_hint():
    def factory():
        raise RuntimeError("no chrome")

    with pytest.raises(BookingBrowserUnavailable) as error:
        BookingBrowser(SearchSettings(), browser_factory=factory).price_many(
            [make_item()], cancel=Event(), progress=lambda item, booking: None
        )
    assert "playwright install chromium" in str(error.value)


class FakeResponse:
    def __init__(self, url, body):
        self.url = url
        self.body = body

    async def text(self):
        return self.body


class FakePage:
    """A page whose ``goto`` answers with ``responses`` or fails with ``error``."""

    def __init__(self, responses=(), error=None):
        self.responses = responses
        self.error = error
        self.handlers = []
        self.opened = []

    def on(self, event, handler):
        assert event == "response"
        self.handlers.append(handler)

    async def goto(self, url, *, wait_until, timeout):
        self.opened.append(url)
        if self.error is not None:
            raise self.error
        for response in self.responses:
            for handler in self.handlers:
                handler(response)


GOOGLE = "https://www.google.com"


@pytest.mark.parametrize(
    ("fake_page", "vendors", "status", "error"),
    [
        (
            FakePage(
                [
                    FakeResponse(f"{GOOGLE}/GetBookingResults?x=1", "Opodo"),
                    FakeResponse(f"{GOOGLE}/GetOtherResults", "Foreign"),
                    FakeResponse(f"{GOOGLE}/GetBookingResults?x=2", "Kiwi"),
                ]
            ),
            ["Opodo", "Kiwi"],
            "full",
            None,
        ),
        (
            FakePage(error=RuntimeError("bot check")),
            [],
            "failed",
            "no booking response",
        ),
    ],
    ids=["two-responses", "blocked-page"],
)
def test_the_booking_page_of_the_market_is_opened_and_all_its_responses_are_read(
    monkeypatch, fake_page, vendors, status, error
):
    """The page load itself, without a loader of the test's own (ADR 0015)."""
    monkeypatch.setattr(
        booking_browser,
        "parse_booking_options",
        lambda bodies: [offer(body) for body in bodies or ()],
    )

    [booking] = BookingBrowser(
        SearchSettings(currency="EUR", language="en-GB"),
        reloads=0,
        settle=0,
        browser_factory=FakeFactory(FakeBrowser(fake_page)),
    ).price_many([make_item("GB")], cancel=Event(), progress=lambda item, booking: None)

    assert (booking.status, booking.error) == (status, error)
    [observed] = booking.pages
    assert [one.vendor for one in observed.offers] == vendors
    [url] = fake_page.opened
    asked = parse_qs(urlsplit(url).query)
    assert "tfs" in asked
    assert (asked["gl"], asked["curr"], asked["hl"]) == (["GB"], ["EUR"], ["en-GB"])
