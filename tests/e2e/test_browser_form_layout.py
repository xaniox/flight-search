"""Layout and pointer interaction on the round-trip search form."""

import pytest
from page_helpers import bounds, open_app
from picker_controls import combobox, field, option
from playwright.sync_api import Page, expect


@pytest.fixture
def desktop_form(page: Page, app_url: str) -> Page:
    page.set_viewport_size({"width": 1000, "height": 750})
    open_app(page, app_url)
    return page


@pytest.mark.parametrize("width", [402, 1000], ids=["phone", "desktop"])
def test_destinations_has_room_for_its_chips(page: Page, app_url: str, width: int):
    page.set_viewport_size({"width": width, "height": 750})
    open_app(page, app_url)
    controls = {
        "Origins": field(page, "Origins"),
        "Start": page.get_by_label("Start", exact=True),
        "End": page.get_by_label("End", exact=True),
        "Destinations": field(page, "Destinations"),
        "Airlines": field(page, "Airlines"),
    }
    boxes = {label: bounds(control) for label, control in controls.items()}
    origins, start, end, destinations, airlines = boxes.values()
    trip_type = bounds(page.get_by_role("button", name="Round trip", exact=True))
    cabin = bounds(combobox(page, "Cabin"))
    assert trip_type["y"] + trip_type["height"] <= origins["y"], boxes
    assert cabin["y"] + cabin["height"] <= origins["y"], boxes

    if width == 1000:
        assert abs(origins["y"] - destinations["y"]) <= 1, boxes
        assert abs(start["y"] - end["y"]) <= 1, boxes
        assert abs(start["y"] - airlines["y"]) <= 1, boxes
        assert origins["y"] + origins["height"] <= start["y"], boxes
        assert abs(origins["x"] - start["x"]) <= 1, boxes
        assert origins["x"] + origins["width"] <= destinations["x"], boxes
        assert destinations["width"] > origins["width"], boxes
        assert (
            abs(
                destinations["x"]
                + destinations["width"]
                - (airlines["x"] + airlines["width"])
            )
            <= 1
        ), boxes
    else:
        assert abs(start["y"] - end["y"]) <= 1, boxes
        left = min(box["x"] for box in (origins, start, end, airlines))
        right = max(box["x"] + box["width"] for box in (origins, start, end, airlines))
        assert abs(destinations["x"] - left) <= 1, boxes
        assert abs(destinations["x"] + destinations["width"] - right) <= 1, boxes

    single_line_heights = {
        label: boxes[label]["height"]
        for label in ("Origins", "Start", "End", "Airlines")
    }
    assert max(single_line_heights.values()) - min(single_line_heights.values()) <= 1, (
        single_line_heights
    )


def test_wrapped_destination_chip_leaves_space_to_its_right(page: Page, app_url: str):
    page.set_viewport_size({"width": 280, "height": 750})
    open_app(page, app_url)
    summary = field(page, "Destinations")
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


def test_open_picker_search_box_and_choice_are_reachable(desktop_form: Page):
    page = desktop_form
    search = combobox(page, "Destinations")
    search.click(timeout=5000)
    box = bounds(search)
    for x in (box["x"] + 4, box["x"] + box["width"] / 2, box["x"] + box["width"] - 4):
        for y in (box["y"] + 4, box["y"] + box["height"] - 4):
            receives_pointer = search.evaluate(
                "(input, point) => document.elementFromPoint(...point) === input",
                [x, y],
            )
            assert receives_pointer, f"covered at ({x:.1f}, {y:.1f})"
    search.fill("Italy")
    row = option(page, "Destinations", "Italy")
    expect(row).to_have_attribute("aria-selected", "false")
    row.click(timeout=2000)
    expect(row).to_have_attribute("aria-selected", "true")
