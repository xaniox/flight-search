"""The refresh of stale prices, from the mark of a city or a card or the notice
above the results to the new prices.

What a refresh asks and changes is in ``tests/integration/test_refresh.py``;
its texts and the life of its job in the browser are in
``tests/js/refresh-marks.test.js`` and ``tests/js/store.test.js``.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest
from fake_flights import use_provider
from outbound_first_page import PHONE
from page_helpers import attribute, watch_search_requests
from playwright.sync_api import Page, expect
from refresh_page import (
    DISCOUNT,
    age_marks,
    changed_flights,
    refresh_all_button,
    refresh_hint,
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
    city_groups,
    combinations_list,
    deep_button,
    flight_cards,
    money,
    open_combinations,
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


@TWO_PER_CITY
def test_a_card_is_refreshed_from_its_age_mark_and_keeps_its_combination(
    page: Page, app_url: str, app_options, flight_gates, monkeypatch
):
    """Pointing at the mark names the cost, so a click starts without a question."""
    stale_search(page, app_url, app_options["cache_dir"])
    lisbon = city_group(page, COMPLETE_PAIRS, "Lisbon")
    expect(flight_cards(lisbon)).to_have_count(2)
    # Named by their dates, as new prices may change their order.
    card, other = (
        lisbon.get_by_role("article", name=attribute(each, "aria-label"), exact=True)
        for each in flight_cards(lisbon).all()
    )
    price = card.get_by_test_id("price").first
    cheapest = money(price.inner_text())
    open_combinations(card)
    combinations_list(card).locator("button:not([aria-current=true])").first.click()
    expect(price).not_to_have_text(f"€{cheapest:.0f}")
    chosen, chosen_price = shown_pair(card), money(price.inner_text())
    asked: list[date] = []
    use_provider(monkeypatch, changed_flights((), flight_gates, asked))

    mark = age_marks(card)
    hint = refresh_hint(page, "Click to refresh", 2)
    expect(mark).to_have_accessible_name(
        re.compile(r"^Price from 2 days ago, cached .*, refresh$")
    )
    expect(hint).not_to_be_visible()
    mark.hover()
    expect(hint).to_be_visible()
    expect(mark).to_have_accessible_description(re.compile("^Cached .* 2 requests"))
    assert asked == []

    fetch = flight_gates.block_next("LIS")
    mark.click()
    assert fetch.entered.wait(5), "the refresh did not reach its flight fetch"
    notice = refresh_notice(page, "Lisbon")
    expect(notice).to_contain_text("Lisbon · Refresh · request 1 of 2")
    expect(mark).to_contain_text("Refreshing")
    for held in (mark, age_marks(other), stale_mark(lisbon)):
        expect(held).to_be_disabled()
    fetch.release.set()

    expect(notice).to_contain_text(
        "Lisbon · Refresh: 1 price · 1 cheaper", timeout=15_000
    )
    expect(card).to_contain_text(
        re.compile(
            rf"was\s*€{chosen_price:.0f}\s*↓\s*€{DISCOUNT}\s*"
            rf"€{chosen_price - DISCOUNT:.0f}(?!\d)"
        )
    )
    assert shown_pair(card) == chosen
    expect(mark).to_have_count(0)
    expect(age_marks(other)).to_be_enabled()


@pytest.mark.browser_context_args(viewport=PHONE, has_touch=True, is_mobile=True)
@pytest.mark.parametrize(
    ("oneway", "requests", "prefix"),
    [(True, 1, ""), (False, 2, "from ")],
    ids=["oneway-card", "flight-out"],
)
@ONE_PER_CITY
def test_the_first_tap_on_an_age_mark_names_the_cost_and_the_second_refreshes(
    page: Page,
    app_url: str,
    app_options,
    flight_gates,
    monkeypatch,
    oneway,
    requests,
    prefix,
):
    """A finger cannot point at the mark first."""
    stale_search(page, app_url, app_options["cache_dir"], oneway=oneway)
    if not oneway:
        page.get_by_role("tab", name="Outbound first").click()
    lisbon = city_group(page, SEARCH_RESULTS if oneway else OUTBOUND_FLIGHTS, "Lisbon")
    asked: list[date] = []
    use_provider(monkeypatch, changed_flights((), flight_gates, asked))
    sent = watch_search_requests(page)
    mark = age_marks(lisbon).first

    mark.tap()
    expect(
        refresh_hint(page, "Tap the mark again to refresh", requests)
    ).to_be_visible()
    assert [request.url for request in sent if request.method == "POST"] == []

    mark.tap()
    expect(refresh_notice(page, "Lisbon")).to_contain_text(
        "Lisbon · Refresh: 1 price · 1 cheaper", timeout=15_000
    )
    assert len(asked) == requests
    expect(lisbon).to_contain_text(
        re.compile(rf"was\s*€\d+\s*↓\s*€{DISCOUNT}\s*{prefix}€\d+")
    )


@pytest.mark.parametrize("app_url", [{"per_city": 1, "max_requests": 1}], indirect=True)
def test_all_cities_are_refreshed_from_the_notice_that_warns_of_the_cost(
    page: Page, app_url: str, app_options, flight_gates, monkeypatch
):
    """The button names the cost, so a click starts without a question."""
    stale_search(page, app_url, app_options["cache_dir"])
    marks = stale_mark(city_groups(page, COMPLETE_PAIRS))
    # Barcelona, Lisbon, Palma and Rome.
    expect(marks).to_have_count(4)
    count = sum(int(re.findall(r"\d+", mark.inner_text())[0]) for mark in marks.all())
    asked: list[date] = []
    use_provider(monkeypatch, changed_flights((), flight_gates, asked))

    notice = page.get_by_text(
        re.compile(
            rf"^\s*{count} prices in \w+, \w+, \w+ and 1 more are older than 24 hours\."
        )
    )
    expect(notice).to_be_visible()
    start = refresh_all_button(page)
    expect(start).to_have_accessible_name(re.compile(r"^Refresh anyway · ≈ \d+$"))
    [requests] = map(int, re.findall(r"\d+", start.inner_text()))
    warning = page.get_by_text(
        f"≈ {requests} requests, more than max requests (1). Google may throttle you."
    )
    expect(warning).to_be_visible()
    assert asked == []

    fetch = flight_gates.block_next("LIS")
    start.click()
    assert fetch.entered.wait(5), "the refresh did not reach its flight fetch"
    progress = refresh_notice(page, "All cities")
    expect(progress).to_contain_text(
        re.compile(rf"All cities · Refresh · request \d+ of {requests}(?!\d)")
    )
    expect(progress.get_by_role("button", name="Cancel")).to_be_visible()
    expect(start).to_be_disabled()
    for mark in marks.all():
        expect(mark).to_be_disabled()
    fetch.release.set()

    expect(progress).to_contain_text(
        f"All cities · Refresh: {count} prices in 4 cities · {count} cheaper",
        timeout=15_000,
    )
    assert len(asked) == requests
    for offer in (notice, warning, start, marks):
        expect(offer).to_have_count(0)

    head = page.get_by_role("heading", name="Search results")
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    expect(head).not_to_be_in_viewport()
    progress.get_by_role("button", name="show").click()
    expect(head).to_be_in_viewport()
