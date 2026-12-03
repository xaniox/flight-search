"""Request prediction beside the search button (design note §6.2)."""

import re

import pytest
from playwright.sync_api import Page, expect

ESTIMATE_URL = "**/api/estimate"


def test_estimate_waits_for_300_ms_without_form_edits(page: Page, app_url: str):
    estimates = []

    def estimate(route):
        estimates.append(route.request.post_data_json)
        route.fulfill(json={"requests": 12 + len(estimates), "over_limit": False})

    page.route(ESTIMATE_URL, estimate)
    page.clock.install(time="2026-11-29T00:00:00Z")
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    expect(page.get_by_text("≈ 13 requests")).to_be_visible()
    page.clock.pause_at("2026-11-29T00:01:00Z")

    nights = page.get_by_label("Max. nights")
    edit = """(input, value) => {
        input.value = value;
        input.dispatchEvent(new Event("input", {bubbles: true}));
    }"""

    nights.evaluate(edit, "3")
    page.clock.run_for(150)
    nights.evaluate(edit, "4")
    page.clock.run_for(299)
    assert len(estimates) == 1

    with page.expect_response(ESTIMATE_URL):
        page.clock.run_for(1)
    assert [fields["max_nights"] for fields in estimates] == [2, 4]
    expect(page.get_by_text("≈ 14 requests")).to_be_visible()


def test_late_estimate_does_not_replace_a_newer_result(page: Page, app_url: str):
    page.add_init_script("""
        const fetchNormally = window.fetch.bind(window);
        window.pendingEstimates = [];
        window.fetch = (url, options) => {
            if (url !== '/api/estimate') return fetchNormally(url, options);
            // Let an aborted request finish anyway to exercise the stale-result guard.
            return new Promise(resolve => window.pendingEstimates.push({
                signal: options.signal,
                resolve: requests => resolve({
                    ok: true,
                    json: async () => ({requests, over_limit: false}),
                }),
            }));
        };
    """)
    page.goto(app_url)
    page.wait_for_function("window.pendingEstimates.length === 1")
    page.get_by_text("More search filters").click()
    page.get_by_label("Max. nights").fill("3")
    page.wait_for_function("window.pendingEstimates.length === 2")

    estimate = page.locator(".request-estimate")
    page.evaluate("window.pendingEstimates[1].resolve(22)")
    expect(estimate).to_have_text("≈ 22 requests")

    assert page.evaluate("window.pendingEstimates[0].signal.aborted")
    page.evaluate("""async () => {
        window.pendingEstimates[0].resolve(11);
        await new Promise(resolve => setTimeout(resolve, 0));
    }""")
    expect(estimate).to_have_text("≈ 22 requests")


@pytest.mark.parametrize("app_url", [{"max_requests": 1}], indirect=True)
def test_estimate_warns_without_disabling_search(page: Page, app_url: str):
    page.goto(app_url)

    estimate = page.locator(".request-estimate")
    expect(estimate).to_have_text(re.compile(r"^≈ \d+ requests$"))
    expect(estimate).to_have_class(re.compile(r"\bwarning\b"))
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    page.get_by_text("More search filters").click()
    expect(page.get_by_label("Max. requests")).to_have_count(0)
    expect(page.locator("[name=max_requests]")).to_have_count(0)


def test_invalid_form_replaces_the_estimate_with_search_validation(
    page: Page, app_url: str
):
    page.goto(app_url)
    estimate = page.locator(".request-estimate")
    expect(estimate).to_have_text(re.compile(r"^≈ \d+ requests$"))

    page.locator("#home-picker summary").click()
    page.locator("[name=home][value=FRA]").uncheck()
    message = "at least one home airport is required."
    expect(estimate).to_have_text(message)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    submit.click()
    expect(page.locator("#status-note")).to_have_text(message)


def test_partially_deleted_time_replaces_count_with_native_validation(
    page: Page, app_url: str
):
    page.goto(app_url)
    page.get_by_text("More search filters").click()
    field = page.get_by_label("Return after", exact=True)
    field.fill("16:32")
    estimate = page.locator(".request-estimate")
    expect(estimate).to_have_text(re.compile(r"^≈ \d+ requests$"))

    field.click(position={"x": 16, "y": 21})
    page.keyboard.press("Backspace")

    expect(field).to_have_value("")
    assert field.evaluate("input => input.validity.badInput")
    message = field.evaluate("input => input.validationMessage")
    assert message
    expect(estimate).to_have_text(message)
