"""The picker as a combobox: what needs a real browser, which is focus, keys,
scrolling and layout. ``tests/js/picker-core.test.js`` holds its rules."""

from __future__ import annotations

import re

import pytest
from page_helpers import attribute, bounds, open_app, open_filters
from picker_controls import (
    chips,
    combobox,
    field,
    listbox,
    option,
    options,
)
from playwright.sync_api import Locator, Page, expect

# The combobox pattern (WAI-ARIA APG).


def test_combobox_opens_its_list_and_marks_options_without_moving_focus(
    page: Page, app_url: str
):
    """A click opens the list of groups, and the arrow keys mark its options
    for a screen reader while the focus stays in the search field."""
    open_app(page, app_url)
    box = combobox(page, "Destinations")
    expect(box).to_have_attribute("aria-expanded", "false", timeout=5000)
    expect(box).to_have_attribute("aria-autocomplete", "list")

    box.click()

    expect(box).to_have_attribute("aria-expanded", "true")
    expect(listbox(page, "Destinations")).to_be_visible()
    expect(listbox(page, "Destinations")).to_have_attribute(
        "aria-multiselectable", "true"
    )
    for heading in ("Regions", "Countries", "Airports"):
        expect(
            listbox(page, "Destinations").get_by_text(heading, exact=True)
        ).to_be_visible()
    europe = option(page, "Destinations", "Europe and neighbouring countries")
    expect(europe).to_have_attribute("aria-selected", "true")

    # Focus marks no option, the first ArrowDown the first one.
    box.press("ArrowDown")
    first = options(page, "Destinations").first
    expect(box).to_have_attribute("aria-activedescendant", first.get_attribute("id"))
    box.press("ArrowDown")
    second = options(page, "Destinations").nth(1)
    expect(box).to_have_attribute("aria-activedescendant", second.get_attribute("id"))
    expect(box).to_be_focused()


# Choosing by keyboard and by pointer.


def test_enter_chooses_the_typed_match_clears_the_text_and_keeps_the_list_open(
    page: Page, app_url: str
):
    open_app(page, app_url)
    box = combobox(page, "Destinations")
    box.click(timeout=5000)

    box.fill("LIS")
    box.press("Enter")

    expect(box).to_have_value("")
    expect(box).to_be_focused()
    expect(chips(page, "Destinations")).to_have_text(
        ["Europe and neighbouring countries", "LIS"]
    )
    expect(listbox(page, "Destinations")).to_be_visible()
    expect(option(page, "Destinations", "LIS")).to_have_attribute(
        "aria-selected", "true"
    )


def test_clicking_an_option_chooses_it_clears_the_text_and_keeps_focus(
    page: Page, app_url: str
):
    open_app(page, app_url)
    box = combobox(page, "Origins")
    box.click(timeout=5000)
    box.fill("bcn")

    option(page, "Origins", "BCN").click()

    expect(box).to_have_value("")
    expect(box).to_be_focused()
    expect(listbox(page, "Origins")).to_be_visible()
    expect(chips(page, "Origins")).to_have_text(["FRA", "BCN"])


def test_backspace_marks_the_last_chip_and_says_so_before_it_removes_it(
    page: Page, app_url: str
):
    open_app(page, app_url)
    box = combobox(page, "Origins")
    chip = chips(page, "Origins").first
    expect(chip).to_have_text("FRA")
    assert not shows_an_outline(chip)

    box.press("Backspace")

    expect(page.get_by_text(re.compile("^FRA marked"))).to_be_attached()
    expect(chips(page, "Origins")).to_have_text(["FRA"])
    assert shows_an_outline(chip)

    box.press("Backspace")

    expect(chips(page, "Origins")).to_have_count(0)


# Escape, Tab and the pointer close the list.


def test_a_click_on_a_chip_keeps_the_list_open_and_the_focus_in_the_search(
    page: Page, app_url: str
):
    # Only the chip's × acts; the chip itself does not
    # close the list.
    open_app(page, app_url)
    box = combobox(page, "Destinations")
    box.click(timeout=5000)
    expect(listbox(page, "Destinations")).to_be_visible()
    chip = field(page, "Destinations").get_by_text(
        "Europe and neighbouring countries", exact=True
    )

    chip.click()

    expect(listbox(page, "Destinations")).to_be_visible()
    expect(box).to_be_focused()
    expect(chips(page, "Destinations")).to_have_text(
        ["Europe and neighbouring countries"]
    )


def test_escape_clears_the_search_text_first_and_closes_the_list_second(
    page: Page, app_url: str
):
    open_app(page, app_url)
    box = combobox(page, "Destinations")
    box.click(timeout=5000)
    box.fill("ital")

    box.press("Escape")
    expect(box).to_have_value("")
    expect(listbox(page, "Destinations")).to_be_visible()

    box.press("Escape")
    expect(listbox(page, "Destinations")).to_be_hidden()
    expect(box).to_have_attribute("aria-expanded", "false")
    expect(box).to_be_focused()
    expect(chips(page, "Destinations")).to_have_text(
        ["Europe and neighbouring countries"]
    )


