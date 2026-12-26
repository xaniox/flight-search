"""New pairs of a deep search show in their city, and the folds stay as they are."""

from __future__ import annotations

from playwright.sync_api import Page, expect
from results_page import (
    COMPLETE_PAIRS,
    TWO_PER_CITY,
    city_group,
    city_groups,
    confirm_next,
    flight_cards,
    fold,
    search,
    show_one_card_per_city,
)


@TWO_PER_CITY
def test_a_deep_search_adds_cards_to_its_city_and_leaves_open_folds_open(
    page: Page, app_url: str
):
    """The fold ``n more`` of the searched city opens to show its new cards; a
    fold the user opened in another city stays open."""
    show_one_card_per_city(page)
    search(page, app_url)
    groups = city_groups(page, COMPLETE_PAIRS)
    rome = city_group(page, COMPLETE_PAIRS, "Rome")
    lisbon = city_group(page, COMPLETE_PAIRS, "Lisbon")
    expect(fold(rome)).to_have_count(1, timeout=2000)
    cities = groups.count()
    fold(rome).locator("summary").first.click()
    expect(flight_cards(rome)).to_have_count(2)
    # One card shows, the other one waits in the closed fold.
    expect(flight_cards(lisbon)).to_have_count(1)

    confirm_next(page, lisbon)

    expect(flight_cards(lisbon).nth(2)).to_be_visible(timeout=15_000)
    expect(fold(lisbon)).to_have_attribute("open", "")
    expect(fold(rome)).to_have_attribute("open", "")
    expect(flight_cards(rome)).to_have_count(2)
    expect(groups).to_have_count(cities)
