"""The market comparison dialog of pair, one-way and combination cards."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl

import pytest
from fake_flights import fake_detail_results, use_provider
from fake_markets import booked, offer
from google_rows import CLICK_URL
from page_helpers import open_app, submit_button
from playwright.sync_api import Locator, Page, expect
from results_page import search

from flight_search import fli_api, market_compare
from flight_search.booking_browser import BrowserBooking
from flight_search.markets import Market

# Germany comes last, so its failures end the vendor phase after the others.
MARKETS = (
    Market("GB", "United Kingdom"),
    Market("US", "United States"),
    Market("DE", "Germany"),
)
# Per leg; the US price is below every fare of the fake flights.
VENDOR_PRICES = {"GB": 100.0, "US": 20.0}

pytestmark = pytest.mark.parametrize("app_url", [{"per_city": 1}], indirect=True)


def form_fields(vendor: str) -> list[tuple[str, str]]:
    """What the button of ``vendor`` posts, with characters a form encodes."""
    return [("u", f"{vendor}+/=&"), ("v", "1")]


def vendor_name(adults: int, *, thorough: bool) -> str:
    return f"Test OTA {adults} {'thorough' if thorough else 'quick'}"


class FakeBookingBrowser:
    """Confirms GB and US, each with two vendors of the same price, and fails for
    Germany. The name of the first vendor carries what the comparison was started
    with; it charges pounds, Aegean charges euros."""

    def __init__(self, settings, *, thorough=False, **kwargs):
        self.vendor = vendor_name(settings.adults, thorough=thorough)

    def price_many(self, items, *, cancel, progress):
        bookings = []
        for item in items:
            price = VENDOR_PRICES.get(item.market.code)
            if price is None:
                booking = BrowserBooking("failed", error="no vendor list")
            else:
                pounds = fli_api.Money(amount=17.0, currency="GBP")
                booking = booked(
                    *(
                        offer(
                            *(vendor, price),
                            original=original,
                            click=fli_api.VendorClick(
                                url=CLICK_URL, fields=tuple(form_fields(vendor))
                            ),
                        )
                        for vendor, original in (
                            (self.vendor, pounds),
                            ("Aegean", None),
                        )
                    )
                )
            bookings.append(booking)
            progress(item, booking)
        return bookings


@pytest.fixture(autouse=True)
def fake_markets(monkeypatch):
    monkeypatch.setattr(market_compare, "load_markets", lambda: MARKETS)
    monkeypatch.setattr(market_compare, "BookingBrowser", FakeBookingBrowser)


def open_comparison(card: Locator) -> Locator:
    """The dialog that ``Compare markets`` of a flight card opens."""
    card.get_by_role("button", name="Compare markets").click()
    return card.page.get_by_role("dialog", name="Market prices")


def test_a_pair_comparison_runs_as_chosen_and_stays_reachable(page: Page, app_url: str):
    """The comparison runs with the adults and the thoroughness chosen in the
    dialog, shows the cheapest market with its vendors, marks a market
    without vendor price and reopens from the notice after closing."""
    search(page, app_url)
    dialog = open_comparison(page.locator("#pairs").get_by_role("article").first)
    expect(dialog).to_contain_text("≈ 9–18 vendor pages")

    dialog.get_by_label("Adults").select_option("2")
    dialog.get_by_label("Thorough").check()
    expect(dialog).to_contain_text("≈ 6 search requests for 2 adults")
    expect(dialog).to_contain_text("≈ 18 vendor pages")
    expect(dialog).to_contain_text("2 passes")

    dialog.get_by_role("button", name="Start comparison").click()
    expect(dialog).to_contain_text("Cheapest market: United States", timeout=15_000)
    winner = dialog.get_by_role("row", name="United States")
    expect(winner.get_by_role("cell", name="€40", exact=True).first).to_be_visible()
    expect(winner).to_contain_text(vendor_name(2, thorough=True))
    expect(winner).not_to_contain_text("Google price")
    expect(dialog.get_by_role("row", name="Germany")).to_contain_text("Google price")
    expect(dialog.get_by_role("alert")).to_contain_text("Vendor prices incomplete")

    dialog.get_by_role("button", name="Close", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Cheapest market: United States")).to_be_visible()
    page.get_by_role("button", name="show", exact=True).click()
    expect(dialog.get_by_role("row", name="United States")).to_be_visible()


def test_a_vendor_of_the_cheapest_market_opens_in_a_new_tab(page: Page, app_url: str):
    """A click on a vendor posts its form to Google, which leads on to the vendor.
    A dearer market only names its vendors; the link to Google stays."""
    posted = []

    def answer(route):
        posted.append(route.request)
        route.fulfill(content_type="text/html", body="<title>Vendor</title>")

    # Nothing leaves the machine.
    page.context.route(re.compile(r"^https?://(?!127\.0\.0\.1|localhost)"), answer)
    search(page, app_url)
    dialog = open_comparison(page.locator("#pairs").get_by_role("article").first)
    dialog.get_by_role("button", name="Start comparison").click()
    expect(dialog).to_contain_text("Cheapest market: United States", timeout=15_000)
    vendor = vendor_name(1, thorough=False)
    winner = dialog.get_by_role("row", name="United States")
    dearer = dialog.get_by_role("row", name="United Kingdom")
    expect(dearer).to_contain_text(f"{vendor} · £17")
    expect(dearer).to_contain_text("Aegean")
    expect(dearer.get_by_role("button")).to_have_count(0)
    for row, country in ((winner, "United States"), (dearer, "United Kingdom")):
        expect(
            row.get_by_role("link", name=f"Open Google Flights in {country}")
        ).to_be_visible()
    expect(winner.get_by_role("button", name="Aegean").first).to_be_visible()

    with page.context.expect_page() as opened:
        winner.get_by_role("button", name=f"{vendor} · £17").first.click()

    expect(opened.value).to_have_title("Vendor")
    [request] = posted
    assert (request.method, request.url) == ("POST", CLICK_URL)
    assert parse_qsl(request.post_data) == form_fields(vendor)
    # The comparison is still open in the first tab.
    expect(winner).to_be_visible()


def test_a_flight_missing_in_the_own_market_is_named_and_all_markets_can_follow(
    page: Page, app_url: str, monkeypatch
):
    """The dialog says which flight the own market does not list for how many
    adults, and its button compares all markets with the same choices."""

    def no_return_in_germany(origins, destinations, day, window, settings, **kwargs):
        if settings.country == "DE" and "FRA" in destinations:
            return []
        return fake_detail_results(
            origins, destinations, day, window, settings, **kwargs
        )

    search(page, app_url)
    use_provider(monkeypatch, no_return_in_germany)
    dialog = open_comparison(page.locator("#pairs").get_by_role("article").first)
    dialog.get_by_label("Adults").select_option("2")
    with page.expect_response(
        lambda response: (
            response.request.method == "POST"
            and response.url.endswith("/market-comparison")
        )
    ) as started:
        dialog.get_by_role("button", name="Start comparison").click()
    target = started.value.json()["target"]
    [outbound], [inbound] = target["outbound"]["flights"], target["return"]["flights"]

    anyway = dialog.get_by_role("button", name="Check all markets anyway")
    expect(anyway).to_be_visible(timeout=15_000)
    message = dialog.get_by_role("alert")
    expect(message).to_contain_text(inbound["origin"])
    expect(message).to_contain_text(inbound["departure"][11:16])
    expect(message).to_contain_text("2 adults")
    expect(message).not_to_contain_text(outbound["departure"][11:16])

    anyway.click()
    expect(dialog).to_contain_text("Cheapest market: United States", timeout=15_000)
    expect(
        dialog.get_by_role("row", name="United States")
        .get_by_role("button", name=vendor_name(2, thorough=False))
        .first
    ).to_be_visible()
    expect(anyway).to_be_hidden()


def test_a_oneway_card_opens_the_comparison_of_its_flight(page: Page, app_url: str):
    open_app(page, app_url)
    page.get_by_text("One-way", exact=True).click()
    submit_button(page).click()
    card = page.locator("#oneway").get_by_role("article").first
    expect(card).to_be_visible(timeout=15_000)
    dialog = open_comparison(card)
    expect(dialog).to_contain_text("3 markets")
    expect(dialog).to_contain_text("≈ 3 search requests")


def test_a_chosen_combination_opens_the_comparison_of_both_flights(
    page: Page, app_url: str
):
    search(page, app_url)
    page.get_by_role("tab", name="Outbound first").click()
    # A selectable outbound flight names its one-way ticket: "€32 outbound · LH100".
    page.locator("#outbounds").get_by_role(
        "button", name=re.compile(r" outbound · ")
    ).first.click()
    dialog = open_comparison(page.get_by_role("article", name="Your combination"))
    expect(dialog).to_contain_text("3 markets")
    expect(dialog).to_contain_text("≈ 6 search requests")
