"""Search errors stand at the field they concern.

An error stands at its field, in the error colour, and
an error of the whole form gets a line of its own below the form, not beside
the search button. The form validates itself (``novalidate``)
and words the browser's findings in English. An error inside
the closed "More search filters" marks the summary; only submitting opens it
and focuses the field.
"""

import re
from datetime import date, timedelta
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from attributes import attribute
from geometry import bounds
from picker_controls import (
    chip_remove,
    choose,
    combobox,
    field,
    listbox,
    option,
    options,
    unchoose,
)
from playwright.sync_api import Locator, Page, Route, expect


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


def token_colour(page: Page, token: str) -> str:
    """The colour of a colour token, resolved like any other colour."""
    return page.evaluate(
        """(token) => {
            const value = getComputedStyle(document.documentElement)
                .getPropertyValue(token).trim();
            if (!value) return null;
            const probe = document.createElement('span');
            probe.style.color = `var(${token})`;
            document.body.append(probe);
            const colour = getComputedStyle(probe).color;
            probe.remove();
            return colour;
        }""",
        token,
    )


def stands_below(error: Locator, control: Locator) -> bool:
    """The error starts below the control and overlaps it horizontally."""
    box, under = bounds(error), bounds(control)
    return (
        box["y"] >= under["y"] + under["height"] - 1
        and box["x"] < under["x"] + under["width"]
        and box["x"] + box["width"] > under["x"]
    )


def test_missing_origin_is_an_error_at_the_origin_picker(page: Page, app_url: str):
    open_form(page, app_url)

    unchoose(page, "Origins", "FRA")

    error = page.locator("#error-origin")
    expect(error).to_have_text("At least one origin airport is required.")
    box = combobox(page, "Origins")
    expect(box).to_have_attribute("aria-invalid", "true")
    expect(box).to_have_attribute("aria-describedby", described_by("error-origin"))
    # Outside every label, so the message does not become part of the name.
    assert error.evaluate("element => element.closest('label') === null")
    assert stands_below(error, field(page, "Origins"))
    red = token_colour(page, "--red")
    assert red, "the stylesheet defines no error colour --red"
    body = page.evaluate("() => getComputedStyle(document.body).color")
    assert red != body
    assert error.evaluate("element => getComputedStyle(element).color") == red
    assert (
        field(page, "Origins").evaluate(
            "element => getComputedStyle(element).borderTopColor"
        )
        == red
    )


def test_origin_error_stays_at_its_picker_with_open_filters(page: Page, app_url: str):
    open_form(page, app_url)
    filters(page).click()

    unchoose(page, "Origins", "FRA")

    error = page.locator("#error-origin")
    expect(error).to_be_visible()
    assert error.evaluate("element => element.closest('.form-footer') === null")
    assert stands_below(error, field(page, "Origins"))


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
    minimum = attribute(page.get_by_label("Start", exact=True), "min")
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
    footer = bounds(page.locator(".form-footer"))
    box = bounds(error)
    button = bounds(submit_button(page))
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
            status=400, json={"error": "Test answer", "field": "origin"}
        ),
    )

    with page.expect_response("**/api/searches"):
        submit_button(page).click()

    expect(page.locator("#error-origin")).to_have_text("Test answer")
    expect(combobox(page, "Origins")).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#status")).to_be_hidden()


def estimate_with(warning: str) -> dict:
    return {"requests": 4, "over_limit": False, "warnings": [warning]}


def answer_held_estimate(page: Page, held: list[Route], warning: str) -> None:
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    assert held, "the form sent no estimate"
    held.pop(0).fulfill(json=estimate_with(warning))


