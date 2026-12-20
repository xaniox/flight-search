"""The offscreen booking-page provider, without a real browser."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from threading import Event
from types import SimpleNamespace

import pytest
from fake_flights import flight_leg, flight_option

from flight_search import booking_browser, fli_api
from flight_search.booking_browser import (
    BookingBrowser,
    BookingBrowserUnavailable,
    BookingItem,
    booking_url,
    choose_vendor,
)
from flight_search.config import SearchSettings
from flight_search.markets import Market

DAY = date(2027, 3, 25)
DE = Market("DE", "Germany")


def make_item(code="DE") -> BookingItem:
    leg = flight_leg(
        "FRA", "LIS", datetime(2027, 3, 25, 18, 0), airline=("LH", "Lufthansa")
    )
    return BookingItem(Market(code, code), flight_option([leg]))


def offer(vendor="Opodo", price=134.0, currency="EUR", direct=False):
    return fli_api.VendorOffer(
        vendor=vendor,
        price=price,
        currency=currency,
        airline_direct=direct,
    )


class FakeContext:
    def __init__(self) -> None:
        self.cookies = []
        self.closed = False

    async def add_cookies(self, cookies):
        self.cookies.extend(cookies)

    async def new_page(self):
        return SimpleNamespace()

    async def close(self):
        self.closed = True


class FakeBrowser:
    def __init__(self) -> None:
        self.contexts = []
        self.options = []

    async def new_context(self, **kwargs):
        self.options.append(kwargs)
        context = FakeContext()
        self.contexts.append(context)
        return context

    async def close(self):
        pass


class SecondContextFails(FakeBrowser):
    async def new_context(self, **kwargs):
        if self.options:
            raise RuntimeError("second context failed")
        return await super().new_context(**kwargs)


class FakeFactory:
    def __init__(self, browser):
        self.browser = browser
        self.exited = False

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.browser

    async def __aexit__(self, *exc_info):
        self.exited = True
        await self.browser.close()


def test_choose_vendor_keeps_cheapest_reference_currency():
    result = choose_vendor(
        [
            offer("VA", 143.0, direct=True),
            offer("Opodo", 134.0),
            offer("USD", 120.0, "USD"),
        ],
        "EUR",
    )
    assert result.status == "full"
    assert result.vendor == "Opodo"
    assert result.price == 134.0


def test_booking_url_carries_the_market_locale():
    url = booking_url(make_item("GB"), SearchSettings(currency="EUR", language="en-GB"))
    assert "tfs=" in url
    assert "curr=EUR" in url
    assert "hl=en-GB" in url
    assert "gl=GB" in url


def test_price_many_reports_each_item(monkeypatch):
    monkeypatch.setattr(
        booking_browser, "parse_booking_options", lambda body: [offer()]
    )

    async def loader(page, item, timeout):
        return "body"

    browser = FakeBrowser()
    items = [make_item("DE"), make_item("GB")]
    progress = []
    bookings = BookingBrowser(
        SearchSettings(), loader=loader, browser_factory=FakeFactory(browser)
    ).price_many(
        items, cancel=Event(), progress=lambda item, booking: progress.append(booking)
    )

    assert len(progress) == 2
    assert len(bookings) == 2
    assert all(booking.status == "full" for booking in bookings)
    assert all(context.closed for context in browser.contexts)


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


@pytest.mark.parametrize(
    ("by_body", "first", "second", "expected_calls", "expected_price"),
    [
        (
            {
                "direct": [offer("VA", 143.0, direct=True)],
                "ota": [offer("Opodo", 134.0)],
            },
            "direct",
            "ota",
            2,
            134.0,
        ),
        ({"sparse": [offer("Opodo", 134.0)]}, "sparse", "sparse", 2, 134.0),
        (
            {
                "full": [
                    offer("Opodo", 134.0),
                    offer("Kiwi", 140.0),
                    offer("eDreams", 150.0),
                ]
            },
            "full",
            "full",
            1,
            134.0,
        ),
        (
            {
                "direct+dense": [
                    offer("VA", 90.0, direct=True),
                    offer("Opodo", 134.0),
                    offer("Kiwi", 140.0),
                    offer("eDreams", 150.0),
                ]
            },
            "direct+dense",
            "direct+dense",
            1,
            90.0,
        ),
    ],
    ids=["direct-only", "sparse", "full-list", "direct-beside-otas"],
)
def test_reload_decision(
    monkeypatch, by_body, first, second, expected_calls, expected_price
):
    monkeypatch.setattr(
        booking_browser, "parse_booking_options", lambda body: by_body[body]
    )
    calls = []

    async def loader(page, item, timeout):
        calls.append(1)
        return first if len(calls) == 1 else second

    [booking] = BookingBrowser(
        SearchSettings(),
        reloads=1,
        loader=loader,
        browser_factory=FakeFactory(FakeBrowser()),
    ).price_many([make_item()], cancel=Event(), progress=lambda item, booking: None)

    assert len(calls) == expected_calls
    assert booking.price == expected_price


def test_thorough_mode_reloads_a_complete_page(monkeypatch):
    by_body = {
        "first": [offer("A", 110.0), offer("B", 120.0), offer("C", 130.0)],
        "second": [offer("Cheap", 50.0)],
    }
    monkeypatch.setattr(
        booking_browser, "parse_booking_options", lambda body: by_body[body]
    )
    calls = []

    async def loader(page, item, timeout):
        calls.append(1)
        return "first" if len(calls) == 1 else "second"

    [booking] = BookingBrowser(
        SearchSettings(),
        thorough=True,
        loader=loader,
        browser_factory=FakeFactory(FakeBrowser()),
    ).price_many([make_item()], cancel=Event(), progress=lambda item, booking: None)

    assert len(calls) == 2
    assert booking.price == 50.0


def test_broken_browser_factory_raises_install_hint():
    def factory():
        raise RuntimeError("no chrome")

    with pytest.raises(BookingBrowserUnavailable) as error:
        BookingBrowser(SearchSettings(), browser_factory=factory).price_many(
            [make_item()], cancel=Event(), progress=lambda item, booking: None
        )
    assert "playwright install chromium" in str(error.value)


def test_a_failed_second_load_keeps_the_first_rows(monkeypatch):
    monkeypatch.setattr(
        booking_browser, "parse_booking_options", lambda body: [offer("Opodo", 100.0)]
    )

    async def loader(page, item, timeout):
        return "body"

    [booking] = BookingBrowser(
        SearchSettings(),
        reloads=1,
        loader=loader,
        browser_factory=FakeFactory(SecondContextFails()),
    ).price_many([make_item()], cancel=Event(), progress=lambda item, booking: None)

    assert booking.status == "full"
    assert booking.vendor == "Opodo"
    assert booking.price == 100.0


def test_vendor_rows_from_both_loads_are_merged(monkeypatch):
    by_body = {
        "first": [offer("Opodo", 100.0)],
        "second": [offer("Kiwi", 120.0)],
    }
    monkeypatch.setattr(
        booking_browser, "parse_booking_options", lambda body: by_body[body]
    )
    bodies = iter(["first", "second"])

    async def loader(page, item, timeout):
        return next(bodies)

    [booking] = BookingBrowser(
        SearchSettings(),
        reloads=1,
        loader=loader,
        browser_factory=FakeFactory(FakeBrowser()),
    ).price_many([make_item()], cancel=Event(), progress=lambda item, booking: None)

    # A later, dearer load must not replace the cheaper row from the first.
    assert booking.vendor == "Opodo"
    assert booking.price == 100.0


class FakeResponse:
    def __init__(self, url, body):
        self.url = url
        self.body = body

    async def text(self):
        return self.body


class FakePage:
    def __init__(self, responses=(), error=None):
        self.responses = responses
        self.error = error
        self.handlers = []

    def on(self, event, handler):
        assert event == "response"
        self.handlers.append(handler)

    async def goto(self, url, *, wait_until, timeout):
        if self.error is not None:
            raise self.error
        for response in self.responses:
            for handler in self.handlers:
                handler(response)


def test_load_page_collects_every_booking_response():
    page = FakePage(
        [
            FakeResponse("https://www.google.com/GetBookingResults?x=1", "one"),
            FakeResponse("https://www.google.com/GetBookingResults?x=2", "two"),
        ]
    )

    bodies = asyncio.run(
        BookingBrowser(SearchSettings(), settle=0)._load_page(  # noqa: SLF001 - calls BookingBrowser._load_page
            page, make_item(), timeout=0.1
        )
    )

    assert bodies == ["one", "two"]


def test_load_page_returns_nothing_when_the_page_fails():
    page = FakePage(error=RuntimeError("bot check"))

    bodies = asyncio.run(
        BookingBrowser(SearchSettings(), settle=0)._load_page(  # noqa: SLF001 - calls BookingBrowser._load_page
            page, make_item(), timeout=0.1
        )
    )

    assert bodies is None


def test_a_page_error_is_reported_in_the_booking():
    async def loader(page, item, timeout):
        raise RuntimeError("bot check")

    [booking] = BookingBrowser(
        SearchSettings(),
        reloads=0,
        loader=loader,
        browser_factory=FakeFactory(FakeBrowser()),
    ).price_many([make_item()], cancel=Event(), progress=lambda item, booking: None)

    assert booking.status == "failed"
    assert booking.error == "RuntimeError: bot check"


def test_a_page_without_a_booking_response_is_failed():
    async def loader(page, item, timeout):
        return None

    [booking] = BookingBrowser(
        SearchSettings(),
        reloads=0,
        loader=loader,
        browser_factory=FakeFactory(FakeBrowser()),
    ).price_many([make_item()], cancel=Event(), progress=lambda item, booking: None)

    assert booking.status == "failed"
    assert booking.error == "no booking response"
