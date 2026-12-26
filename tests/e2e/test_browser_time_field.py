"""The × of a time field in the search filters.

It empties the field, also a partly deleted time, and leaves the focus outside
of it. In Safari the focus jumped back when a click on the × was read as one
on the label of the field or when the × took the focus itself. The test runs
in Chromium, so it checks the label through the markup.
"""

from page_helpers import open_filters, submit_button
from playwright.sync_api import Page, expect


def test_clear_button_empties_the_field_leaves_the_focus_outside_and_sends_no_bound(
    page: Page, app_url: str
):
    open_filters(page, app_url)
    field = page.get_by_label("Return after", exact=True)
    clear = page.get_by_role("button", name="Clear return after")
    field.fill("16:32")
    expect(clear).to_be_visible()
    field.click(position={"x": 16, "y": 21})
    page.keyboard.press("Backspace")
    assert field.evaluate("input => input.validity.badInput")
    # From here on neither the field nor its × may take the focus.
    page.evaluate(
        """controls => {
            window.focused = [];
            for (const control of controls)
                control.addEventListener('focus', () =>
                    window.focused.push(control.ariaLabel)
                );
        }""",
        [field.element_handle(), clear.element_handle()],
    )
    # A click on the × is no click on the label of the field. Checked before
    # the click: an empty field hides its ×.
    assert clear.evaluate("button => button.closest('label') === null")

    clear.click()

    expect(field).to_have_value("")
    assert not field.evaluate("input => input.validity.badInput")
    expect(field).not_to_be_focused()
    label = page.locator("label", has=page.locator("[name=return_depart_after]"))
    expect(label.get_by_text("any")).to_be_visible()
    expect(clear).to_be_hidden()
    expect(page.locator("#error-return_depart_after")).to_have_count(0)

    with page.expect_request("**/api/searches") as posted:
        submit_button(page).click()
    body = posted.value.post_data_json
    assert body is not None
    assert body["return_depart_after"] is None
    # Read after the search started: a jump back can follow the click late.
    assert page.evaluate("window.focused") == []
