"""Search clearing and selected-option removal in browser pickers."""

import pytest
from geometry import bounds
from picker_controls import (
    chip_remove,
    chips,
    choose,
    combobox,
    field,
    listbox,
    option,
)
from playwright.sync_api import Page, expect

# The picker, the field of the request body that carries the removed value,
# the value, the name of its remove button, whether the list opens first, and
# the option chosen beside it with its field and value, so that the form
# stays valid without the removed value.
PICKERS = (
    ("Origins", "origin", "FRA", "Remove FRA", False, "LIS", "origin", "LIS"),
    (
        "Destinations",
        "region",
        "europe",
        "Remove Europe and neighbouring countries",
        True,
        "Italy",
        "countries",
        "IT",
    ),
    ("Airlines", "airlines", "LH", "Remove LH", True, "A3", "airlines", "A3"),
)


def clear_button(page: Page, picker: str):
    return field(page, picker).get_by_role(
        "button", name="Clear search text", exact=True
    )


@pytest.mark.parametrize(
    ("picker", "option_label", "selection"),
    [
        ("Origins", "LIS", ["FRA"]),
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
    x, area = bounds(clear), bounds(field(page, picker))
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
    (
        "picker",
        "field_name",
        "value",
        "remove_name",
        "initially_open",
        "kept_label",
        "kept_field",
        "kept_value",
    ),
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
    kept_label: str,
    kept_field: str,
    kept_value: str,
):
    page.goto(app_url)
    chip = remove_name.removeprefix("Remove ")
    box = combobox(page, picker)
    if field_name == "airlines":
        choose(page, picker, "LH", "LH")
    choose(page, picker, kept_label, kept_label)
    box.fill("")
    if not initially_open:
        box.press("Escape")
        expect(listbox(page, picker)).to_be_hidden()

    remove = chip_remove(page, picker, chip)
    expect(remove).to_be_visible()
    # The search below waits for the estimate of the removal, so that it
    # starts after the answer every time.
    with page.expect_response(
        lambda response: (
            response.url.endswith("/api/estimate")
            and value not in (response.request.post_data_json or {})[field_name]
        )
    ):
        remove.click()

    expect(chips(page, picker)).not_to_contain_text([chip])
    expect(remove).to_have_count(0)
    if initially_open:
        expect(listbox(page, picker)).to_be_visible()
        box.fill(chip if field_name != "region" else "Europe")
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
    assert submitted is not None
    # A removed destination changes it, so the body carries its three lists.
    assert value not in submitted[field_name]
    assert kept_value in submitted[kept_field]

    page.reload()
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    expect(chips(page, picker)).not_to_contain_text([chip])
    expect(chip_remove(page, picker, chip)).to_have_count(0)
