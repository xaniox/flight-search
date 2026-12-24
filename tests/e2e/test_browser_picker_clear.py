"""Search clearing and selected-option removal in browser pickers."""

from page_helpers import bounds, open_app, submit_button
from picker_controls import chip_remove, chips, choose, combobox, field, listbox, option
from playwright.sync_api import Page, expect


def clear_button(page: Page, picker: str):
    return field(page, picker).get_by_role(
        "button", name="Clear search text", exact=True
    )


def test_search_clear_x_and_escape_restore_options_without_changing_selection(
    page: Page, app_url: str
):
    picker, selection = "Destinations", ["Europe and neighbouring countries"]
    open_app(page, app_url)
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
    expect(option(page, picker, "Italy")).to_be_visible()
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


def test_the_x_of_a_chip_removes_it_and_leaves_the_list_as_it_is(
    page: Page, app_url: str
):
    """The × takes the value out of the selection, the request and the saved
    form; an open list stays open and a closed one closed."""
    open_app(page, app_url)
    box = combobox(page, "Origins")
    for code in ("BCN", "LIS"):
        choose(page, "Origins", code, code)
    box.fill("")

    chip_remove(page, "Origins", "FRA").click()
    expect(chips(page, "Origins")).to_have_text(["BCN", "LIS"])
    expect(listbox(page, "Origins")).to_be_visible()
    expect(option(page, "Origins", "FRA")).to_have_attribute("aria-selected", "false")

    box.press("Escape")
    expect(listbox(page, "Origins")).to_be_hidden()
    chip_remove(page, "Origins", "BCN").click()
    expect(chips(page, "Origins")).to_have_text(["LIS"])
    expect(listbox(page, "Origins")).to_be_hidden()

    page.route(
        "**/api/searches",
        lambda route: route.fulfill(status=400, json={"error": "Test answer"}),
    )
    with page.expect_request("**/api/searches") as request:
        submit_button(page).click()
    submitted = request.value.post_data_json
    assert submitted is not None
    assert submitted["origin"] == ["LIS"]

    page.reload()
    expect(submit_button(page)).to_be_enabled()
    expect(chips(page, "Origins")).to_have_text(["LIS"])
