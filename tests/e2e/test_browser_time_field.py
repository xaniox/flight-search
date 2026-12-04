"""The time fields of the search filters (design note P2, §2, §7).

LOG-REQUIREMENT-14: the × empties the field and takes the focus away from it.
The jump back into the field happened in Safari (LOG-DECISION-49); its causes
are a click on the × read as a click on the field's label, and the focus the ×
takes on mousedown. These tests run in Chromium only, so the
label cause is checked through the markup; WebKit is installed locally and in
CI since LOG-DECISION-111.

LOG-REQUIREMENT-23: the clock of an empty time field does not cover its "any".
"""

import json
import re

import pytest
from playwright.sync_api import Locator, Page, expect


def open_filters(page: Page, url: str) -> None:
    page.goto(url)
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    page.locator("summary", has_text="More search filters").click()


def time_field(page: Page, name: str) -> Locator:
    # The root of a time field keeps the class time-field.
    return page.locator(".time-field", has=page.locator(f"input[name={name}]"))


@pytest.mark.parametrize(
    ("label", "name", "partly_deleted"),
    [
        ("Outbound after", "depart_after", False),
        ("Return after", "return_depart_after", True),
    ],
    ids=["full", "partial"],
)
def test_clear_button_empties_the_field_leaves_the_focus_outside_and_sends_no_bound(
    page: Page, app_url: str, label: str, name: str, partly_deleted: bool
):
    open_filters(page, app_url)
    field = page.get_by_label(label, exact=True)
    clear = page.get_by_role("button", name=f"Clear {label.lower()}")
    field.fill("16:32")
    expect(clear).to_be_visible()
    if partly_deleted:
        field.click(position={"x": 16, "y": 21})
        page.keyboard.press("Backspace")
        assert field.evaluate("input => input.validity.badInput")
    else:
        field.focus()
    clear.evaluate(
        """button => {
            window.clearTookFocus = false;
            button.addEventListener('focusin', () => {
                window.clearTookFocus = true;
            });
        }"""
    )
    # A click on the × is no click on the label of the field. Checked before
    # the click: an empty field hides its ×.
    assert clear.evaluate("button => button.closest('label') === null")

    clear.click()
    # The jump came back after the click, once "any" had shown.
    page.wait_for_timeout(300)

    expect(field).to_have_value("")
    assert not field.evaluate("input => input.validity.badInput")
    expect(field).not_to_be_focused()
    expect(time_field(page, name).get_by_text("any")).to_be_visible()
    expect(clear).to_be_hidden()
    expect(page.locator(f"#error-{name}")).to_have_count(0)
    assert not page.evaluate("window.clearTookFocus"), "the × took the focus"

    with page.expect_request("**/api/searches") as posted:
        page.get_by_role("button", name="Search flights").click()
    assert json.loads(posted.value.post_data)[name] is None


TIME_FIELDS = (
    "depart_after",
    "depart_before",
    "return_depart_after",
    "return_arrive_before",
)


def clock_room(page: Page) -> dict[str, dict[str, float]]:
    """Per empty time field: its width in rem and the room right of "any"
    inside the input's content box, where Chromium draws the clock."""
    return page.evaluate(
        """names => Object.fromEntries(names.map(name => {
            const input = document.querySelector(`input[name=${name}]`);
            const any = input.closest('.time-field').querySelector('.any');
            const style = getComputedStyle(input);
            const box = input.getBoundingClientRect();
            const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
            const right = box.right
                - parseFloat(style.borderRightWidth)
                - parseFloat(style.paddingRight);
            return [name, {
                rem: box.width / rem,
                room: right - any.getBoundingClientRect().right,
            }];
        }))""",
        list(TIME_FIELDS),
    )


@pytest.mark.parametrize("width", [1280, 600])
def test_clock_leaves_any_free_with_open_filters_and_a_form_error(
    page: Page, app_url: str, width: int
):
    page.set_viewport_size({"width": width, "height": 900})
    open_filters(page, app_url)
    # Friday departures and Sunday returns never lie zero nights apart: the
    # longest error of the form.
    page.get_by_label("Min. nights").fill("0")
    page.get_by_label("Max. nights").fill("0")
    expect(page.locator(".request-estimate")).not_to_have_text(re.compile("≈"))
    for name in TIME_FIELDS:
        expect(time_field(page, name).get_by_text("any")).to_be_visible()

    fields = clock_room(page)

    # The clock of Chromium is 24 px wide with its margin (design note §7).
    assert all(field["room"] >= 24 for field in fields.values()), fields
    # Headless Chromium draws the clock just beside "any" at
    # 95 px, so the room alone does not fail today; the note sets the time
    # fields to at least 9.5rem (§9), which keeps the clock clear of "any"
    # also with the wider fonts of macOS.
    assert all(field["rem"] >= 9.5 - 0.01 for field in fields.values()), fields
