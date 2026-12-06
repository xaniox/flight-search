"""The market comparison dialog of pair, one-way and combination cards."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect
from test_browser_search import ONE_PER_CITY, search

from flight_search import market_compare
from flight_search.booking_browser import BrowserBooking
from flight_search.markets import Market

MARKET_DE = Market("DE", "Germany")
MARKET_GB = Market("GB", "United Kingdom")
MARKET_US = Market("US", "United States")
VENDOR_PRICES = {"DE": 110.0, "GB": 100.0, "US": 80.0}


class FakeBookingBrowser:
    def __init__(self, settings, **kwargs):
        self.settings = settings

    def price_many(self, items, *, cancel, progress):
        bookings = []
        for item in items:
            booking = BrowserBooking(
                "full",
                price=VENDOR_PRICES.get(item.market.code, 90.0),
                currency="EUR",
                vendor=f"Test OTA {self.settings.adults}",
                booking_url="https://example.test/vendor",
            )
            bookings.append(booking)
            progress(item, booking)
        return bookings


class FailingBookingBrowser(FakeBookingBrowser):
    def price_many(self, items, *, cancel, progress):
        raise RuntimeError("fake browser crashed")


@pytest.fixture
def market_setup(monkeypatch):
    monkeypatch.setattr(
        market_compare, "load_markets", lambda: (MARKET_DE, MARKET_GB, MARKET_US)
    )
    monkeypatch.setattr(market_compare, "BookingBrowser", FakeBookingBrowser)


def compare_button(card):
    return card.get_by_role("button", name="Compare markets")


@ONE_PER_CITY
def test_pair_comparison_shows_estimate_winner_and_thorough_mode(
    page: Page, app_url: str, market_setup
):
    search(page, app_url)
    compare_button(page.locator("#pairs .trip").first).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Market prices")
    expect(dialog).to_contain_text("3 markets")
    expect(dialog).to_contain_text("≈ 6–12 vendor pages")
    expect(dialog).to_contain_text("Start comparison")

    dialog.get_by_label(re.compile("Thorough")).check()
    expect(dialog).to_contain_text("≈ 12 vendor pages")
    expect(dialog).to_contain_text("2 passes")

    dialog.get_by_role("button", name="Start comparison").click()
    expect(dialog).to_contain_text("Cheapest market", timeout=15_000)
    winner = dialog.get_by_role("row").filter(has_text="United States")
    expect(winner).to_be_visible()
    expect(winner).to_contain_text("160")
    vendor_link = winner.locator("td.vendor a").first
    expect(vendor_link).to_have_attribute("href", "https://example.test/vendor")
    expect(vendor_link).to_contain_text("Test OTA")
    expect(winner.locator(".fallback-badge")).to_have_count(0)


@ONE_PER_CITY
def test_provider_failure_falls_back_to_the_google_price(
    page: Page, app_url: str, market_setup, monkeypatch
):
    monkeypatch.setattr(market_compare, "BookingBrowser", FailingBookingBrowser)
    search(page, app_url)
    compare_button(page.locator("#pairs .trip").first).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name="Start comparison").click()
    expect(dialog).to_contain_text("Vendor prices incomplete", timeout=15_000)
    winner = dialog.get_by_role("row").filter(has_text="United States")
    expect(winner).to_be_visible()
    expect(winner.locator(".fallback-badge")).to_have_text("Google price")


@ONE_PER_CITY
def test_a_finished_comparison_stays_reachable_from_the_toast(
    page: Page, app_url: str, market_setup
):
    search(page, app_url)
    compare_button(page.locator("#pairs .trip").first).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name="Start comparison").click()
    expect(dialog).to_contain_text("Cheapest market", timeout=15_000)
    dialog.get_by_role("button", name="Close", exact=True).click()

    toast = page.locator(".market-toasts")
    expect(toast).to_contain_text("Cheapest market: United States")
    toast.get_by_role("button", name="show").click()
    expect(page.get_by_role("dialog")).to_contain_text("Cheapest market")


@ONE_PER_CITY
def test_oneway_card_opens_the_comparison_for_its_row(
    page: Page, app_url: str, market_setup
):
    page.goto(app_url)
    page.get_by_text("One-way", exact=True).click()
    page.get_by_role("button", name="Search flights").click()
    card = page.locator("#oneway .trip").first
    expect(card).to_be_visible(timeout=15_000)
    compare_button(card).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("3 markets")
    expect(dialog).to_contain_text("≈ 3 search requests")


@ONE_PER_CITY
def test_outbound_first_combination_opens_the_comparison(
    page: Page, app_url: str, market_setup
):
    search(page, app_url)
    page.get_by_role("tab", name="Outbound first").click()
    outbounds = page.locator("#outbounds .option")
    expect(outbounds.first).to_be_visible(timeout=2000)
    outbounds.first.click()
    combination = page.locator("#combination")
    expect(combination).to_be_visible(timeout=2000)
    compare_button(combination).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("3 markets")
    expect(dialog).to_contain_text("≈ 6 search requests")


@ONE_PER_CITY
def test_a_comparison_prices_the_selected_adult_count(
    page: Page, app_url: str, market_setup, flight_gates
):
    search(page, app_url)
    compare_button(page.locator("#pairs .trip").first).click()
    dialog = page.get_by_role("dialog")
    adults = dialog.get_by_label("Adults")

    expect(adults).to_be_enabled()
    adults.select_option("2")
    expect(dialog).to_contain_text("2 adults")

    # Hold the return-leg fetch so the comparison stays running while the
    # select's disabled state is observed, then let it finish. The return leg
    # flies back to FRA, the fixture's only home airport.
    held = flight_gates.block_next("FRA")
    dialog.get_by_role("button", name="Start comparison").click()
    expect(adults).to_be_disabled()
    held.release.set()
    expect(dialog).to_contain_text("Cheapest market", timeout=15_000)

    winner = dialog.get_by_role("row").filter(has_text="United States")
    expect(winner.locator("td.vendor")).to_contain_text("Test OTA 2")
