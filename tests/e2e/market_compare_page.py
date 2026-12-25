"""The dialog ``Market prices`` in browser tests, with fake markets behind it.

``use_markets`` answers the booking pages; the searches of the markets reach the
fake flights of ``app_url`` like every other search. The dialog names each
market as a region and each price as an article.
"""

from __future__ import annotations

from collections.abc import Mapping
from threading import Event

from fake_flights import fake_detail_results, use_provider
from fake_markets import NO_PRICE, booked, offer
from google_rows import CLICK_URL
from playwright.sync_api import Locator, Page

from flight_search import fli_api, market_compare
from flight_search.booking_browser import BrowserBooking
from flight_search.markets import Market

GERMANY = Market("DE", "Germany")
BRITAIN = Market("GB", "United Kingdom")
AMERICA = Market("US", "United States")
# What each flight costs at the vendors; None fails. The American price is below
# every fare of the fake flights, the British one above. Germany comes last, so
# its failures end the vendor phase after the others.
FARES = {BRITAIN: 100.0, AMERICA: 20.0, GERMANY: None}


def form_fields(vendor: str) -> list[tuple[str, str]]:
    """What the button of ``vendor`` posts, with characters a form encodes."""
    return [("u", f"{vendor}+/=&"), ("v", "1")]


def vendor_name(adults: int, *, thorough: bool) -> str:
    return f"Test OTA {adults} {'thorough' if thorough else 'quick'}"


def _booking(vendor: str, price: float) -> BrowserBooking:
    """Two vendors with the same price: ``vendor`` charges pounds, Aegean euros."""
    pounds = fli_api.Money(amount=17.0, currency="GBP")
    return booked(
        *(
            offer(
                *(name, price),
                original=original,
                click=fli_api.VendorClick(
                    url=CLICK_URL, fields=tuple(form_fields(name))
                ),
            )
            for name, original in ((vendor, pounds), ("Aegean", None))
        )
    )


def use_markets(
    monkeypatch,
    fares: Mapping[Market, float | None] = FARES,
    *,
    held: Event | None = None,
) -> None:
    """Compare the markets of ``fares``, whose vendors sell each flight for that
    price and no round-trip ticket.

    The name of the first vendor carries what the comparison was started with.
    With ``held`` only the flights of the first market get their price until it
    is set or the comparison is cancelled.
    """

    class FakeBookingBrowser:
        def __init__(self, settings, *, thorough=False, **_options):
            self.vendor = vendor_name(settings.adults, thorough=thorough)

        def price_many(self, items, *, cancel, progress):
            first = items[0].market
            for item in items:
                if held is not None and item.market != first:
                    while not cancel.is_set() and not held.wait(0.02):
                        pass
                if cancel.is_set():
                    return
                price = fares[item.market]
                if len(item.options) == 2:
                    progress(item, NO_PRICE)
                elif price is None:
                    progress(item, BrowserBooking("failed", error="no vendor list"))
                else:
                    progress(item, _booking(self.vendor, price))

    monkeypatch.setattr(market_compare, "load_markets", lambda: tuple(fares))
    monkeypatch.setattr(market_compare, "BookingBrowser", FakeBookingBrowser)


def hide_return_in_germany(monkeypatch) -> None:
    """From now on Google lists no flight back to Frankfurt in the own market."""

    def answer(origins, destinations, day, window, settings, **kwargs):
        if settings.country == GERMANY.code and "FRA" in destinations:
            return []
        return fake_detail_results(
            origins, destinations, day, window, settings, **kwargs
        )

    use_provider(monkeypatch, answer)


def open_comparison(card: Locator) -> Locator:
    """The dialog that ``Compare markets`` of a flight card opens."""
    card.get_by_role("button", name="Compare markets").click()
    return card.page.get_by_role("dialog", name="Market prices")


def first_pair(page: Page) -> Locator:
    return page.locator("#pairs").get_by_role("article").first


def start_comparison(dialog: Locator) -> None:
    dialog.get_by_role("button", name="Start comparison").click()


def market_rows(dialog: Locator, market: Market) -> Locator:
    """The tickets of one market in the result."""
    return dialog.get_by_role("region", name=market.name)


def step(dialog: Locator, name: str) -> Locator:
    """One step of the running comparison."""
    return dialog.get_by_role("listitem").filter(has_text=name)


def fold(dialog: Locator, line: str) -> Locator:
    """The line that opens and closes a part of the dialog."""
    return dialog.locator("summary").filter(has_text=line)
