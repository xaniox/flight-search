"""Folds of the result area keep their state per city (LOG-DECISION-65).

When a city's deep search confirms more pairs, its ``n more`` fold opens; a
fold the user opened in another city stays open instead of closing with a full
re-render.
"""

from __future__ import annotations

from playwright.sync_api import Page, expect
from test_browser_search import (
    TWO_PER_CITY,
    city_group,
    confirm_next,
    search,
    show_one_card_per_city,
)


@TWO_PER_CITY
def test_loading_more_keeps_the_open_fold_of_another_city_open(
    page: Page, app_url: str
):
    # One card per date pair (design note P4): each city's second date pair
    # waits in its fold.
    show_one_card_per_city(page)
    search(page, app_url)
    rome = city_group(page, "#pairs", "Rome")
    lisbon = city_group(page, "#pairs", "Lisbon")
    rome_fold = rome.locator("details.more")
    expect(rome_fold).to_have_count(1, timeout=2000)
    rome_fold.locator(":scope > summary").click()
    expect(rome_fold).to_have_attribute("open", "")
    lisbon_cards = lisbon.locator(".trip").count()

    confirm_next(page, lisbon)
    expect(lisbon.locator(".trip")).not_to_have_count(lisbon_cards, timeout=15_000)
    expect(lisbon.locator("details.more")).to_have_attribute("open", "", timeout=2000)

    expect(rome_fold).to_have_attribute("open", "", timeout=2000)
