"""Markets, a searched server and the booking pages without a real browser.

``FakeBookingBrowser`` takes the place of the whole ``BookingBrowser`` in a
server test; ``FakeBrowser`` and its factory stand in for Chrome below it, with
``FakePage`` as a booking page and ``VirtualClock`` as the time of both.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from itertools import count
from math import nan
from typing import Any
from urllib.parse import parse_qs, urlsplit

from cache_db import query
from fake_flights import fake_detail_results, flight_leg, flight_option, use_provider
from market_records import DAY
from web_client import finished_search, web_client

from flight_search import market_compare
from flight_search.booking_browser import (
    BookingBrowser,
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


def booked(*offers: VendorOffer) -> BrowserBooking:
    """A full confirmation: one parsed page with ``offers``, the first one the
    cheapest and chosen."""
    page = BookingPageObservation(
        page_no=1,
        finished_at=datetime.now(UTC),
        outcome="parsed",
        offers=offers,
        error=None,
    )
    return BrowserBooking(
        "full",
        price=offers[0].price,
        currency=offers[0].currency,
        pages=(page,),
        chosen=(1, 0),
    )


# A booking page that loaded without an offer to compare.
NO_PRICE = BrowserBooking("partial")


class FakeBookingBrowser:
    """Every flight costs 80; a round-trip ticket, both flights of an item on one
    page, has no price."""

    def __init__(self, settings, **options):
        self.settings = settings
        self.options = options
        self.items: list[BookingItem] = []

    def booking(self):
        return booked(offer("Test OTA", 80.0))

    def price_many(self, items, *, cancel, progress):
        bookings = []
        for item in items:
            booking = self.booking() if len(item.options) == 1 else NO_PRICE
            bookings.append(booking)
            progress(item, booking)
        return bookings


def opened_browsers(
    monkeypatch,
    book=lambda item, booking: booking,
    round_trip=lambda item: NO_PRICE,
) -> list[FakeBookingBrowser]:
    """Every booking browser the server opens from now on, with its ``items``.

    ``book(item, booking)`` gives the vendor's answer for one flight in one
    market, by default the full confirmation it gets; it may raise.
    ``round_trip(item)`` gives the answer for the common ticket of both flights,
    by default one without a price.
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
                if len(item.options) == 1:
                    progress(item, book(item, self.booking()))
                else:
                    progress(item, round_trip(item))

    monkeypatch.setattr(market_compare, "BookingBrowser", OpenedBookingBrowser)
    return opened


def answered_booking_pages(monkeypatch, answer: Callable[[BookingItem], str]) -> None:
    """The real booking browser over pages that Google answers with ``answer``.

    ``answer(item)`` is the body of the booking answer for one flight or one
    round-trip ticket in one market (``google_rows.booking_answer``), the same for
    every load.
    """

    async def loader(page, item, timeout):
        return answer(item)

    def browser(settings, **options):
        return BookingBrowser(
            settings,
            loader=loader,
            browser_factory=FakeFactory(FakeBrowser()),
            pause=VirtualClock().pause,
            **options,
        )

    monkeypatch.setattr(market_compare, "BookingBrowser", browser)


def asked_pages(browsers: list[FakeBookingBrowser]) -> list[BookingItem]:
    """The booking pages all ``browsers`` were asked for, in their order."""
    return [item for browser in browsers for item in browser.items]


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


# --- A comparison ------------------------------------------------------------


def comparison_url(path: str) -> str:
    return f"{path}/market-comparison"


def pair_card(result) -> dict[str, str]:
    """What the browser sends to compare the first round trip of ``result``."""
    return {"kind": "pair", "row": result["pairs"][0]["id"]}


def google(answer):
    """A provider that lets ``answer(market, options)`` change its options."""

    def search(*args, **kwargs):
        return answer(args[4].country, fake_detail_results(*args, **kwargs))

    return search


def dearer(options, by):
    return [replace(option, price=option.price + by) for option in options]


def heads(directory) -> list[str]:
    """The end states of the comparisons the history holds."""
    rows = query(directory, "SELECT status FROM market_comparison ORDER BY id")
    return [status for (status,) in rows]


def chosen_oneway(result):
    row = result["cities"][-1]["rows"][-1]
    return (
        {"row": row["id"]},
        [(row["date"], result["options"][row["id"]])],
        row["keys"]["price"],
    )


# --- Chrome below the booking browser ----------------------------------------


def make_item(code="DE") -> BookingItem:
    return BookingItem(Market(code, code), (option(operating=None, price=50.0),))


def offer(vendor="Opodo", price=134.0, currency="EUR", direct=False, **fields: Any):
    """A vendor offer; ``fields`` are its original amount and its click."""
    return VendorOffer(
        vendor=vendor,
        price=price,
        currency=currency,
        airline_direct=direct,
        **fields,
    )


