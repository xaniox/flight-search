"""The picker as a combobox in the search form, in the price matrix and as a
component of its own (design note P1, LOG-DECISION-32)."""

from __future__ import annotations

import re

import pytest
from fake_flights import fake_detail_results
from picker_controls import (
    chip_remove,
    chips,
    combobox,
    field,
    listbox,
    option,
    options,
)
from playwright.sync_api import Page, expect
from test_browser_oneway_matrix import token

from flight_search import fli_api


def open_form(page: Page, url: str) -> None:
    page.goto(url)
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()


# The combobox pattern (WAI-ARIA APG, LOG-DECISION-32).


def test_combobox_opens_its_list_and_marks_options_without_moving_focus(
    page: Page, app_url: str
):
    open_form(page, app_url)
    box = combobox(page, "Destinations")
    expect(box).to_have_attribute("aria-expanded", "false", timeout=5000)
    expect(box).to_have_attribute("aria-autocomplete", "list")

    box.click()

    expect(box).to_have_attribute("aria-expanded", "true")
    expect(listbox(page, "Destinations")).to_be_visible()
    expect(listbox(page, "Destinations")).to_have_attribute(
        "aria-multiselectable", "true"
    )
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


def test_empty_search_lists_groups_and_typing_lists_ranked_matches_with_their_kind(
    page: Page, app_url: str
):
    open_form(page, app_url)
    box = combobox(page, "Destinations")
    box.click(timeout=5000)
    groups = listbox(page, "Destinations")
    for heading in ("Regions", "Countries", "Airports"):
        expect(groups.get_by_text(heading, exact=True)).to_be_visible()
    # The whole group is there to scroll, without Show more (LOG-DECISION-32).
    expect(options(page, "Destinations")).to_have_count(12)
    expect(page.get_by_role("button", name="Show more")).to_have_count(0)

    box.fill("lis")

    expect(groups.get_by_text("Airports", exact=True)).to_have_count(0)
    first = options(page, "Destinations").first
    expect(first).to_have_accessible_name(re.compile(r"^LIS\b"))
    # Each row names its kind in the singular.
    expect(first).to_contain_text("Airport")
    expect(first).not_to_contain_text("Airports")
    expect(first.locator("mark").first).to_have_text(re.compile("^lis$", re.IGNORECASE))
    box.fill("ital")
    italy = option(page, "Destinations", re.compile(r"^Italy"))
    expect(italy).to_contain_text("Country")
    expect(italy).not_to_contain_text("Countries")
    box.fill("europe")
    europe = option(page, "Destinations", "Europe and neighbouring countries")
    expect(europe).to_contain_text("Region")
    expect(europe).not_to_contain_text("Regions")

    box.fill("no matching choice")
    expect(options(page, "Destinations")).to_have_count(0)
    expect(groups).to_contain_text("No suggestions")


def test_option_label_is_shown_as_text_not_as_markup(page: Page, app_url: str):
    page.goto(app_url)
    mount_fixture(page, [{"value": "C", "label": "<b>Gamma</b> & Co"}], [])
    box = combobox(page, "Fixture")
    box.click(timeout=5000)
    gamma = option(page, "Fixture", "<b>Gamma</b> & Co")
    expect(gamma).to_be_visible()
    box.fill("gam")
    expect(gamma.locator("mark")).to_have_text("Gam")
    expect(listbox(page, "Fixture").locator("b")).to_have_count(0)


# Choosing by keyboard and by pointer (LOG-REQUIREMENT-11, -12).


def test_enter_chooses_the_typed_match_clears_the_text_and_keeps_the_list_open(
    page: Page, app_url: str
):
    open_form(page, app_url)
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
    open_form(page, app_url)
    box = combobox(page, "Home airports")
    box.click(timeout=5000)
    box.fill("bcn")

    option(page, "Home airports", "BCN").click()

    expect(box).to_have_value("")
    expect(box).to_be_focused()
    expect(listbox(page, "Home airports")).to_be_visible()
    expect(chips(page, "Home airports")).to_have_text(["FRA", "BCN"])


