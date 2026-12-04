"""The price matrix leaves out the days no flight can take (design note P4,
LOG-REQUIREMENT-25, LOG-DECISION-94).

A column whose cells are all excluded by the chosen weekdays leaves the
matrix, in round trips and one-way searches and in both views of a round trip;
the pages run over the days that are left, and the table is as wide as its
days. The E2E default searches outbound on Fridays and returns on Sundays.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from playwright.sync_api import Page, Playwright, expect
from test_browser_search import search

FRIDAY, SUNDAY, MONDAY = 4, 6, 0


def column_days(matrix) -> list[date]:
    """The days of the columns of the matrix, read from their ``<time>``."""
    return [
        date.fromisoformat(day)
        for day in matrix.locator("thead time").evaluate_all(
            "nodes => nodes.map(node => node.getAttribute('datetime'))"
        )
    ]


def searched_days(page: Page, weekdays: set[int]) -> list[date]:
    """Every day of the searched range on one of ``weekdays``."""
    start = date.fromisoformat(page.locator("#search [name=start]").input_value())
    end = date.fromisoformat(page.locator("#search [name=end]").input_value())
    days = (start + timedelta(days=offset) for offset in range((end - start).days + 1))
    return [day for day in days if day.weekday() in weekdays]


def price_matrix(page: Page):
    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=2500)
    return matrix


def test_the_roundtrip_overview_shows_only_the_departure_weekdays(
    page: Page, app_url: str
):
    search(page, app_url)
    matrix = price_matrix(page)

    assert column_days(matrix) == searched_days(page, {FRIDAY})
    # The Fridays of the range fit one page.
    expect(page.get_by_role("button", name="Next", exact=True)).to_be_disabled()


def test_the_date_pairs_show_only_the_return_weekdays(page: Page, app_url: str):
    search(page, app_url)
    matrix = price_matrix(page)
    page.get_by_role("button", name="Outbound × return", exact=True).click()
    expect(matrix.get_by_role("columnheader").first).to_have_text(
        "Outbound / return", timeout=2500
    )

    assert column_days(matrix) == searched_days(page, {SUNDAY})
    expect(page.get_by_role("button", name="Next", exact=True)).to_be_disabled()


def test_the_oneway_matrix_shows_only_the_chosen_departure_weekdays(
    page: Page, app_url: str
):
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    page.get_by_text("One-way", exact=True).click()
    page.locator("summary", has_text="More search filters").click()
    for day in ("tue", "wed", "thu", "sat", "sun"):
        page.locator(f"[name=depart_days][value={day}]").uncheck()
    submit.click()
    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=5000)

    assert column_days(matrix) == searched_days(page, {MONDAY, FRIDAY})


def test_the_price_matrix_is_as_wide_as_its_days(page: Page, app_url: str):
    page.set_viewport_size({"width": 1280, "height": 900})
    search(page, app_url)
    matrix = price_matrix(page)
    section = page.locator("section.price-matrix")

    table = matrix.bounding_box()
    scroll = section.locator(".matrix-scroll").bounding_box()
    width = section.bounding_box()["width"]
    # Three Fridays and the destinations need far less than the section.
    assert table["width"] < width - 100, (table, width)
    assert scroll["width"] <= table["width"] + 2, (scroll, table)


PHONES = {"390": {"width": 390, "height": 844}, "402": {"width": 402, "height": 874}}
WIDTHS = """() => {
    const root = document.documentElement;
    const scroll = document.querySelector('.price-matrix .matrix-scroll');
    return {
        page: [root.clientWidth, root.scrollWidth],
        scroll: [scroll.clientWidth, scroll.scrollWidth],
        right: scroll.getBoundingClientRect().right,
        table: scroll.querySelector('table').getBoundingClientRect().width,
    };
}"""


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("phone", list(PHONES))
@pytest.mark.parametrize("trip", ["roundtrip", "oneway"])
def test_on_a_phone_the_price_matrix_scrolls_inside_and_the_page_keeps_its_width(
    playwright: Playwright, app_url: str, engine: str, phone: str, trip: str
):
    """LOG-REQUIREMENT-40: a price matrix wider than the phone scrolls
    sideways inside its frame; the page stays as wide as the window. The
    page widened only in WebKit (Safari), so this test launches WebKit
    itself next to Chromium and runs with the suite (LOG-REQUIREMENT-37)."""
    viewport = PHONES[phone]
    browser = getattr(playwright, engine).launch()
    try:
        page = browser.new_page(viewport=viewport)
        page.goto(app_url)
        submit = page.get_by_role("button", name="Search flights")
        expect(submit).to_be_enabled()
        if trip == "oneway":
            page.get_by_text("One-way", exact=True).click()
        submit.click()
        matrix = page.get_by_role("table", name="Price matrix")
        expect(matrix).to_be_visible(timeout=15_000)
        views = (
            [
                ("Destinations × outbound", "Destination"),
                ("Outbound × return", "Outbound / return"),
            ]
            if trip == "roundtrip"
            else [(None, "Destination")]
        )
        for view, corner in views:
            if view:
                page.get_by_role("button", name=view, exact=True).click()
            expect(matrix.get_by_role("columnheader").first).to_have_text(corner)
            widths = page.evaluate(WIDTHS)
            # The case needs a table wider than the window.
            assert widths["table"] > viewport["width"], (view, widths)
            assert widths["page"][1] <= widths["page"][0], (view, widths)
            assert widths["scroll"][1] > widths["scroll"][0], (view, widths)
            assert widths["right"] <= viewport["width"], (view, widths)
    finally:
        browser.close()