@pytest.mark.parametrize("leave", ["Tab", "outside click"])
def test_leaving_the_field_closes_the_list(page: Page, app_url: str, leave: str):
    page.set_viewport_size({"width": 1000, "height": 750})
    open_app(page, app_url)
    box = combobox(page, "Origins")
    box.click(timeout=5000)
    expect(listbox(page, "Origins")).to_be_visible()

    if leave == "Tab":
        box.press("Tab")
        expect(combobox(page, "Destinations")).to_be_focused()
    else:
        page.get_by_role("heading", name="Flight search", exact=True).click()

    expect(listbox(page, "Origins")).to_be_hidden()
    expect(box).to_have_attribute("aria-expanded", "false")
    expect(chips(page, "Origins")).to_have_text(["FRA"])


# Many options: a growing window instead of Show more.


def test_a_long_list_shows_50_rows_and_grows_while_scrolling(page: Page, app_url: str):
    open_app(page, app_url)
    box = combobox(page, "Airlines")
    box.click(timeout=5000)
    rows = options(page, "Airlines")
    expect(rows).to_have_count(50)

    rows.last.scroll_into_view_if_needed()

    expect(rows).to_have_count(100)


def test_end_shows_the_last_option_and_scrolls_it_into_view(page: Page, app_url: str):
    open_app(page, app_url)
    box = combobox(page, "Airlines")
    box.click(timeout=5000)
    expect(options(page, "Airlines")).to_have_count(50)

    box.press("End")

    last = options(page, "Airlines").last
    expect(box).to_have_attribute("aria-activedescendant", last.get_attribute("id"))
    expect(last).to_be_in_viewport()
    assert options(page, "Airlines").count() > 100
    box.press("Home")
    first = options(page, "Airlines").first
    expect(box).to_have_attribute("aria-activedescendant", first.get_attribute("id"))
    expect(first).to_be_in_viewport()


# A contrast theme.


def shows_an_outline(element: Locator) -> bool:
    return element.evaluate(
        """el => {
            const style = getComputedStyle(el);
            return style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) > 0;
        }"""
    )


def shows_a_tick(box: Locator) -> bool:
    """Whether a check box shows its tick in a colour other than the box's."""
    return box.evaluate(
        """el => {
            const tick = getComputedStyle(el, '::before');
            return tick.transform !== 'matrix(0, 0, 0, 0, 0, 0)'
                && tick.backgroundColor !== getComputedStyle(el).backgroundColor;
        }"""
    )


def test_forced_colors_keep_focus_the_active_row_and_ticks_visible(
    page: Page, app_url: str
):
    """A contrast theme drops box shadows and forces backgrounds and borders.
    The focused field, the active row and what is ticked still stand out."""
    page.emulate_media(forced_colors="active")
    open_filters(page, app_url)
    codeshares = page.get_by_role("checkbox", name="Allow codeshares")
    assert not shows_a_tick(codeshares)
    codeshares.check()
    assert shows_a_tick(codeshares)

    box = combobox(page, "Destinations")
    destination_field = field(page, "Destinations")
    assert not shows_an_outline(destination_field)
    box.focus()
    expect(box).to_be_focused()
    assert shows_an_outline(destination_field) or shows_an_outline(box)

    box.press("ArrowDown")
    box.press("ArrowDown")
    chosen, active = (options(page, "Destinations").nth(index) for index in (0, 1))
    expect(box).to_have_attribute("aria-activedescendant", attribute(active, "id"))
    assert shows_an_outline(active)
    assert not shows_an_outline(chosen)

    expect(chosen).to_have_attribute("aria-selected", "true")
    expect(active).to_have_attribute("aria-selected", "false")
    # The box is the first element of a row that is hidden from a screen reader.
    chosen_box, other_box = (
        row.locator('[aria-hidden="true"]').first for row in (chosen, active)
    )
    assert shows_a_tick(chosen_box)
    assert not shows_a_tick(other_box)


# Phone width.


@pytest.mark.parametrize("app_url", [{"origins": ("MUC",)}], indirect=True)
def test_a_picker_with_one_chip_stays_on_one_line_at_phone_width(
    page: Page, app_url: str
):
    page.set_viewport_size({"width": 390, "height": 844})
    open_app(page, app_url)
    expect(chips(page, "Origins")).to_have_text(["MUC"])

    origins = bounds(field(page, "Origins"))
    start = bounds(page.get_by_label("Start", exact=True))
    assert abs(origins["height"] - start["height"]) <= 2, (origins, start)
    chip = bounds(chips(page, "Origins").first)
    search = bounds(combobox(page, "Origins"))
    chip_middle = chip["y"] + chip["height"] / 2
    search_middle = search["y"] + search["height"] / 2
    assert abs(chip_middle - search_middle) <= 2, (chip, search)


# The search field beside the chips.


def test_a_long_chip_leaves_no_empty_line_below_it(page: Page, app_url: str):
    page.set_viewport_size({"width": 1280, "height": 844})
    open_app(page, app_url)
    chip = chips(page, "Destinations")
    expect(chip).to_have_text(["Europe and neighbouring countries"])

    chip_box = bounds(chip.first)
    search = bounds(combobox(page, "Destinations"))
    chip_bottom = chip_box["y"] + chip_box["height"]
    search_bottom = search["y"] + search["height"]
    assert search_bottom <= chip_bottom + 2, (chip_box, search)