class VirtualClock:
    """Time that passes only in ``pause``, so no test waits for it.

    The earliest sleeper wakes once every other task has had its turn; tasks
    that sleep side by side therefore overlap as they would in real time.
    """

    # Turns of the event loop after which the other tasks are taken as waiting.
    IDLE_TURNS = 20

    def __init__(self) -> None:
        self.now = 0.0
        self._sleeping: list[tuple[float, int]] = []
        self._tickets = count()

    async def pause(self, seconds: float) -> None:
        sleeper = (self.now + seconds, next(self._tickets))
        self._sleeping.append(sleeper)
        try:
            idle = 0
            while idle < self.IDLE_TURNS:
                await asyncio.sleep(0)
                idle = idle + 1 if min(self._sleeping) == sleeper else 0
            self.now = max(self.now, sleeper[0])
        finally:
            self._sleeping.remove(sleeper)


GOOGLE = "https://www.google.com"
BOOKING_RESULTS = f"{GOOGLE}/GetBookingResults"


@dataclass(frozen=True)
class FakeResponse:
    """A request of a page and its answer."""

    url: str
    body: str = ""

    async def text(self):
        return self.body


class FakePage:
    """A page that loads at ``load_at`` on the clock and then sends its requests.

    They leave ``request_after`` seconds after the load and are answered
    ``response_after`` seconds later. ``error`` lets ``goto`` fail instead.
    """

    def __init__(
        self,
        clock: VirtualClock,
        responses: Sequence[FakeResponse] = (),
        *,
        error: Exception | None = None,
        load_at: float = 0.0,
        request_after: float = 0.0,
        response_after: float = 0.0,
    ) -> None:
        self.clock = clock
        self.responses = responses
        self.error = error
        self.load_at = load_at
        self.request_after = request_after
        self.response_after = response_after
        self.handlers: list[tuple[str, Callable[[Any], None]]] = []
        self.opened: list[str] = []
        self.opened_at = nan  # on the clock, once it is open
        self._loaded = asyncio.Event()
        self._life: asyncio.Task[None] | None = None

    @property
    def market(self) -> str:
        [url] = self.opened
        return parse_qs(urlsplit(url).query)["gl"][0]

    def on(self, event, handler):
        self.handlers.append((event, handler))

    async def goto(self, url, *, wait_until, timeout):
        self.opened.append(url)
        self.opened_at = self.clock.now
        if self.error is not None:
            raise self.error
        self._life = asyncio.create_task(self._live())
        if wait_until == "load":
            await self._loaded.wait()

    async def wait_for_load_state(self, state="load", *, timeout=None):
        assert state == "load"
        await self._loaded.wait()

    def close(self) -> None:
        if self._life is not None:
            self._life.cancel()

    async def _live(self) -> None:
        await self.clock.pause(max(0.0, self.load_at - self.clock.now))
        self._loaded.set()
        self._emit("load", self)
        await self.clock.pause(self.request_after)
        for response in self.responses:
            self._emit("request", response)
        await self.clock.pause(self.response_after)
        for response in self.responses:
            self._emit("response", response)

    def _emit(self, event, value) -> None:
        for wanted, handler in self.handlers:
            if wanted == event:
                handler(value)


def blank_page(clock: VirtualClock, **times: Any) -> FakePage:
    """Google's empty start page: it loads, but never asks for the vendors."""
    return FakePage(clock, [FakeResponse(f"{GOOGLE}/GetOtherResults")], **times)


def vendor_page(clock: VirtualClock, *vendors: str, **times: Any) -> FakePage:
    """A booking page with one answer per vendor, by default a full list."""
    names = vendors or ("Opodo", "Kiwi", "eDreams")
    return FakePage(clock, [FakeResponse(BOOKING_RESULTS, n) for n in names], **times)


def failing_page(clock: VirtualClock) -> FakePage:
    """A page that cannot be opened, as without a network."""
    return FakePage(clock, error=RuntimeError("net::ERR_INTERNET_DISCONNECTED"))


def unanswered_page(clock: VirtualClock) -> FakePage:
    """A page that asks for its vendors, but gets no answer before the timeout."""
    return vendor_page(clock, response_after=3600.0)


def one_offer_per_answer(bodies) -> list[VendorOffer]:
    """Reads what ``vendor_page`` answers, in place of ``parse_booking_options``."""
    return [offer(body) for body in bodies or ()]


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
        if self.page is not None:
            self.page.close()


class FakeBrowser:
    """Chrome; ``new_page`` makes the page of a load, for a test of the real load."""

    def __init__(self, new_page: Callable[[], FakePage | None] = lambda: None) -> None:
        self.new_page = new_page
        self.contexts = []
        self.options = []

    async def new_context(self, **kwargs):
        self.options.append(kwargs)
        context = FakeContext(self.new_page())
        self.contexts.append(context)
        return context

    async def new_browser_cdp_session(self):
        raise RuntimeError("no DevTools to place a window with")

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