def test_arrow_keys_and_enter_choose_and_unchoose_without_the_mouse(
    page: Page, app_url: str
):
    open_form(page, app_url)
    box = combobox(page, "Destinations")
    box.focus()
    expect(box).to_be_focused()

    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    active = box.get_attribute("aria-activedescendant")
    assert active
    second = listbox(page, "Destinations").locator(f'[id="{active}"]')
    expect(second).to_have_attribute("aria-selected", "false")
    page.keyboard.press("Enter")

    expect(second).to_have_attribute("aria-selected", "true")
    expect(chips(page, "Destinations")).to_have_count(2)
    page.keyboard.press("Enter")
    expect(second).to_have_attribute("aria-selected", "false")
    expect(chips(page, "Destinations")).to_have_count(1)


def test_chosen_options_reach_the_request_and_survive_a_reload(
    page: Page, app_url: str
):
    open_form(page, app_url)
    box = combobox(page, "Airlines")
    box.click(timeout=5000)
    box.fill("LH")
    box.press("Enter")
    box.fill("OA")
    box.press("Enter")
    expect(chips(page, "Airlines")).to_have_text(["LH", "OA"])

    page.reload()
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    expect(chips(page, "Airlines")).to_have_text(["LH", "OA"])
    page.route(
        "**/api/searches",
        lambda route: route.fulfill(status=400, json={"error": "Test answer"}),
    )
    with page.expect_request("**/api/searches") as request:
        page.get_by_role("button", name="Search flights").click()
    assert sorted(request.value.post_data_json["airline_codes"]) == ["LH", "OA"]


# Backspace removes chips one at a time (LOG-REQUIREMENT-13).


def test_backspace_marks_the_last_chip_first_and_removes_it_on_the_second_press(
    page: Page, app_url: str
):
    open_form(page, app_url)
    box = combobox(page, "Home airports")
    box.click(timeout=5000)
    box.fill("bcn")
    box.press("Enter")
    expect(chips(page, "Home airports")).to_have_text(["FRA", "BCN"])

    box.fill("x")
    box.press("Backspace")
    expect(box).to_have_value("")
    expect(chips(page, "Home airports")).to_have_text(["FRA", "BCN"])

    box.press("Backspace")
    expect(chips(page, "Home airports")).to_have_text(["FRA", "BCN"])
    box.press("Backspace")
    expect(chips(page, "Home airports")).to_have_text(["FRA"])
    expect(option(page, "Home airports", "BCN")).to_have_attribute(
        "aria-selected", "false"
    )

    page.reload()
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    expect(chips(page, "Home airports")).to_have_text(["FRA"])


def test_arrow_left_walks_to_a_chip_that_delete_removes(page: Page, app_url: str):
    """LOG-REQUIREMENT-44, LOG-DECISION-135."""
    open_form(page, app_url)
    box = combobox(page, "Home airports")
    box.click(timeout=5000)
    for code in ("bcn", "lis"):
        box.fill(code)
        box.press("Enter")
    expect(chips(page, "Home airports")).to_have_text(["FRA", "BCN", "LIS"])

    box.press("ArrowLeft")
    box.press("ArrowLeft")
    marked = field(page, "Home airports").locator(".selected-chip.marked")
    expect(marked).to_have_text("BCN")
    expect(page.get_by_text("BCN marked,")).to_have_text(
        "BCN marked, Backspace or Delete removes it"
    )

    box.press("Delete")
    expect(chips(page, "Home airports")).to_have_text(["FRA", "LIS"])
    expect(marked).to_have_text("FRA")


# Escape, Tab and the pointer close the list (LOG-DECISION-32).


def test_a_click_on_a_chip_keeps_the_list_open_and_the_focus_in_the_search(
    page: Page, app_url: str
):
    # Only the chip's × acts; the chip itself does not
    # close the list.
    open_form(page, app_url)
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
    open_form(page, app_url)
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
    open_form(page, app_url)
    box = combobox(page, "Home airports")
    box.click(timeout=5000)
    expect(listbox(page, "Home airports")).to_be_visible()

    if leave == "Tab":
        box.press("Tab")
        expect(page.get_by_label("Start", exact=True)).to_be_focused()
    else:
        page.get_by_role("heading", name="Flight search", exact=True).click()

    expect(listbox(page, "Home airports")).to_be_hidden()
    expect(box).to_have_attribute("aria-expanded", "false")
    expect(chips(page, "Home airports")).to_have_text(["FRA"])


