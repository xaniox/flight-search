"""Each kind of card shows the age of a stale price and nothing for a fresh one.

The cache is on for these tests. A first search fills it, then the outbound
fetches of one day are moved back two days, beyond the default
``stale_after`` of 24 hours; the second search reads them all. Which price is
stale, and the older-flight rule of a round trip, come from the view model
(``tests/test_web_stale_prices.py``); here each card follows its ``stale``
mark. The pill's words come from ``priceAge`` and ``cachedTime``
(``tests/js/price-age.test.js``).
"""

from __future__ import annotations

import re
from datetime import datetime
from time import monotonic, sleep
from typing import Literal
from urllib.parse import parse_qs, urlparse

import pytest
from attributes import attribute
from cache_db import age
from outbound_first_page import (
    BUTTONS,
    open_all_folds,
    outbound_cards,
    outbound_ids_in_order,
    return_cards,
    run_data,
    watch_states,
)
from playwright.sync_api import Locator, Page, expect
from test_browser_pair_combinations import choices, open_combinations

# A day and a clock time, as the cached time reads in the pill's title.
CACHED_TIME = re.compile(r"\b\d{1,2} [A-Z][a-z]{2} \d{2}:\d{2}\b")
# What a screen reader adds to the name of a stale price's control.
STALE_NAME = re.compile(rf"Price from 2 days ago, cached {CACHED_TIME.pattern}")


@pytest.fixture
def app_options(tmp_path):
    return {"cache_enabled": True, "cache_dir": tmp_path / "cache"}


def finished_search(page: Page, app_url: str, oneway: bool = False) -> dict:
    """Search from the form and return the result once the run has ended."""
    states = watch_states(page)
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    if oneway:
        page.get_by_text("One-way", exact=True).click(timeout=2500)
    seen = len(states)
    submit.click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)
    deadline = monotonic() + 15
    while monotonic() < deadline:
        if len(states) > seen:
            state = page.request.get(states[-1].url).json()
            if state["status"] != "running":
                assert state["status"] == "done", state
                return state["result"]
        sleep(0.05)
    raise AssertionError("search did not finish")


def visible(cards: Locator) -> list[Locator]:
    """The cards in page order, without those of a collapsed city group."""
    expect(cards.first).to_be_visible(timeout=2000)
    return [card for card in cards.all() if card.is_visible()]


def assert_marked(cards: list[Locator], stale: list[bool]) -> None:
    """Each card shows the age pill exactly where ``stale`` says."""
    for card, marked in zip(cards, stale, strict=True):
        pill = card.get_by_title(CACHED_TIME)
        expect(pill).to_have_count(1 if marked else 0)
        if marked:
            expect(pill).to_be_visible()
            expect(pill).to_have_text("2d ago")
            expect(pill).to_have_attribute(
                "aria-label", re.compile(rf"2 days ago, cached {CACHED_TIME.pattern}")
            )


def trip_stale(data: dict, card: Locator) -> bool:
    """Whether the combination a card of ``Complete pairs`` shows is stale."""
    link = card.get_by_role("link", name=BUTTONS["round"], exact=True)
    query = parse_qs(urlparse(attribute(link, "href")).query)
    entries = data["returns"][query["outbound"][0]]
    return next(e["stale"] for e in entries if e["id"] == query["return"][0])


def with_aged_start(page: Page, app_url: str, app_options: dict) -> dict:
    """Search twice with the first day's outbound fetches aged in between,
    and return the run data of the second search."""
    start = finished_search(page, app_url)["query"]["start"]
    age(app_options["cache_dir"], "direction = 'out' AND day = ?", (start,))
    finished_search(page, app_url)
    return run_data(page)


def test_round_trip_cards_show_the_age_of_a_stale_price(
    page: Page, app_url: str, app_options: dict
):
    data = with_aged_start(page, app_url, app_options)

    pairs = visible(page.locator("#pairs .trip"))
    stale = [trip_stale(data, card) for card in pairs]
    assert set(stale) == {True, False}
    # The heading holds the shown combination; the fold below lists them all.
    assert_marked([card.locator(".trip-heading") for card in pairs], stale)

    page.get_by_role("tab", name="Outbound first").click()
    expect(outbound_cards(page).first).to_be_visible(timeout=2000)
    open_all_folds(page)
    ids = outbound_ids_in_order(page)
    trips = [data["options"][option_id]["trip_stale"] for option_id in ids]
    assert set(trips) == {True, False}
    assert_marked(outbound_cards(page).all(), trips)

    # The returns of the first stale and of the first fresh outbound.
    for marked in (True, False):
        index = trips.index(marked)
        outbound_cards(page).nth(index).click()
        entries = data["returns"][ids[index]]
        expect(return_cards(page)).to_have_count(len(entries))
        assert_marked(return_cards(page).all(), [e["stale"] for e in entries])


# The combinations of a date pair form a matrix on a wide window and a list
# up to 820 px (tests/e2e/test_browser_pair_combinations.py).
@pytest.mark.parametrize(("width", "layout"), [(1280, "table"), (820, "list")])
def test_each_combination_of_a_date_pair_shows_the_age_of_its_stale_price(
    page: Page,
    app_url: str,
    app_options: dict,
    width: int,
    layout: Literal["table", "list"],
):
    page.set_viewport_size({"width": width, "height": 900})
    data = with_aged_start(page, app_url, app_options)

    stale = []
    for card in visible(page.locator("#pairs .trip")):
        if card.locator("details.combinations").count() == 0:
            continue
        if open_combinations(card).get_by_role(layout).count() == 0:
            continue
        for button in choices(card).all():
            # A click shows the combination in the card and its link.
            button.click()
            stale.append(trip_stale(data, card))
            assert_marked([button], stale[-1:])
            if stale[-1]:
                expect(button).to_have_accessible_name(STALE_NAME)
            else:
                expect(button).not_to_have_accessible_name(STALE_NAME)
        if set(stale) == {True, False}:
            break
    assert set(stale) == {True, False}


def test_a_oneway_card_shows_the_age_of_its_own_stale_flight(
    page: Page, app_url: str, app_options: dict
):
    def heading(card: Locator) -> str:
        return card.locator(".trip-heading strong").first.inner_text()

    finished_search(page, app_url, oneway=True)
    cards = page.locator("#results .trip")
    stale_day = heading(visible(cards)[0])
    day = datetime.strptime(stale_day, "%d %b %Y").date().isoformat()
    age(app_options["cache_dir"], "direction = 'out' AND day = ?", (day,))

    finished_search(page, app_url, oneway=True)

    shown = visible(cards)
    stale = [heading(card) == stale_day for card in shown]
    assert set(stale) == {True, False}
    assert_marked(shown, stale)
