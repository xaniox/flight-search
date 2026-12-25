"""Each kind of card shows the age of a stale price and nothing for a fresh one.

The cache is on for these tests. A first search fills it, then the outbound
fetches of one day are moved back two days, beyond the default
``stale_after`` of 24 hours; the second search reads them all. Which price is
stale, and the older-flight rule of a round trip, come from the view model
(``tests/integration/test_cache.py``); here each card follows its ``stale``
mark. The pill's words come from ``priceAge`` and ``cachedTime``
(``tests/js/format.test.js``).
"""

from __future__ import annotations

import re
from datetime import datetime

import pytest
from cache_db import age
from outbound_first_page import (
    open_all_folds,
    outbound_cards,
    outbound_ids_in_order,
    return_cards,
)
from page_helpers import attribute, open_app, submit_button
from playwright.sync_api import Locator, Page, expect
from results_page import (
    COMPLETE_PAIRS,
    SEARCH_RESULTS,
    area,
    choices,
    combinations_list,
    flight_cards,
    last_result,
    open_combinations,
    run_data,
    shown_pair,
)

# A day and a clock time, as the cached time reads in the pill's title.
CACHED_TIME = re.compile(r"\b\d{1,2} [A-Z][a-z]{2} \d{2}:\d{2}\b")
# What a screen reader adds to the name of a stale price's control.
STALE_NAME = re.compile(rf"Price from 2 days ago, cached {CACHED_TIME.pattern}")
# The name of the age of a card, which is the button that refreshes it.
REFRESH_NAME = re.compile(rf"^{STALE_NAME.pattern}, may have changed, refresh$")


@pytest.fixture
def app_options(tmp_path):
    return {"cache_enabled": True, "cache_dir": tmp_path / "cache"}


def finished_search(page: Page, app_url: str, oneway: bool = False) -> None:
    """Load the app, search and wait for the end of the run: the results of a
    freshly loaded page show only then."""
    open_app(page, app_url)
    if oneway:
        page.get_by_role("button", name="One-way").click()
    submit_button(page).click()
    expect(area(page, SEARCH_RESULTS)).to_be_visible(timeout=15_000)


def shown_cards(cards: Locator) -> list[Locator]:
    """The shown cards in page order."""
    expect(cards.first).to_be_visible(timeout=2000)
    return cards.all()


def with_marks(rows: Locator) -> list[Locator]:
    """Each shown row of ``Outbound first`` with the age beside it: the row is a
    button, which cannot hold another one."""
    return [row.locator("..") for row in rows.all()]


def assert_marked(
    cards: list[Locator], stale: list[bool], *, refreshable: bool = True
) -> None:
    """Each card shows the age pill exactly where ``stale`` says, as a button
    or, in a combination of a date pair, as text."""
    for card, marked in zip(cards, stale, strict=True):
        # Without the pills in the closed list of a pair's combinations.
        pill = card.get_by_title(CACHED_TIME).filter(visible=True)
        if refreshable:
            pill = pill.or_(card.get_by_role("button", name=REFRESH_NAME))
        expect(pill).to_have_count(1 if marked else 0)
        if marked:
            expect(pill).to_have_text("2d ago")
            if refreshable:
                expect(pill).to_have_role("button")
                expect(pill).to_have_accessible_name(REFRESH_NAME)
            else:
                expect(pill).to_have_attribute(
                    "aria-label",
                    re.compile(rf"2 days ago, cached {CACHED_TIME.pattern}"),
                )


def trip_stale(data: dict, card: Locator) -> bool:
    """Whether the combination a card of ``Complete pairs`` shows is stale."""
    outbound, back = shown_pair(card)
    return next(e["stale"] for e in data["returns"][outbound] if e["id"] == back)


def with_aged_start(page: Page, app_url: str, app_options: dict) -> dict:
    """Search twice with the first day's outbound fetches aged in between,
    and return the run data of the second search."""
    finished_search(page, app_url)
    start = last_result(page)[1]["query"]["start"]
    age(app_options["cache_dir"], direction="out", day=start)
    finished_search(page, app_url)
    return run_data(page)


def test_round_trip_cards_show_the_age_of_a_stale_price(
    page: Page, app_url: str, app_options: dict
):
    data = with_aged_start(page, app_url, app_options)

    pairs = shown_cards(flight_cards(area(page, COMPLETE_PAIRS)))
    stale = [trip_stale(data, card) for card in pairs]
    assert set(stale) == {True, False}
    assert_marked(pairs, stale)

    page.get_by_role("tab", name="Outbound first").click()
    expect(outbound_cards(page).first).to_be_visible(timeout=2000)
    open_all_folds(page)
    ids = outbound_ids_in_order(page)
    trips = [data["options"][option_id]["trip_stale"] for option_id in ids]
    assert set(trips) == {True, False}
    assert_marked(with_marks(outbound_cards(page)), trips)

    # The returns of the first stale and of the first fresh outbound.
    for marked in (True, False):
        index = trips.index(marked)
        outbound_cards(page).nth(index).click()
        entries = data["returns"][ids[index]]
        expect(return_cards(page)).to_have_count(len(entries))
        assert_marked(with_marks(return_cards(page)), [e["stale"] for e in entries])


def test_each_combination_of_a_date_pair_shows_the_age_of_its_stale_price(
    page: Page, app_url: str, app_options: dict
):
    data = with_aged_start(page, app_url, app_options)

    stale = []
    for card in shown_cards(flight_cards(area(page, COMPLETE_PAIRS))):
        if combinations_list(card).count() == 0:
            continue
        open_combinations(card)
        for button in choices(card).all():
            # A click shows the combination in the card and its link.
            button.click()
            stale.append(trip_stale(data, card))
            assert_marked([button], stale[-1:], refreshable=False)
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
    finished_search(page, app_url, oneway=True)
    cards = flight_cards(area(page, SEARCH_RESULTS))
    # A one-way card is named by its day.
    stale_day = attribute(shown_cards(cards)[0], "aria-label")
    day = datetime.strptime(stale_day, "%d %b %Y").date().isoformat()
    age(app_options["cache_dir"], direction="out", day=day)

    finished_search(page, app_url, oneway=True)

    shown = shown_cards(cards)
    stale = [attribute(card, "aria-label") == stale_day for card in shown]
    assert set(stale) == {True, False}
    assert_marked(shown, stale)