# Many options: a growing window instead of Show more (LOG-DECISION-35).


def test_a_long_list_shows_50_rows_and_grows_while_scrolling(page: Page, app_url: str):
    open_form(page, app_url)
    box = combobox(page, "Airlines")
    box.click(timeout=5000)
    rows = options(page, "Airlines")
    expect(rows).to_have_count(50)

    rows.last.scroll_into_view_if_needed()

    expect(rows).to_have_count(100)


def test_end_shows_the_last_option_and_scrolls_it_into_view(page: Page, app_url: str):
    open_form(page, app_url)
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


# The app checkbox in the rows (LOG-REQUIREMENT-01).


def box_look(row) -> dict:
    # The box is the first aria-hidden element of the row.
    return row.locator('[aria-hidden="true"]').first.evaluate(
        """el => {
            const style = getComputedStyle(el);
            const mark = getComputedStyle(el, '::before');
            return {
                background: style.backgroundColor,
                border: style.borderTopColor,
                radius: style.borderRadius,
                size: [el.offsetWidth, el.offsetHeight],
                mark: mark.backgroundColor,
                markShown: mark.transform !== 'matrix(0, 0, 0, 0, 0, 0)',
            };
        }"""
    )


def assert_row_box_looks_like_the_app_checkbox(page: Page, row) -> None:
    selected = row.get_attribute("aria-selected") == "true"
    look = box_look(row)
    assert look["radius"] == "4px", look
    assert look["size"] == [18, 18], look
    assert look["mark"] == token(page, "--primary-text"), look
    if selected:
        assert look["background"] == token(page, "--blue"), look
        assert look["border"] == token(page, "--blue"), look
    else:
        assert look["background"] == token(page, "--bg"), look
        assert look["border"] == token(page, "--line"), look
    assert look["markShown"] == selected, look


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_option_rows_show_the_app_checkbox_in_both_themes(
    page: Page, app_url: str, theme: str
):
    open_form(page, app_url)
    if theme == "light":
        page.get_by_role("switch", name="Light mode").click()
        expect(page.locator("html")).to_have_css("color-scheme", "light")
    combobox(page, "Destinations").click(timeout=5000)

    europe = option(page, "Destinations", "Europe and neighbouring countries")
    italy = option(page, "Destinations", "Italy")
    expect(europe).to_have_attribute("aria-selected", "true")
    expect(italy).to_have_attribute("aria-selected", "false")
    assert_row_box_looks_like_the_app_checkbox(page, europe)
    assert_row_box_looks_like_the_app_checkbox(page, italy)
    italy.click()
    expect(italy).to_have_attribute("aria-selected", "true")
    assert_row_box_looks_like_the_app_checkbox(page, italy)


OUTLINE = """el => {
    const style = getComputedStyle(el);
    return style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) > 0;
}"""


def test_focus_and_the_active_row_stay_visible_in_forced_colors(
    page: Page, app_url: str
):
    # A contrast theme drops box shadows and forces
    # backgrounds and borders, so focus and the active row need an outline.
    page.emulate_media(forced_colors="active")
    open_form(page, app_url)
    box = combobox(page, "Destinations")
    destination_field = field(page, "Destinations")
    assert not destination_field.evaluate(OUTLINE)

    box.focus()
    expect(box).to_be_focused()
    assert destination_field.evaluate(OUTLINE) or box.evaluate(OUTLINE), (
        "the focused field shows no outline in forced colors"
    )

    box.press("ArrowDown")
    box.press("ArrowDown")
    active_id = box.get_attribute("aria-activedescendant")
    assert active_id
    active = listbox(page, "Destinations").locator(f'[id="{active_id}"]')
    other = options(page, "Destinations").first
    expect(other).not_to_have_attribute("id", active_id)
    assert active.evaluate(OUTLINE), "the active row shows no outline"
    assert not other.evaluate(OUTLINE), "an inactive row shows an outline"


# Phone width.


