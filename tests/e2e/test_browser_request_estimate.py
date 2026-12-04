"""Request prediction beside the search button (design note §6.2)."""

import re

import pytest
from picker_controls import combobox, unchoose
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


def test_invalid_form_shows_no_estimate_and_its_error_at_the_field(
    page: Page, app_url: str
):
    # The message stands at its field, not in place of the estimate;
    # submitting sends nothing and focuses the field.
    searches = []
    page.on(
        "request",
        lambda request: (
            searches.append(request) if "/api/searches" in request.url else None
        ),
    )
    page.goto(app_url)
    estimate = page.locator(".request-estimate")
    expect(estimate).to_have_text(re.compile(r"^≈ \d+ requests$"))

    unchoose(page, "Home airports", "FRA")
    expect(estimate).to_have_text("No estimate")
    expect(page.locator("#error-home")).to_have_text(
        "At least one home airport is required."
    )
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    submit.click()
    expect(combobox(page, "Home airports")).to_be_focused()
    expect(page.locator("#status")).to_be_hidden()
    assert not searches


def test_partially_deleted_time_shows_its_error_at_the_field(page: Page, app_url: str):
    # An English text of the form stands at the field, not the browser's
    # validationMessage in place of the estimate.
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
    expect(page.locator("#error-return_depart_after")).to_have_text(
        "Complete the time or clear it."
    )
    expect(field).to_have_attribute("aria-invalid", "true")
    expect(estimate).to_have_text("No estimate")


def test_estimate_stays_dimmed_in_place_until_the_new_answer(page: Page, app_url: str):
    """LOG-DECISION-47: the old count stays, dimmed, until the answer to the
    edit comes; neither the estimate nor the form moves meanwhile."""
    held = []

    def estimate_answer(route):
        if route.request.post_data_json["max_nights"] == 2:
            route.fulfill(json={"requests": 12, "over_limit": False})
        else:
            held.append(route)

    page.route(ESTIMATE_URL, estimate_answer)
    page.goto(app_url)
    page.get_by_text("More search filters").click()
    estimate = page.locator(".request-estimate")
    expect(estimate).to_have_text("≈ 12 requests")
    look = (
        "element => [getComputedStyle(element).opacity,"
        " getComputedStyle(element).color]"
    )
    settled = estimate.evaluate(look)
    form_box = page.locator("#search").bounding_box()
    estimate_box = estimate.bounding_box()

    with page.expect_request(ESTIMATE_URL):
        page.get_by_label("Max. nights").fill("3")
    # The route handler runs after the request is sent.
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(20)
    assert held

    expect(estimate).to_be_visible()
    expect(estimate).to_have_text("≈ 12 requests")
    pending = estimate.evaluate(look)
    assert float(pending[0]) < float(settled[0]), "the waiting count is not dimmed"
    assert page.locator("#search").bounding_box() == form_box
    assert estimate.bounding_box() == estimate_box

    held[-1].fulfill(json={"requests": 13, "over_limit": False})
    expect(estimate).to_have_text("≈ 13 requests")
    page.wait_for_function(
        "([element, settled]) => getComputedStyle(element).opacity === settled[0]"
        " && getComputedStyle(element).color === settled[1]",
        arg=[estimate.element_handle(), settled],
    )
    assert page.locator("#search").bounding_box() == form_box


def colour_of(page: Page, token: str) -> str:
    return page.evaluate(
        """token => {
            const probe = document.createElement('span');
            probe.style.color = `var(${token})`;
            document.body.append(probe);
            const colour = getComputedStyle(probe).color;
            probe.remove();
            return colour;
        }""",
        token,
    )


def test_failed_estimate_is_no_input_error_and_does_not_hold_back_the_search(
    page: Page, app_url: str
):
    """A runtime failure of the estimate is no error of the form (design note
    §5.2). Its message stands in the colour --muted in place of the estimate,
    and the search can be sent."""
    page.route(
        ESTIMATE_URL,
        lambda route: route.fulfill(status=500, json={"error": "Internal boom"}),
    )
    searches = []

    def search_answer(route):
        searches.append(route.request)
        route.fulfill(status=500, json={"error": "Search stub"})

    page.route("**/api/searches", search_answer)
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()

    estimate = page.locator(".request-estimate")
    expect(estimate).to_have_text("Internal boom")
    expect(page.locator(".form-error")).to_have_count(0)
    expect(page.locator("#search [aria-invalid]")).to_have_count(0)
    muted = colour_of(page, "--muted")
    assert estimate.evaluate("element => getComputedStyle(element).color") == muted
    assert muted != colour_of(page, "--red")

    with page.expect_request("**/api/searches"):
        submit.click()
    expect(page.locator("#status-title")).to_have_text("Search failed")
    assert len(searches) == 1
    expect(page.locator(".form-error")).to_have_count(0)
