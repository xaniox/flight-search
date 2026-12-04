"""Search clearing and selected-option removal in browser pickers."""

import pytest
from picker_controls import chip_remove, chips, combobox, field, listbox, option
from playwright.sync_api import Page, expect

PICKERS = (
    ("Home airports", "home", "FRA", "Remove FRA", False),
    (
        "Destinations",
        "destination",
        "region:europe",
        "Remove Europe and neighbouring countries",
        True,
    ),
    ("Airlines", "airline_codes", "LH", "Remove LH", True),
)


def clear_button(page: Page, picker: str):
    return field(page, picker).get_by_role(
        "button", name="Clear search text", exact=True
    )


@pytest.mark.parametrize(
    ("picker", "option_label", "selection"),
    [
        ("Home airports", "LIS", ["FRA"]),
        ("Destinations", "Italy", ["Europe and neighbouring countries"]),
        ("Airlines", "A3", []),
    ],
)
def test_search_clear_x_and_escape_restore_options_without_changing_selection(
    page: Page, app_url: str, picker: str, option_label: str, selection: list
):
    page.goto(app_url)
    box = combobox(page, picker)
    box.click(timeout=5000)
    expect(clear_button(page, picker)).to_be_hidden()
    box.fill("no matching choice")
    expect(listbox(page, picker)).to_contain_text("No suggestions")

    # The × sits inside the field, where the arrow is without search text. It
    # is named but no tab stop.
    clear = clear_button(page, picker)
    expect(clear).to_be_visible()
    assert clear.evaluate("element => element.tabIndex") == -1
    x, area = clear.bounding_box(), field(page, picker).bounding_box()
    assert area["x"] <= x["x"] and x["x"] + x["width"] <= area["x"] + area["width"]
    assert area["y"] <= x["y"] and x["y"] + x["height"] <= area["y"] + area["height"]
    clear.click()

    expect(box).to_have_value("")
    expect(box).to_be_focused()
    expect(listbox(page, picker)).to_be_visible()
    expect(option(page, picker, option_label)).to_be_visible()
    expect(chips(page, picker)).to_have_text(selection)
    expect(clear).to_be_hidden()

    # Escape clears the search text the same way.
    box.fill("no matching choice")
    expect(clear).to_be_visible()
    box.press("Escape")

    expect(box).to_have_value("")
    expect(box).to_be_focused()
    expect(listbox(page, picker)).to_be_visible()
    expect(listbox(page, picker)).not_to_contain_text("No suggestions")
    expect(chips(page, picker)).to_have_text(selection)

    # Tab leaves the field and passes the ×.
    box.fill("no matching choice")
    expect(clear).to_be_visible()
    box.press("Tab")
    expect(clear).not_to_be_focused()
    expect(box).not_to_be_focused()


@pytest.mark.parametrize(
    ("picker", "field_name", "value", "remove_name", "initially_open"),
    PICKERS,
)
def test_selected_chip_remove_updates_option_request_and_reload(
    page: Page,
    app_url: str,
    picker: str,
    field_name: str,
    value: str,
    remove_name: str,
    initially_open: bool,
):
    page.goto(app_url)
    chip = remove_name.removeprefix("Remove ")
    box = combobox(page, picker)
    if field_name == "airline_codes":
        box.click(timeout=5000)
        box.fill("LH")
        option(page, picker, "LH").click()
        expect(chips(page, picker)).to_have_text(["LH"])
    elif initially_open:
        box.click(timeout=5000)

    remove = chip_remove(page, picker, chip)
    expect(remove).to_be_visible()
    remove.click()

    expect(chips(page, picker)).not_to_contain_text([chip])
    expect(remove).to_have_count(0)
    if initially_open:
        expect(listbox(page, picker)).to_be_visible()
        box.fill(chip if field_name != "destination" else "Europe")
        expect(option(page, picker, chip)).to_have_attribute("aria-selected", "false")
        box.fill("")
        box.press("Escape")
    else:
        # Removing a chip leaves a closed list closed.
        expect(listbox(page, picker)).to_be_hidden()
    expect(listbox(page, picker)).to_be_hidden()

    page.route(
        "**/api/searches",
        lambda route: route.fulfill(status=400, json={"error": "Test answer"}),
    )
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    with page.expect_request("**/api/searches") as request:
        page.get_by_role("button", name="Search flights").click()
    submitted = request.value.post_data_json
    submitted_values = (
        submitted[field_name]
        if field_name in submitted
        else (
            [f"region:{region}" for region in submitted["regions"]]
            + [f"country:{country}" for country in submitted["countries"]]
        )
    )
    assert value not in submitted_values

    page.reload()
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    expect(chips(page, picker)).not_to_contain_text([chip])
    expect(chip_remove(page, picker, chip)).to_have_count(0)
