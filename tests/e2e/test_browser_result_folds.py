"""Folds of the result area keep their state per city (LOG-DECISION-65).

When a city loads more, its ``n weitere`` fold opens; a fold the user opened in
another city stays open instead of closing with a full re-render.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

ONE_PER_CITY = pytest.mark.parametrize("app_url", [{"per_city": 1}], indirect=True)


def search(page: Page, app_url: str) -> None:
    page.goto(app_url)
    submit = page.get_by_role("button", name="Flüge suchen")
    expect(submit).to_be_enabled()
    submit.click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)


def city_group(page: Page, panel: str, city: str):
    return page.locator(f"{panel} .city-group").filter(
        has=page.locator(".city-head strong", has_text=city)
    )


@ONE_PER_CITY
def test_loading_more_keeps_the_open_fold_of_another_city_open(
    page: Page, app_url: str
):
    search(page, app_url)
    rome = city_group(page, "#pairs", "Rome")
    lisbon = city_group(page, "#pairs", "Lisbon")
    rome_fold = rome.locator("details.more")
    expect(rome_fold).to_have_count(1, timeout=2000)
    expect(lisbon.locator("button.more-btn")).to_have_count(1, timeout=2000)
    rome_fold.locator(":scope > summary").click()
    expect(rome_fold).to_have_attribute("open", "")
    lisbon_cards = lisbon.locator(".trip").count()

    lisbon.locator("button.more-btn").click()
    expect(lisbon.locator(".trip")).not_to_have_count(lisbon_cards, timeout=15_000)

    expect(lisbon.locator("details.more")).to_have_attribute("open", "", timeout=2000)
    expect(rome_fold).to_have_attribute("open", "", timeout=2000)