@pytest.mark.parametrize("app_url", [{"home": ("MUC",)}], indirect=True)
def test_a_picker_with_one_chip_stays_on_one_line_at_phone_width(
    page: Page, app_url: str
):
    page.set_viewport_size({"width": 390, "height": 844})
    open_form(page, app_url)
    expect(chips(page, "Home airports")).to_have_text(["MUC"])

    home = field(page, "Home airports").bounding_box()
    start = page.get_by_label("Start", exact=True).bounding_box()
    assert abs(home["height"] - start["height"]) <= 2, (home, start)
    chip = chips(page, "Home airports").first.bounding_box()
    search = combobox(page, "Home airports").bounding_box()
    chip_middle = chip["y"] + chip["height"] / 2
    search_middle = search["y"] + search["height"] / 2
    assert abs(chip_middle - search_middle) <= 2, (chip, search)


# The component on its own: a two-way v-model (LOG-DECISION-34).


def mount_fixture(page: Page, options_: list, selected: list) -> None:
    """Mounts ``picker/picker-field.js`` labelled ``Fixture`` with a model
    the test can set from outside as ``window.fixtureModel``; every
    ``update:modelValue`` lands in ``window.fixtureReports``."""
    page.evaluate(
        """async ([options, selected]) => {
            const { createApp, h, ref, nextTick } = await import(
                '/assets/vendor/vue.esm-browser.prod.js'
            );
            const { default: PickerField } = await import(
                '/assets/picker/picker-field.js'
            );
            const host = document.createElement('div');
            host.id = 'picker-fixture';
            document.body.prepend(host);
            const model = ref(selected);
            window.fixtureModel = model;
            window.fixtureReports = [];
            window.fixtureErrors = [];
            const app = createApp({
                render: () => h(PickerField, {
                    label: 'Fixture',
                    placeholder: 'Nothing chosen',
                    options,
                    modelValue: model.value,
                    'onUpdate:modelValue': (value) => {
                        window.fixtureReports.push(value);
                        model.value = value;
                    },
                }),
            });
            app.config.errorHandler = (error) => window.fixtureErrors.push(String(error));
            app.mount(host);
            await nextTick();
        }""",
        [options_, selected],
    )


FIXTURE_OPTIONS = [
    {"value": "A", "label": "Alpha"},
    {"value": "B", "label": "Beta"},
    {"value": "C", "label": "Gamma"},
]


def test_the_model_binds_both_ways_and_only_a_user_change_is_reported(
    page: Page, app_url: str
):
    page.goto(app_url)
    mount_fixture(page, FIXTURE_OPTIONS, ["B"])
    expect(chips(page, "Fixture")).to_have_text(["Beta"])

    page.evaluate("window.fixtureModel.value = ['C', 'A']")

    expect(chips(page, "Fixture")).to_have_text(["Gamma", "Alpha"])
    box = combobox(page, "Fixture")
    box.click()
    expect(option(page, "Fixture", "Gamma")).to_have_attribute("aria-selected", "true")
    expect(option(page, "Fixture", "Beta")).to_have_attribute("aria-selected", "false")
    assert page.evaluate("window.fixtureReports") == []

    option(page, "Fixture", "Beta").click()

    expect(chips(page, "Fixture")).to_have_text(["Gamma", "Alpha", "Beta"])
    assert page.evaluate("window.fixtureReports") == [["C", "A", "B"]]
    chip_remove(page, "Fixture", "Alpha").click()
    assert page.evaluate("window.fixtureReports")[-1] == ["C", "B"]
    assert page.evaluate("window.fixtureErrors") == []


def test_options_that_arrive_later_fill_the_list(page: Page, app_url: str):
    # The catalogues load after the form (design note §4.2: options are null
    # until they are there).
    page.goto(app_url)
    page.evaluate(
        """async () => {
            const { createApp, h, ref, nextTick } = await import(
                '/assets/vendor/vue.esm-browser.prod.js'
            );
            const { default: PickerField } = await import(
                '/assets/picker/picker-field.js'
            );
            const host = document.createElement('div');
            document.body.prepend(host);
            const options = ref(null);
            window.fixtureOptions = options;
            createApp({
                render: () => h(PickerField, {
                    label: 'Fixture',
                    options: options.value,
                    modelValue: ['B'],
                }),
            }).mount(host);
            await nextTick();
        }"""
    )
    page.evaluate(
        "window.fixtureOptions.value = [{ value: 'A', label: 'Alpha' },"
        " { value: 'B', label: 'Beta' }]"
    )

    expect(chips(page, "Fixture")).to_have_text(["Beta"])
    combobox(page, "Fixture").click()
    expect(options(page, "Fixture")).to_have_count(2)


