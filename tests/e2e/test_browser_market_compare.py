"""The market comparison dialog of pair, one-way and combination cards."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from threading import Event
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

import pytest
from cache_failures import failing_write
from fake_flights import flight_leg, flight_option
from google_rows import CLICK_URL
from market_compare_page import (
    AMERICA,
    BRITAIN,
    GERMANY,
    first_pair,
    fold,
    form_fields,
    hide_return_in_germany,
    market_rows,
    open_comparison,
    start_comparison,
    step,
    use_markets,
    vendor_name,
)
from page_helpers import (
    edit_search,
    live_searches,
    open_app,
    submit_button,
    watch_search_requests,
)
from picker_controls import combobox, option
from playwright.sync_api import Page, expect
from recorded_searches import recording
from results_page import search

pytestmark = pytest.mark.parametrize("app_url", [{"per_city": 1}], indirect=True)


@pytest.fixture
def app_options(tmp_path):
    """With the cache on, as it is by default: it keeps the comparisons."""
    return {"cache_enabled": True, "cache_dir": tmp_path / "cache"}


@pytest.fixture(autouse=True)
def fake_markets(monkeypatch):
    use_markets(monkeypatch)


def ended(end: str, size: str) -> re.Pattern[str]:
    """The line under the title once a comparison has ended."""
    return re.compile(rf"{end} \d\d:\d\d · {size}")


def test_a_pair_comparison_leads_from_its_options_to_the_result_and_back(
    page: Page, app_url: str
):
    """The start view names the time and the risk, on request also the cost. The
    comparison runs with the chosen adults and thoroughness, stays reachable from
    the notice after closing, and Compare again only returns to the options."""
    search(page, app_url)
    dialog = open_comparison(first_pair(page))
    title = dialog.get_by_role("heading", name="Market prices")
    expect(dialog).to_contain_text("Allow up to 5 minutes")
    expect(dialog.get_by_text("IP address").first).to_be_visible()
    cost = dialog.get_by_text("≈ 6 search requests")
    expect(cost).to_be_hidden()
    fold(dialog, "How the comparison works").click()
    expect(cost).to_be_visible()
    expect(dialog).to_contain_text("≈ 9–18 ")

    dialog.get_by_label("Adults").select_option("2")
    thorough = dialog.get_by_label("Thorough")
    thorough.check()
    expect(dialog).to_contain_text("≈ 18 ")

    start_comparison(dialog)
    expect(dialog).to_contain_text(
        ended("Finished", "3 markets · 2 adults"), timeout=15_000
    )
    expect(title).to_be_focused()
    expect(dialog.get_by_role("heading", name="€40")).to_contain_text("cheapest")
    cheapest = market_rows(dialog, AMERICA)
    expect(cheapest).to_contain_text(vendor_name(2, thorough=True))
    expect(cheapest).not_to_contain_text("No vendor price")
    expect(market_rows(dialog, GERMANY)).to_contain_text("No vendor price")
    expect(dialog.get_by_role("alert")).to_contain_text("Vendor prices incomplete")

    dialog.get_by_role("button", name="Close", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Cheapest market: United States")).to_be_visible()
    page.get_by_role("button", name="show", exact=True).click()
    expect(cheapest).to_be_visible()

    dialog.get_by_role("button", name="Compare again").click()
    expect(dialog.get_by_role("button", name="Start comparison")).to_be_enabled()
    expect(title).to_be_focused()
    expect(dialog.get_by_label("Adults")).to_have_value("2")
    expect(thorough).to_be_checked()


def test_a_comparison_opens_again_after_a_reload_until_the_user_compares_again(
    page: Page, app_url: str
):
    """A long run is not lost with the page. It keeps no vendor links, so the
    vendors are only named. The options stay open while the user changes the adults
    and lead back to the stored comparison of the chosen number."""
    search(page, app_url)
    dialog = open_comparison(first_pair(page))
    start_comparison(dialog)
    expect(dialog).to_contain_text(
        ended("Finished", "3 markets · 1 adult"), timeout=15_000
    )

    search(page, app_url)
    open_comparison(first_pair(page))

    stored = dialog.get_by_text(
        re.compile(r"From \d{1,2} \w{3}, \d\d:\d\d · 3 markets · 1 adult")
    )
    expect(stored).to_be_visible()
    america = market_rows(dialog, AMERICA)
    vendor = vendor_name(1, thorough=False)
    expect(america).to_contain_text("Aegean")
    expect(america).to_contain_text(f"{vendor} · £17")
    expect(america.get_by_role("button")).to_have_count(0)
    to_google = re.compile(rf"Google Flights.*Outbound.*{AMERICA.name}")
    expect(america.get_by_role("link", name=to_google)).to_be_visible()
    expect(dialog).to_contain_text("Use Google to book a stored offer.")

    dialog.get_by_role("button", name="Compare again").click()
    start = dialog.get_by_role("button", name="Start comparison")
    back = dialog.get_by_role("button", name="Back to stored comparison")
    expect(back).to_be_visible()
    adults = dialog.get_by_label("Adults")
    adults.select_option("2")
    expect(start).to_be_enabled()
    expect(back).to_be_hidden()
    adults.select_option("1")
    expect(back).to_be_visible()
    expect(start).to_be_visible()

    back.click()
    expect(stored).to_be_visible()
    expect(dialog.get_by_role("heading", name="Market prices")).to_be_focused()


def test_a_stored_comparison_opens_while_another_one_runs(
    page: Page, app_url: str, monkeypatch, held_vendors
):
    """A run can take half an hour. Meanwhile only the start of another one has to
    wait, and the options say for which flights."""
    search(page, app_url)
    pairs = page.locator("#pairs").get_by_role("article")
    dialog = open_comparison(pairs.nth(1))
    start_comparison(dialog)
    expect(dialog).to_contain_text("Finished", timeout=15_000)
    dialog.get_by_role("button", name="Close", exact=True).click()
    use_markets(monkeypatch, held=held_vendors)
    open_comparison(pairs.nth(0))
    start_comparison(dialog)
    expect(step(dialog, "vendor prices")).to_be_visible(timeout=15_000)
    dialog.get_by_role("button", name="Close", exact=True).click()

    open_comparison(pairs.nth(1))

    expect(dialog).to_contain_text("Use Google to book a stored offer.")
    dialog.get_by_role("button", name="Compare again").click()
    expect(dialog.get_by_role("status")).to_contain_text("already running for FRA → ")
    start = dialog.get_by_role("button", name="Start comparison")
    expect(start).to_be_disabled()
    held_vendors.set()
    expect(start).to_be_enabled(timeout=15_000)
    expect(dialog.get_by_role("status")).to_be_hidden()


def test_a_vendor_of_the_cheapest_market_opens_in_a_new_tab(page: Page, app_url: str):
    """A click on a vendor posts its form to Google, which leads on to the vendor.
    The link to Google stays; a dearer market is only named, in a closed line."""
    posted = []

    def answer(route):
        posted.append(route.request)
        route.fulfill(content_type="text/html", body="<title>Vendor</title>")

    # Nothing leaves the machine.
    page.context.route(re.compile(r"^https?://(?!127\.0\.0\.1|localhost)"), answer)
    search(page, app_url)
    dialog = open_comparison(first_pair(page))
    start_comparison(dialog)
    cheapest = market_rows(dialog, AMERICA)
    expect(cheapest).to_be_visible(timeout=15_000)
    for ticket in ("Outbound", "Return", "Round trip"):
        to_google = re.compile(rf"Google Flights.*{ticket}.*{AMERICA.name}")
        expect(cheapest.get_by_role("link", name=to_google)).to_be_visible()
    britain = dialog.get_by_text(BRITAIN.name)
    expect(britain).to_be_hidden()
    fold(dialog, "1 costs more").click()
    expect(britain).to_be_visible()
    for role in ("button", "link"):
        expect(dialog.get_by_role(role, name=BRITAIN.name)).to_have_count(0)

    vendor = vendor_name(1, thorough=False)
    outbound = re.compile(rf"{vendor} · £17.*Outbound.*{AMERICA.name}")
    with page.context.expect_page() as opened:
        cheapest.get_by_role("button", name=outbound).click()

    expect(opened.value).to_have_title("Vendor")
    [request] = posted
    assert (request.method, request.url) == ("POST", CLICK_URL)
    assert parse_qsl(request.post_data) == form_fields(vendor)
    # The comparison is still open in the first tab.
    expect(cheapest).to_be_visible()


def test_a_running_comparison_shows_its_steps_and_keeps_its_prices_after_a_cancel(
    page: Page, app_url: str, monkeypatch, held_vendors: Event
):
    """Closing the dialog does not end the run, as the dialog says."""
    use_markets(
        monkeypatch, {AMERICA: 20.0, BRITAIN: 100.0, GERMANY: 100.0}, held=held_vendors
    )
    search(page, app_url)
    dialog = open_comparison(first_pair(page))
    start_comparison(dialog)

    vendors = step(dialog, "Vendor prices")
    expect(vendors).to_contain_text("2 of 6", timeout=15_000)
    expect(vendors.get_by_role("progressbar")).to_be_visible()
    expect(step(dialog, "Markets")).to_contain_text("3 of 3")
    expect(step(dialog, "Round-trip prices")).to_contain_text("Waiting")
    expect(dialog).to_contain_text(re.compile(r"\d+s elapsed"))
    expect(dialog).to_contain_text(re.compile(r"closing .* running", re.IGNORECASE))
    expect(dialog.get_by_role("heading", name="Market prices")).to_be_focused()

    dialog.get_by_role("button", name="Close", exact=True).click()
    page.get_by_role("button", name="show", exact=True).click()
    dialog.get_by_role("button", name="Cancel comparison").click()

    expect(dialog).to_contain_text(
        ended("Cancelled", "3 markets · 1 adult"), timeout=15_000
    )
    expect(dialog.get_by_role("heading", name="€40")).to_be_visible()
    expect(market_rows(dialog, AMERICA)).to_contain_text(vendor_name(1, thorough=False))
    expect(dialog.get_by_role("button", name="Compare again")).to_be_visible()


def test_a_flight_missing_in_the_own_market_is_named_and_all_markets_can_follow(
    page: Page, app_url: str, monkeypatch
):
    """The user goes back to the options or compares all markets with the same
    choices; without an own price there is nothing to save against. The stop is
    kept in the history too, so it also says when that failed."""
    search(page, app_url)
    failing_write(monkeypatch, "put_market_comparison")
    hide_return_in_germany(monkeypatch)
    dialog = open_comparison(first_pair(page))
    dialog.get_by_label("Adults").select_option("2")
    start_comparison(dialog)

    missing = dialog.get_by_role("heading", name="Return flight missing in Germany")
    expect(missing).to_be_visible(timeout=15_000)
    expect(dialog.get_by_text("Found", exact=True)).to_have_count(1)
    expect(dialog.get_by_text("Not seen", exact=True)).to_have_count(1)
    expect(dialog.get_by_role("alert")).to_have_text("Not saved to history.")

    dialog.get_by_role("button", name="Back to options").click()
    expect(missing).to_be_hidden()
    expect(dialog.get_by_label("Adults")).to_have_value("2")
    start_comparison(dialog)
    dialog.get_by_role("button", name="Check all markets anyway").click(timeout=15_000)

    expect(dialog).to_contain_text(
        "No price for Germany. Savings are unavailable.", timeout=15_000
    )
    expect(market_rows(dialog, AMERICA)).to_contain_text(vendor_name(2, thorough=False))
    expect(missing).to_be_hidden()


def test_a_oneway_card_compares_its_one_flight(page: Page, app_url: str):
    open_app(page, app_url)
    page.get_by_text("One-way", exact=True).click()
    submit_button(page).click()
    card = page.locator("#oneway").get_by_role("article").first
    expect(card).to_be_visible(timeout=15_000)
    dialog = open_comparison(card)
    fold(dialog, "How the comparison works").click()
    expect(dialog).to_contain_text("≈ 3 search requests")

    start_comparison(dialog)

    price = dialog.get_by_role("article", name="€20")
    expect(price).to_contain_text("One-way ticket", timeout=15_000)
    america = market_rows(price, AMERICA)
    expect(america.get_by_text("Flight", exact=True)).to_be_visible()
    for absent in ("Return", "Round trip"):
        expect(america).not_to_contain_text(absent)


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
    fold(dialog, "How the comparison works").click()
    expect(dialog).to_contain_text("≈ 6 search requests")


def test_a_shared_market_comparison_reopens_with_its_search_or_on_its_own(
    page: Page, app_url: str, monkeypatch
):
    """The address follows the dialog and a standalone link restores its party."""

    def connecting_flight(origins, destinations, day, *args, **kwargs):
        if "FRA" not in origins or "LIS" not in destinations:
            return []
        first = datetime.combine(day, datetime.min.time()).replace(hour=8)
        return [
            flight_option(
                [
                    flight_leg("FRA", "BCN", first, number="401"),
                    flight_leg("BCN", "LIS", first + timedelta(hours=4), number="402"),
                ]
            )
        ]

    provider = recording(monkeypatch, connecting_flight)
    search(page, app_url, oneway=True)
    card = page.locator("#oneway").get_by_role("article").first
    expect(card).to_be_visible(timeout=15_000)
    edit_search(page)
    cabin = combobox(page, "Cabin")
    cabin.click()
    expect(option(page, "Cabin", "Economy")).to_have_attribute("aria-selected", "true")
    option(page, "Cabin", "Business").click()
    dialog = open_comparison(card)
    dialog.get_by_label("Adults").select_option("2")
    start_comparison(dialog)
    expect(dialog).to_contain_text(
        ended("Finished", "3 markets · 2 adults"), timeout=15_000
    )

    expect(page).to_have_url(re.compile(r"[?&]compare=true(?:&|$)"), timeout=3_000)
    written = page.url
    query = urlsplit(written).query
    params = parse_qs(query)
    [flight] = params["flight"]
    assert re.fullmatch(r"LH401@\d{4}-\d{2}-\d{2}\+LH402", flight)
    assert "%2B" in query
    assert params["compare_adults"] == ["2"]
    assert params["cabin"] == ["ECONOMY"]
    dialog.get_by_role("button", name="Close", exact=True).click()
    expect(dialog).to_be_hidden()
    closed = parse_qs(urlsplit(page.url).query)
    assert "compare" not in closed
    assert closed["cabin"] == ["BUSINESS"]
    cabin.click()
    expect(option(page, "Cabin", "Business")).to_have_attribute("aria-selected", "true")
    cabin.press("Escape")

    # No search is attached. The old literal + and the URL-encoded spelling
    # must both resolve to the history record for two adults in Economy.
    standalone = urlencode(
        {"flight": flight, "compare": "true", "adults": "2", "cabin": "ECONOMY"}
    ).replace("%2B", "+")
    linked = page.context.new_page()
    try:
        requests = watch_search_requests(linked)
        provider.calls.clear()
        stored = linked.get_by_role("dialog", name="Market prices")
        with linked.expect_request("**/api/searches/from-cache"):
            linked.goto(written)
        expect(stored).to_contain_text(vendor_name(2, thorough=False), timeout=10_000)
        expect(stored.get_by_role("button", name="Compare again")).to_be_visible()
        assert live_searches(requests) == []
        requests.clear()
        linked.goto(f"{app_url}/?{standalone}")
        expect(stored).to_contain_text(vendor_name(2, thorough=False), timeout=10_000)
        expect(stored.get_by_role("button", name="Compare again")).to_have_count(0)
        linked.reload()
        expect(stored).to_contain_text(vendor_name(2, thorough=False), timeout=10_000)
        missing = standalone.replace("LH401", "LH999")
        linked.goto(f"{app_url}/?{missing}")
        expect(stored).to_contain_text(
            re.compile(r"no (?:stored|saved).*comparison", re.IGNORECASE)
        )
        assert requests == []
        assert provider.calls == []
    finally:
        linked.close()
