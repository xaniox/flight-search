"""Markets, a searched server and the booking pages without a real browser.

``FakeBookingBrowser`` takes the place of the whole ``BookingBrowser`` in a
server test; ``FakeBrowser`` and its factory stand in for Chrome below it.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime

from fake_flights import fake_detail_results, flight_leg, flight_option, use_provider
from market_records import DAY
from web_client import finished_search, web_client

from flight_search import market_compare
from flight_search.booking_browser import (
    BookingItem,
    BookingPageObservation,
    BrowserBooking,
)
from flight_search.combine import FlightOption
from flight_search.fli_api import VendorOffer
from flight_search.markets import Market

MARKET_DE = Market("DE", "Germany")
MARKET_US = Market("US", "United States")


# --- A flight ----------------------------------------------------------------


def option(
    day: date = DAY,
    *,
    origin: str = "FRA",
    destination: str = "LIS",
    hour: int = 18,
    airline: tuple[str, str] = ("LH", "Lufthansa"),
    number: str = "100",
    operating: tuple[str, str] | None = ("LH", "Lufthansa"),
    price: float = 100.0,
    currency: str = "EUR",
) -> FlightOption:
    leg = flight_leg(
        origin,
        destination,
        datetime(day.year, day.month, day.day, hour, 0),
        airline=airline,
        number=number,
        operating=operating,
    )
    return replace(flight_option([leg], price=price), currency=currency)


# --- The booking browser of the server ---------------------------------------


class FakeBookingBrowser:
    def __init__(self, settings, **options):
        self.settings = settings
        self.options = options
        self.items: list[BookingItem] = []

    def booking(self):
        """A full confirmation: one parsed page whose only offer was chosen."""
        page = BookingPageObservation(
            page_no=1,
            finished_at=datetime.now(UTC),
            outcome="parsed",
            offers=(VendorOffer("Test OTA", 80.0, "EUR", False),),
            error=None,
        )
        return BrowserBooking(
            "full",
            price=80.0,
            currency="EUR",
            vendor="Test OTA",
            airline_direct=False,
            pages=(page,),
            chosen=(1, 0),
        )

    def price_many(self, items, *, cancel, progress):
        bookings = []
        for item in items:
            booking = self.booking()
            bookings.append(booking)
            progress(item, booking)
        return bookings


def opened_browsers(
    monkeypatch, book=lambda item, booking: booking
) -> list[FakeBookingBrowser]:
    """Every booking browser the server opens from now on, with its ``items``.

    ``book(item, booking)`` gives the vendor's answer for one flight in one
    market, by default the full confirmation it gets; it may raise.
    """
    opened = []

    class OpenedBookingBrowser(FakeBookingBrowser):
        def __init__(self, settings, **options):
            super().__init__(settings, **options)
            opened.append(self)

        def price_many(self, items, *, cancel, progress):
            for item in items:
                if cancel.is_set():
                    break
                self.items.append(item)
                progress(item, book(item, self.booking()))

    monkeypatch.setattr(market_compare, "BookingBrowser", OpenedBookingBrowser)
    return opened


def searched_client(
    monkeypatch,
    *,
    provider=fake_detail_results,
    mode="roundtrip",
    markets=(MARKET_DE, MARKET_US),
    **options,
):
    """A client with a finished search of ``mode``, its path and its result.

    The server knows ``markets`` and the ``FakeBookingBrowser``;
    ``options`` go to ``web_client``.
    """
    use_provider(monkeypatch, provider)
    monkeypatch.setattr(market_compare, "load_markets", lambda: markets)
    monkeypatch.setattr(market_compare, "BookingBrowser", FakeBookingBrowser)
    client = web_client(**options)
    path, result = finished_search(client, mode=mode)
    return client, path, result


# --- Chrome below the booking browser ----------------------------------------


def make_item(code="DE") -> BookingItem:
    return BookingItem(Market(code, code), option(operating=None, price=50.0))


def offer(vendor="Opodo", price=134.0, currency="EUR", direct=False):
    return VendorOffer(
        vendor=vendor,
        price=price,
        currency=currency,
        airline_direct=direct,
    )


class FakeContext:
    def __init__(self, page) -> None:
        self.page = page
        self.cookies = []
        self.closed = False

    async def add_cookies(self, cookies):
        self.cookies.extend(cookies)

    async def new_page(self):
        return self.page

    async def close(self):
        self.closed = True


class FakeBrowser:
    """Chrome; ``page`` is what a new page is, for a test of the real load."""

    def __init__(self, page=None) -> None:
        self.page = page
        self.contexts = []
        self.options = []

    async def new_context(self, **kwargs):
        self.options.append(kwargs)
        context = FakeContext(self.page)
        self.contexts.append(context)
        return context

    async def close(self):
        pass


class FakeFactory:
    def __init__(self, browser):
        self.browser = browser

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.browser

    async def __aexit__(self, *exc_info):
        await self.browser.close()
