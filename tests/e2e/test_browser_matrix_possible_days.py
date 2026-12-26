"""The price matrix leaves out the days no flight can take.

A column whose cells are all excluded by the chosen weekdays leaves the
matrix; the pages run over the days that are left, and the table is as wide as
its days. ``tests/js/matrix.test.js`` holds the rule. The E2E default searches
outbound on Fridays and returns on Sundays.
"""

from __future__ import annotations

from datetime import date, timedelta

from outbound_first_page import PHONE
from page_helpers import bounds
from playwright.sync_api import Locator, Page, Playwright, expect
from results_page import search

FRIDAY, SUNDAY = 4, 6


def column_days(matrix) -> list[date]:
    """The days of the columns of the matrix, read from their ``<time>``."""
    return [
        date.fromisoformat(day)
        for day in matrix.locator("thead time").evaluate_all(
            "nodes => nodes.map(node => node.getAttribute('datetime'))"
        )
    ]


def searched_days(page: Page, weekday: int) -> list[date]:
    """Every day of the searched range on ``weekday``."""
    start = date.fromisoformat(page.locator("#search [name=start]").input_value())
    end = date.fromisoformat(page.locator("#search [name=end]").input_value())
    days = (start + timedelta(days=offset) for offset in range((end - start).days + 1))
    return [day for day in days if day.weekday() == weekday]


def price_matrix(page: Page):
    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=2500)
    return matrix


def matrix_frame(page: Page) -> tuple[Locator, Locator]:
    """The section of the price matrix and the frame its table scrolls in;
    both are regions with the name of the heading."""
    regions = page.get_by_role("region", name="Price matrix", exact=True)
    expect(regions).to_have_count(2)
    return regions.first, regions.last


def test_both_views_of_the_matrix_show_only_the_possible_days(page: Page, app_url: str):
    """The overview has the departure weekdays in its columns, the date pairs
    the return weekdays. The days fit one page, so there is no next one."""
    search(page, app_url)
    matrix = price_matrix(page)
    more = page.get_by_role("button", name="Next", exact=True)

    assert column_days(matrix) == searched_days(page, FRIDAY)
    expect(more).to_be_disabled()

    page.get_by_role("button", name="Outbound × return", exact=True).click()
    expect(matrix.get_by_role("columnheader").first).to_have_text("Outbound / return")
    assert column_days(matrix) == searched_days(page, SUNDAY)
    expect(more).to_be_disabled()


def test_the_price_matrix_is_as_wide_as_its_days(page: Page, app_url: str):
    page.set_viewport_size({"width": 1280, "height": 900})
    search(page, app_url)
    matrix = price_matrix(page)
    section, frame = matrix_frame(page)

    table = bounds(matrix)
    scroll = bounds(frame)
    width = bounds(section)["width"]
    # Three Fridays and the destinations need far less than the section.
    assert table["width"] < width - 100, (table, width)
    assert scroll["width"] <= table["width"] + 2, (scroll, table)


def test_on_a_phone_the_price_matrix_scrolls_inside_and_the_page_keeps_its_width(
    playwright: Playwright, app_url: str
):
    """A price matrix wider than the phone scrolls sideways inside its frame;
    the page stays as wide as the window. A page that widens shows only in
    Safari, so the test runs in WebKit."""
    browser = playwright.webkit.launch()
    try:
        page = browser.new_page(viewport=PHONE)
        search(page, app_url)
        matrix = price_matrix(page)
        _, frame = matrix_frame(page)
        for view, corner in (
            ("Destinations × outbound", "Destination"),
            ("Outbound × return", "Outbound / return"),
        ):
            page.get_by_role("button", name=view, exact=True).click()
            expect(matrix.get_by_role("columnheader").first).to_have_text(corner)
            # The case needs a table wider than the window.
            assert bounds(matrix)["width"] > PHONE["width"], view
            box = bounds(frame)
            assert box["x"] + box["width"] <= PHONE["width"], (view, box)
            for element, scrolls in ((page.locator("html"), False), (frame, True)):
                shown, content = element.evaluate(
                    "element => [element.clientWidth, element.scrollWidth]"
                )
                assert (content > shown) == scrolls, (view, element, shown, content)
    finally:
        browser.close()
