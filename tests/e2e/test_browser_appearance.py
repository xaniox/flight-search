"""The page looks right at a glance: nothing sticks out, nothing is covered.

Four views and a refreshed city, each on a wide window in the dark theme and
on a phone in the light one. A test finds only coarse damage; colours, spacing and borders may
change freely. How the page looks as a whole, a person or an agent judges by
the pictures of the same run, see docs/development.md.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

import pytest
from fake_flights import use_provider
from outbound_first_page import DESKTOP, PHONE
from page_helpers import (
    attribute,
    filters_summary,
    open_app,
    open_filters,
    submit_button,
)
from playwright.sync_api import Page, ViewportSize, expect
from refresh_page import (
    changed_flights,
    refresh_all_button,
    refresh_notice,
    refresh_question,
    stale_mark,
    stale_search,
    start_button,
)
from results_page import (
    COMPLETE_PAIRS,
    ONE_PER_CITY,
    SEARCH_RESULTS,
    area,
    city_group,
    city_groups,
    combinations_list,
    flight_cards,
    open_combinations,
    search,
)


@pytest.fixture
def app_options(tmp_path):
    return {"cache_enabled": True, "cache_dir": tmp_path / "cache"}


def form_with_errors(page: Page, app_url: str) -> None:
    """The open search filters, with an error above them and one inside."""
    open_filters(page, app_url)
    page.get_by_label("Start", exact=True).fill("")
    page.get_by_label("Max. nights").fill("")
    expect(page.locator("#error-start")).to_be_visible()
    expect(page.locator("#error-max_nights")).to_be_visible()
    expect(filters_summary(page)).to_contain_text("1 error")


def roundtrip_results(page: Page, app_url: str) -> None:
    search(page, app_url)
    expect(page.get_by_role("table", name="Price matrix")).to_be_visible()
    expect(flight_cards(area(page, COMPLETE_PAIRS)).first).to_be_visible()


def oneway_matrix(page: Page, app_url: str) -> None:
    open_app(page, app_url)
    page.get_by_role("button", name="One-way", exact=True).click()
    submit_button(page).click()
    expect(page.get_by_role("table", name="Price matrix")).to_be_visible(timeout=15_000)
    expect(flight_cards(area(page, SEARCH_RESULTS)).first).to_be_visible()


def open_combination_lists(page: Page, app_url: str) -> None:
    """The card of every city with all combinations of its date pair."""
    search(page, app_url)
    groups = city_groups(page, COMPLETE_PAIRS)
    expect(groups.first).to_be_visible()
    for group in groups.all():
        card = flight_cards(group).first
        open_combinations(card)
        expect(combinations_list(card).get_by_role("button").first).to_be_visible()


# What is damaged, as readable lines. An area that scrolls in itself may hold
# more than it shows: its texts need not fit the boxes around it, and its
# buttons may be scrolled away.
DAMAGE = """() => {
    const found = [];
    const shown = (node) => node.checkVisibility({ visibilityProperty: true });
    const scrolls = (node) =>
        ['auto', 'scroll'].includes(getComputedStyle(node).overflowX)
        && node.scrollWidth > node.clientWidth;
    const around = function* (node) {
        for (; node && node !== document.body; node = node.parentElement)
            yield node;
    };
    // A field, card or cell: what draws a border, and every table cell.
    const isBox = (node) =>
        node.matches('td, th')
        || ['Top', 'Right', 'Bottom', 'Left'].some(
            (side) => parseFloat(getComputedStyle(node)[`border${side}Width`]) > 0);

    const root = document.documentElement;
    if (root.scrollWidth > root.clientWidth)
        found.push(`the page scrolls sideways by ${root.scrollWidth - root.clientWidth} px`);

    const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (texts.nextNode()) {
        const text = texts.currentNode;
        const parent = text.parentElement;
        // An element of 1 px speaks to screen readers only.
        if (!text.data.trim() || !shown(parent) || parent.offsetWidth === 1) continue;
        const range = document.createRange();
        range.selectNodeContents(text);
        const lines = [...range.getClientRects()].filter((line) => line.width > 0);
        for (const box of around(parent)) {
            if (scrolls(box)) break;
            if (!isBox(box)) continue;
            const outer = box.getBoundingClientRect();
            // 2 px of slack: glyph boxes are a little higher than their line.
            if (lines.some((line) =>
                line.left < outer.left - 2 || line.right > outer.right + 2
                || line.top < outer.top - 2 || line.bottom > outer.bottom + 2)) {
                found.push(`text sticks out of its ${box.localName}: ${text.data.trim()}`);
                break;
            }
        }
    }

    for (const button of document.querySelectorAll('button, summary, a')) {
        if (!shown(button) || [...around(button)].some(scrolls)) continue;
        button.scrollIntoView({ block: 'center', inline: 'nearest' });
        const box = button.getBoundingClientRect();
        for (const part of [0.25, 0.5, 0.75]) {
            const hit = document.elementFromPoint(
                box.left + box.width * part, box.top + box.height / 2);
            if (button.contains(hit)) continue;
            found.push(`something covers the button: ${
                button.ariaLabel || button.textContent.trim()}`);
            break;
        }
    }
    window.scrollTo(0, 0);
    return found;
}"""


WINDOWS = pytest.mark.parametrize(
    ("viewport", "light"),
    [
        pytest.param(DESKTOP, False, id="desktop-dark"),
        pytest.param(PHONE, True, id="phone-light"),
    ],
)


@ONE_PER_CITY
@WINDOWS
@pytest.mark.parametrize(
    "show", [form_with_errors, roundtrip_results, oneway_matrix, open_combination_lists]
)
def test_nothing_sticks_out_or_is_covered(
    page: Page,
    app_url: str,
    show: Callable[[Page, str], None],
    viewport: ViewportSize,
    light: bool,
):
    page.set_viewport_size(viewport)
    show(page, app_url)
    if light:
        page.get_by_role("switch", name="Light mode").click()

    assert page.evaluate(DAMAGE) == []


@WINDOWS
@pytest.mark.parametrize("app_url", [{"max_requests": 1}], indirect=True)
def test_a_refresh_neither_sticks_out_nor_covers_anything(
    page: Page,
    app_url: str,
    app_options,
    flight_gates,
    monkeypatch,
    viewport: ViewportSize,
    light: bool,
):
    """One-way, whose placeholder is the longest: it names the flight too. The
    notice above the results warns of the requests, which is its longest text."""
    page.set_viewport_size(viewport)
    stale_search(page, app_url, app_options["cache_dir"], oneway=True)
    if light:
        page.get_by_role("switch", name="Light mode").click()
    lisbon = city_group(page, SEARCH_RESULTS, "Lisbon")
    label = attribute(flight_cards(lisbon).first, "aria-label")
    gone = datetime.strptime(label, "%d %b %Y").date()
    use_provider(monkeypatch, changed_flights({gone}, flight_gates, []))

    stale_mark(lisbon).click()
    start = start_button(refresh_question(page, "Lisbon"))
    expect(start).to_be_enabled()
    expect(refresh_all_button(page)).to_contain_text("Refresh anyway")
    assert page.evaluate(DAMAGE) == []

    start.click()
    placeholder = lisbon.get_by_text("No longer offered after the refresh")
    expect(placeholder.first).to_be_visible(timeout=15_000)
    expect(flight_cards(lisbon).first).to_contain_text("was")
    refresh_notice(page, "Lisbon").get_by_role("button", name="Close").click()
    assert page.evaluate(DAMAGE) == []
