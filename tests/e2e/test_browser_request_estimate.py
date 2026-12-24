"""Request prediction beside the search button."""

import re

import pytest
from page_helpers import (
    filters_summary,
    open_app,
    request_estimate,
    submit_button,
    token_colour,
)
from playwright.sync_api import Page, expect

ESTIMATE_URL = "**/api/estimate"


@pytest.mark.parametrize("app_url", [{"max_requests": 1}], indirect=True)
def test_estimate_warns_without_disabling_search(page: Page, app_url: str):
    open_app(page, app_url)

    estimate = request_estimate(page)
    expect(estimate).to_have_text(re.compile(r"^≈ \d+ requests$"))
    expect(estimate).to_have_css("color", token_colour(page, "--amber"))
    expect(submit_button(page)).to_be_enabled()
    filters_summary(page).click()
    expect(page.get_by_label("Max. requests")).to_have_count(0)
    expect(page.locator("[name=max_requests]")).to_have_count(0)


def test_partially_deleted_time_shows_its_error_at_the_field(page: Page, app_url: str):
    # An English text of the form stands at the field, not the browser's
    # validationMessage in place of the estimate.
    open_app(page, app_url)
    filters_summary(page).click()
    field = page.get_by_label("Return after", exact=True)
    field.fill("16:32")
    estimate = request_estimate(page)
    expect(estimate).to_have_text(re.compile(r"^≈ \d+ requests$"))

    field.click(position={"x": 16, "y": 21})
    page.keyboard.press("Backspace")

    expect(field).to_have_value("")
    assert field.evaluate("input => input.validity.badInput")
    expect(page.locator("#error-return_depart_after")).to_have_text(
        "Complete the time or clear it."
    )
    expect(field).to_have_attribute("aria-invalid", "true")
    expect(estimate).to_have_text("No estimate")


def test_failed_estimate_is_no_input_error_and_does_not_hold_back_the_search(
    page: Page, app_url: str
):
    """A runtime failure of the estimate is no error of the form. Its message
    stands in place of the estimate, and the search can be sent."""
    page.route(
        ESTIMATE_URL,
        lambda route: route.fulfill(status=500, json={"error": "Internal boom"}),
    )
    searches = []

    def search_answer(route):
        searches.append(route.request)
        route.fulfill(status=500, json={"error": "Search stub"})

    page.route("**/api/searches", search_answer)
    open_app(page, app_url)
    submit = submit_button(page)

    estimate = request_estimate(page)
    expect(estimate).to_have_text("Internal boom")
    expect(page.locator("#error-form")).to_have_count(0)
    expect(page.locator("#search [aria-invalid]")).to_have_count(0)

    with page.expect_request("**/api/searches"):
        submit.click()
    expect(page.locator("#status-title")).to_have_text("Search failed")
    assert len(searches) == 1
    expect(page.locator("#error-form")).to_have_count(0)
