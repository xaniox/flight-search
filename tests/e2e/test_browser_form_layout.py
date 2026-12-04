"""Layout and pointer interaction on the round-trip search form."""

import pytest
from picker_controls import combobox, field, listbox, option
from playwright.sync_api import Locator, Page, expect


@pytest.fixture
def desktop_form(page: Page, app_url: str) -> Page:
    page.set_viewport_size({"width": 1000, "height": 750})
    page.goto(app_url)
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    return page


def bounds(control: Locator):
    box = control.bounding_box()
    assert box is not None, f"{control} has no visible bounds"
    return box


def test_dates_and_pickers_start_on_the_same_line(desktop_form: Page):
    page = desktop_form
    controls = {
        "Home airports": field(page, "Home airports"),
        "Start": page.get_by_label("Start", exact=True),
        "End": page.get_by_label("End", exact=True),
        "Destinations": field(page, "Destinations"),
        "Airlines": field(page, "Airlines"),
    }
    boxes = {label: bounds(control) for label, control in controls.items()}
    tops = {label: box["y"] for label, box in boxes.items()}
    assert max(tops.values()) - min(tops.values()) <= 1, tops

    single_line_heights = {
        label: boxes[label]["height"]
        for label in ("Home airports", "Start", "End", "Airlines")
    }
    assert max(single_line_heights.values()) - min(single_line_heights.values()) <= 1, (
        single_line_heights
    )


def test_wrapped_destination_chip_leaves_space_to_its_right(desktop_form: Page):
    summary = field(desktop_form, "Destinations")
    chip = summary.get_by_text("Europe and neighbouring countries", exact=True)
    assert chip.evaluate(
        """chip => {
            const text = document.createRange();
            text.selectNodeContents(chip);
            return text.getClientRects().length > 1;
        }"""
    ), "the default chip must actually wrap at this viewport width"
    summary_box, chip_box = bounds(summary), bounds(chip)
    space = summary_box["x"] + summary_box["width"] - chip_box["x"] - chip_box["width"]
    assert space >= 16, f"only {space:.1f}px to the right of the wrapped chip"


@pytest.mark.parametrize(
    ("search_name", "query", "option_name"),
    [
        ("Home airports", "FRA", "FRA"),
        ("Destinations", "Italy", "Italy"),
        ("Airlines", "LH", "LH · Lufthansa"),
    ],
)
def test_open_picker_search_box_and_choice_are_reachable(
    desktop_form: Page, search_name: str, query: str, option_name: str
):
    page = desktop_form
    search = combobox(page, search_name)
    search.click(timeout=5000)
    box = bounds(search)
    for x in (box["x"] + 4, box["x"] + box["width"] / 2, box["x"] + box["width"] - 4):
        for y in (box["y"] + 4, box["y"] + box["height"] - 4):
            receives_pointer = search.evaluate(
                "(input, point) => document.elementFromPoint(...point) === input",
                [x, y],
            )
            assert receives_pointer, f"{search_name} is covered at ({x:.1f}, {y:.1f})"
    search.fill(query)
    row = option(page, search_name, option_name)
    selected = row.get_attribute("aria-selected", timeout=2000)
    row.click(timeout=2000)
    expect(row).to_have_attribute(
        "aria-selected", "false" if selected == "true" else "true"
    )


@pytest.mark.parametrize("dismiss", ["outside", "another picker", "Escape"])
def test_dismissing_picker_releases_pointer_and_keeps_selection(
    desktop_form: Page, dismiss: str
):
    page = desktop_form
    summary = field(page, "Destinations")
    chip = summary.get_by_text("Europe and neighbouring countries", exact=True)
    combobox(page, "Destinations").click(timeout=5000)
    expect(combobox(page, "Destinations")).to_be_focused()
    search = listbox(page, "Destinations")
    expect(search).to_be_visible()
    box = bounds(search)
    former_popup_point = [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]

    if dismiss == "outside":
        page.get_by_role("heading", name="Flight search", exact=True).click(
            timeout=2000
        )
    elif dismiss == "another picker":
        combobox(page, "Airlines").click(timeout=2000)
        expect(listbox(page, "Airlines")).to_be_visible()
    else:
        combobox(page, "Destinations").press("Escape")

    expect(search).to_be_hidden(timeout=2000)
    expect(chip).to_be_visible()
    assert page.evaluate(
        """([id, point]) => {
            const list = document.getElementById(id);
            return !list || !list.contains(document.elementFromPoint(...point));
        }""",
        [
            combobox(page, "Destinations").get_attribute("aria-controls"),
            former_popup_point,
        ],
    )
