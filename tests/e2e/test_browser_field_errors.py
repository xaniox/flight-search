"""Search errors stand at the field they concern (design note P2, §5.2, §7).

LOG-REQUIREMENT-15/-16: an error stands at its field, in the error colour, and
an error of the whole form gets a line of its own below the form, not beside
the search button. LOG-DECISION-45: the form validates itself (``novalidate``)
and words the browser's findings in English. LOG-DECISION-46: an error inside
the closed "More search filters" marks the summary; only submitting opens it
and focuses the field.
"""

import re
from datetime import date, timedelta

import pytest
from picker_controls import combobox, field, unchoose
from playwright.sync_api import Locator, Page, expect


def submit_button(page: Page) -> Locator:
    return page.get_by_role("button", name="Search flights")


def open_form(page: Page, url: str) -> None:
    page.goto(url)
    expect(submit_button(page)).to_be_enabled()
    expect(page.locator(".request-estimate")).to_have_text(re.compile(r"≈ \d+"))


def filters(page: Page) -> Locator:
    return page.locator("summary", has_text="More search filters")


def watch_search_requests(page: Page) -> list:
    requests = []
    page.on(
        "request",
        lambda request: (
            requests.append(request) if "/api/searches" in request.url else None
        ),
    )
    return requests


def described_by(error_id: str) -> re.Pattern:
    return re.compile(rf"(^|\s){re.escape(error_id)}(\s|$)")


def error_colour(page: Page) -> str:
    """The colour of the error token, resolved like any other colour."""
    return page.evaluate(
        """() => {
            const token = getComputedStyle(document.documentElement)
                .getPropertyValue('--red').trim();
            if (!token) return null;
            const probe = document.createElement('span');
            probe.style.color = 'var(--red)';
            document.body.append(probe);
            const colour = getComputedStyle(probe).color;
            probe.remove();
            return colour;
        }"""
    )


def stands_below(error: Locator, control: Locator) -> bool:
    """The error starts below the control and overlaps it horizontally."""
    box, under = error.bounding_box(), control.bounding_box()
    return (
        box["y"] >= under["y"] + under["height"] - 1
        and box["x"] < under["x"] + under["width"]
        and box["x"] + box["width"] > under["x"]
    )


def test_missing_home_airport_is_an_error_at_the_home_picker(page: Page, app_url: str):
    open_form(page, app_url)

    unchoose(page, "Home airports", "FRA")

    error = page.locator("#error-from")
    expect(error).to_have_text("At least one home airport is required.")
    box = combobox(page, "Home airports")
    expect(box).to_have_attribute("aria-invalid", "true")
    expect(box).to_have_attribute("aria-describedby", described_by("error-from"))
    # Outside every label, so the message does not become part of the name.
    assert error.evaluate("element => element.closest('label') === null")
    assert stands_below(error, field(page, "Home airports"))
    red = error_colour(page)
    assert red, "the stylesheet defines no error colour --red"
    body = page.evaluate("() => getComputedStyle(document.body).color")
    assert red != body
    assert error.evaluate("element => getComputedStyle(element).color") == red
    assert (
        field(page, "Home airports").evaluate(
            "element => getComputedStyle(element).borderTopColor"
        )
        == red
    )


def test_home_error_stays_at_its_picker_with_open_filters(page: Page, app_url: str):
    open_form(page, app_url)
    filters(page).click()

    unchoose(page, "Home airports", "FRA")

    error = page.locator("#error-from")
    expect(error).to_be_visible()
    assert error.evaluate("element => element.closest('.form-footer') === null")
    assert stands_below(error, field(page, "Home airports"))


def test_error_in_closed_filters_marks_the_summary_until_submit_opens_them(
    page: Page, app_url: str
):
    searches = watch_search_requests(page)
    open_form(page, app_url)
    filters(page).click()
    page.get_by_label("Min. nights").fill("3")
    page.get_by_label("Max. nights").fill("1")
    filters(page).click()
    details = page.locator("details", has=filters(page))
    expect(details).not_to_have_attribute("open", "")

    expect(filters(page)).to_contain_text("1 error")
    expect(details).not_to_have_attribute("open", "")

    submit_button(page).click()

    expect(details).to_have_attribute("open", "")
    nights = page.get_by_label("Max. nights")
    expect(nights).to_be_focused()
    expect(nights).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#error-max_nights")).to_have_text(
        "Max. nights must not be less than min. nights."
    )
    assert not searches


def day_before_minimum(page: Page) -> str:
    minimum = page.get_by_label("Start", exact=True).get_attribute("min")
    return (date.fromisoformat(minimum) - timedelta(days=1)).isoformat()


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (lambda page: "", "Choose a date."),
        (day_before_minimum, "Choose today or a later date."),
    ],
    ids=["empty", "before-minimum"],
)
def test_invalid_start_date_shows_an_english_message_instead_of_the_bubble(
    page: Page, app_url: str, value, message
):
    searches = watch_search_requests(page)
    open_form(page, app_url)
    form = page.locator("#search")
    expect(form).to_have_attribute("novalidate", "")
    start = page.get_by_label("Start", exact=True)

    start.fill(value(page))

    error = page.locator("#error-start")
    expect(error).to_have_text(message)
    expect(start).to_have_attribute("aria-invalid", "true")
    expect(start).to_have_attribute("aria-describedby", described_by("error-start"))
    assert error.evaluate("element => element.closest('label') === null")
    submit_button(page).click()
    expect(start).to_be_focused()
    assert not searches


def test_error_of_the_whole_form_has_its_own_line_below_the_form(
    page: Page, app_url: str
):
    searches = watch_search_requests(page)
    open_form(page, app_url)
    filters(page).click()
    # Friday departures and Sunday returns never lie zero nights apart.
    page.get_by_label("Min. nights").fill("0")
    page.get_by_label("Max. nights").fill("0")

    error = page.locator(".form-error")
    expect(error).to_have_text(
        "No departure and return dates in the range match the weekdays and nights."
    )
    expect(page.locator(".request-estimate")).to_have_text("No estimate")
    assert error.evaluate("element => element.closest('.form-actions') === null")
    footer = page.locator(".form-footer").bounding_box()
    box = error.bounding_box()
    button = submit_button(page).bounding_box()
    assert box["y"] >= button["y"] + button["height"] - 1
    assert box["width"] >= footer["width"] - 2
    submit_button(page).focus()
    page.keyboard.press("Enter")
    # Without a field the line of the error takes the focus, so a screen
    # reader reads why nothing starts.
    expect(error).to_be_focused()
    # An error of the whole form focuses no field. The estimate of a later
    # edit is requested after any search the click would have sent, so its
    # request marks the point to check.
    with page.expect_request("**/api/estimate"):
        page.get_by_label("Max. nights").fill("1")
    assert not searches


def test_rejected_search_shows_its_error_at_the_field_not_in_the_status(
    page: Page, app_url: str
):
    open_form(page, app_url)
    page.route(
        "**/api/searches",
        lambda route: route.fulfill(
            status=400, json={"error": "Test answer", "field": "from"}
        ),
    )

    with page.expect_response("**/api/searches"):
        submit_button(page).click()

    expect(page.locator("#error-from")).to_have_text("Test answer")
    expect(combobox(page, "Home airports")).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#status")).to_be_hidden()
