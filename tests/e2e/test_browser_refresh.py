"""The refresh of a city's stale prices, from its mark to the new prices.

What a refresh asks and changes is in ``tests/integration/test_refresh.py``;
its texts and the life of its job in the browser are in
``tests/js/refresh-marks.test.js`` and ``tests/js/store.test.js``.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest
from fake_flights import use_provider
from page_helpers import attribute
from playwright.sync_api import Page, expect
from refresh_page import (
    DISCOUNT,
    changed_flights,
    refresh_notice,
    refresh_question,
    stale_mark,
    stale_search,
    start_button,
)
from results_page import (
    COMPLETE_PAIRS,
    MONTHS,
    ONE_PER_CITY,
    OUTBOUND_FLIGHTS,
    SEARCH_RESULTS,
    TWO_PER_CITY,
    city_group,
    deep_button,
    flight_cards,
    run_data,
    shown_pair,
)


@pytest.fixture
def app_options(tmp_path):
    return {"cache_enabled": True, "cache_dir": tmp_path / "cache"}


@TWO_PER_CITY
def test_a_city_is_refreshed_from_its_mark_after_a_question(
    page: Page, app_url: str, app_options, flight_gates, monkeypatch
):
    """The question names the cost, and nothing is sent before its answer."""
    stale_search(page, app_url, app_options["cache_dir"])
    lisbon = city_group(page, COMPLETE_PAIRS, "Lisbon")
    cards = flight_cards(lisbon)
    expect(cards).to_have_count(2)
    data = run_data(page)
    trips = []
    for card in cards.all():
        outbound, back = shown_pair(card)
        [price] = [
            entry["keys"]["price"]
            for entry in data["returns"][outbound]
            if entry["id"] == back
        ]
        day = date.fromisoformat(data["options"][outbound]["departure"][:10])
        trips.append((attribute(card, "aria-label"), day, price))
    (kept_dates, _, kept_price), (gone_dates, gone_day, gone_price) = trips
    asked: list[date] = []
    use_provider(monkeypatch, changed_flights({gone_day}, flight_gates, asked))

    mark = stale_mark(lisbon)
    question = refresh_question(page, "Lisbon")
    expect(mark).to_have_accessible_name("2 stale prices of Lisbon, refresh")
    expect(mark).to_contain_text("2 stale")
    expect(mark).to_have_attribute("aria-expanded", "false")
    for close in (
        lambda: page.keyboard.press("Escape"),
        lambda: page.get_by_role("heading", name="Search results").click(),
        lambda: question.get_by_role("button", name="Cancel").click(),
    ):
        mark.click()
        expect(question).to_have_accessible_name("Refresh 2 stale prices of Lisbon?")
        expect(mark).to_have_attribute("aria-expanded", "true")
        close()
        expect(question).to_have_count(0)
        expect(mark).to_have_attribute("aria-expanded", "false")

    mark.click()
    expect(question).to_contain_text(
        "They are older than 24 hours. Other prices of the same days may update too."
    )
    # Two flights out and two back.
    expect(start_button(question)).to_have_accessible_name("Refresh · ≈ 4 requests")
    assert asked == []

    fetch = flight_gates.block_next("LIS")
    start_button(question).click()
    assert fetch.entered.wait(5), "the refresh did not reach its flight fetch"
    notice = refresh_notice(page, "Lisbon")
    expect(notice).to_contain_text("Lisbon · Refresh · request 1 of 4")
    expect(notice.get_by_role("button", name="Cancel")).to_be_visible()
    expect(question).to_have_count(0)
    expect(mark).to_be_disabled()
    expect(deep_button(lisbon)).to_be_disabled()
    fetch.release.set()

    expect(notice).to_contain_text(
        "Lisbon · Refresh: 2 prices · 1 cheaper · 1 gone", timeout=15_000
    )
    expect(mark).to_have_count(0)
    expect(cards).to_have_count(1)
    expect(cards).to_have_accessible_name(kept_dates)
    change = rf"was\s*€{kept_price:.0f}\s*↓\s*€{DISCOUNT}\s*"
    expect(cards).to_contain_text(
        re.compile(rf"{change}€{kept_price - DISCOUNT:.0f}(?!\d)")
    )
    expect(lisbon).to_contain_text(
        re.compile(
            rf"{gone_dates}\s*No longer offered after the refresh · "
            rf"was\s*€{gone_price:.0f}\s*· removed at the next search"
        )
    )

    page.get_by_role("tab", name="Outbound first").click()
    outbounds = city_group(page, OUTBOUND_FLIGHTS, "Lisbon")
    expect(outbounds).to_contain_text(re.compile(change))
    expect(outbounds).not_to_contain_text("No longer offered")


@ONE_PER_CITY
def test_placeholders_beyond_those_of_a_city_fold_away(
    page: Page, app_url: str, app_options, flight_gates, monkeypatch
):
    """A one-way refresh can lose many flights; Lisbon has two a day."""
    stale_search(page, app_url, app_options["cache_dir"], oneway=True)
    first = date.fromisoformat(page.locator("#search [name=start]").input_value())
    days = [first, first + timedelta(days=1)]
    use_provider(monkeypatch, changed_flights(days, flight_gates, []))
    lisbon = city_group(page, SEARCH_RESULTS, "Lisbon")
    stale_mark(lisbon).click()
    start_button(refresh_question(page, "Lisbon")).click()
    expect(refresh_notice(page, "Lisbon")).to_contain_text("4 gone", timeout=15_000)

    placeholders = (
        lisbon.get_by_role("paragraph")
        .filter(has_text="No longer offered after the refresh")
        .filter(visible=True)
    )
    expect(placeholders).to_have_count(1)
    expect(placeholders).to_contain_text(f"{first.day} {MONTHS[first.month - 1]} ·")
    lisbon.get_by_text("3 more no longer offered", exact=True).click()
    expect(placeholders).to_have_count(4)