# The search field beside the chips.


@pytest.mark.parametrize("width", [390, 1280])
def test_a_long_chip_leaves_no_empty_line_below_it(
    page: Page, app_url: str, width: int
):
    page.set_viewport_size({"width": width, "height": 844})
    open_form(page, app_url)
    chip = chips(page, "Destinations")
    expect(chip).to_have_text(["Europe and neighbouring countries"])

    chip_box = chip.first.bounding_box()
    search = combobox(page, "Destinations").bounding_box()
    chip_bottom = chip_box["y"] + chip_box["height"]
    search_bottom = search["y"] + search["height"]
    assert search_bottom <= chip_bottom + 2, (chip_box, search)


@pytest.mark.parametrize("app_url", [{"home": ("FRA", "BCN")}], indirect=True)
def test_typed_text_beside_chips_gets_room_to_be_read(page: Page, app_url: str):
    page.set_viewport_size({"width": 1280, "height": 800})
    open_form(page, app_url)
    expect(chips(page, "Home airports")).to_have_text(["FRA", "BCN"])
    box = combobox(page, "Home airports")
    box.click()

    box.press_sequentially("frankfurt")

    # Either the field is at least 8ch wide, beside the chips or on a line of
    # its own, or it shows the whole text without scrolling.
    room = box.evaluate(
        """input => {
            const probe = document.createElement('span');
            probe.style.font = getComputedStyle(input).font;
            probe.style.position = 'absolute';
            probe.style.visibility = 'hidden';
            probe.textContent = '0'.repeat(8);
            document.body.append(probe);
            const eightCh = probe.getBoundingClientRect().width;
            probe.remove();
            const style = getComputedStyle(input);
            return {
                width:
                    input.clientWidth -
                    parseFloat(style.paddingLeft) -
                    parseFloat(style.paddingRight),
                eightCh,
                fits: input.scrollWidth <= input.clientWidth,
            };
        }"""
    )
    assert room["width"] >= room["eightCh"] or room["fits"], room


# Single selection in the price matrix (LOG-DECISION-21).


@pytest.mark.parametrize("app_url", [{"home": ("FRA", "BCN")}], indirect=True)
def test_matrix_departure_airport_is_a_single_picker_for_keyboard_and_pointer(
    page: Page, app_url: str, monkeypatch
):
    def fetch(origins, destinations, *args, **kwargs):
        return fake_detail_results(
            tuple(origin for origin in origins if origin == "FRA"),
            destinations,
            *args,
            **kwargs,
        )

    monkeypatch.setattr(fli_api, "detail_results", fetch)
    open_form(page, app_url)
    page.get_by_text("One-way", exact=True).click()
    page.get_by_role("button", name="Search flights").click()
    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=5_000)
    rome = matrix.get_by_role("row").filter(has_text="Rome")
    origin = combobox(page, "Departure airport")
    expect(origin).to_have_value("FRA", timeout=5000)
    expect(rome).to_be_visible()

    origin.click()
    expect(listbox(page, "Departure airport")).not_to_have_attribute(
        "aria-multiselectable", "true"
    )
    origin.fill("BCN")
    expect(
        field(page, "Departure airport").get_by_role("button", name="Clear search text")
    ).to_have_count(0)
    origin.press("Enter")

    expect(origin).to_have_value("BCN")
    expect(listbox(page, "Departure airport")).to_be_hidden()
    expect(rome).to_have_count(0)
    expect(chips(page, "Departure airport")).to_have_count(0)

    origin.click()
    origin.fill("FR")
    origin.press("Escape")
    expect(origin).to_have_value("BCN")
    expect(rome).to_have_count(0)

    origin.click()
    origin.fill("FRA")
    option(page, "Departure airport", "FRA").click()
    expect(origin).to_have_value("FRA")
    expect(listbox(page, "Departure airport")).to_be_hidden()
    expect(rome).to_be_visible()