def test_warnings_of_the_estimate_are_a_hint_at_the_destination_field(
    page: Page, app_url: str
):
    holding = False
    held: list[Route] = []

    def estimate(route: Route) -> None:
        if holding:
            held.append(route)
        else:
            route.fulfill(json=estimate_with("Unknown country code: UK"))

    page.route("**/api/estimate", estimate)
    open_form(page, app_url)

    hint = page.locator("#warning-destination")
    expect(hint).to_have_text("Unknown country code: UK.")
    box = combobox(page, "Destinations")
    expect(box).to_have_attribute(
        "aria-describedby", described_by("warning-destination")
    )
    # A hint, not an error: the search stays open and the field valid.
    expect(box).not_to_have_attribute("aria-invalid", "true")
    expect(submit_button(page)).to_be_enabled()
    assert stands_below(hint, field(page, "Destinations"))
    amber = token_colour(page, "--amber")
    assert amber, "the stylesheet defines no warning colour --amber"
    assert hint.evaluate("element => getComputedStyle(element).color") == amber

    # While the estimate of a later edit is pending, the hint stays if the
    # edit kept the destination and goes if it changed the destination.
    holding = True
    start = page.get_by_label("Start", exact=True)
    later = date.fromisoformat(start.input_value()) + timedelta(days=1)
    with page.expect_request("**/api/estimate"):
        start.fill(later.isoformat())
    expect(hint).to_have_text("Unknown country code: UK.")
    answer_held_estimate(page, held, "Unknown country code: UK")

    with page.expect_request("**/api/estimate"):
        choose(page, "Destinations", re.compile(r"^Italy"), "Italy")
    expect(hint).to_have_count(0)
    answer_held_estimate(page, held, "Unknown country code: XK")
    expect(hint).to_have_text("Unknown country code: XK.")


def test_unknown_codes_of_a_link_are_errors_that_hold_the_search_back(
    page: Page, app_url: str
):
    # A link keeps the codes the catalogs do not know, in any case; the user
    # can remove each chip in place, so it is an error at its field, not a
    # warning (ADR 0016, decision 5). The origin's comes from the server.
    open_form(page, app_url)
    query = parse_qs(urlparse(page.url).query)
    query["origin"] = [f"{query['origin'][0]},XXX"]
    query["countries"] = ["UK"]
    # XX is in no airline catalogue of the provider.
    query["airlines"] = ["xx"]
    searches = watch_search_requests(page)
    page.goto(f"{app_url}/?{urlencode(query, doseq=True)}")

    error = page.locator("#error-destination")
    expect(error).to_contain_text("UK. Remove it to search.")
    box = combobox(page, "Destinations")
    expect(box).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#warning-destination")).to_have_count(0)
    submit_button(page).click()
    expect(box).to_be_focused()

    chip_remove(page, "Destinations", "UK").click()

    expect(error).to_have_count(0)
    airline_error = page.locator("#error-airlines")
    expect(airline_error).to_have_text("Unknown airline code: XX. Remove it to search.")
    airlines = combobox(page, "Airlines")
    expect(airlines).to_have_attribute("aria-invalid", "true")
    expect(page.locator(".request-estimate")).to_have_text("No estimate")
    submit_button(page).click()
    expect(airlines).to_be_focused()

    chip_remove(page, "Airlines", "XX").click()
    # A removed unknown code is no longer offered.
    airlines.click()
    expect(listbox(page, "Airlines")).to_be_visible()
    expect(options(page, "Airlines").first).to_be_visible()
    expect(option(page, "Airlines", "XX")).to_have_count(0)
    # The open list covers the search button.
    airlines.press("Escape")
    expect(listbox(page, "Airlines")).to_be_hidden()

    expect(airline_error).to_have_count(0)
    expect(page.locator("#error-origin")).to_have_text(
        "Unknown origin airport code XXX."
    )
    expect(combobox(page, "Origins")).to_have_attribute("aria-invalid", "true")
    submit_button(page).click()
    assert not searches

    chip_remove(page, "Origins", "XXX").click()

    expect(page.locator("#error-origin")).to_have_count(0)
    expect(page.locator(".request-estimate")).to_have_text(re.compile(r"≈ \d+"))
