"""The deep search of a city: its dialog, its notice and the new results.

The rules on polls, late answers and replaced runs are tested without a
browser in ``tests/js/store.test.js``.
"""

import re
from datetime import date, timedelta

import pytest
from fake_flights import use_provider
from page_helpers import edit_search, open_app, submit_button
from picker_controls import pick_single
from playwright.sync_api import Locator, Page, expect
from results_page import (
    COMPLETE_PAIRS,
    ONE_PER_CITY,
    OUTBOUND_FLIGHTS,
    SEARCH_RESULTS,
    city_group,
    confirm_next,
    deep_button,
    deep_search_notice,
    flight_cards,
    search,
)

LISBON_KEY = "city%3APT%3Alisbon"
NEW_PAIRS = re.compile(r"\d+ new pairs")


def start_all_days(page: Page, group: Locator) -> None:
    deep_button(group).click()
    choice = page.get_by_role("dialog").get_by_role(
        "button", name=re.compile("All days of this city")
    )
    expect(choice).to_be_enabled(timeout=2000)
    choice.click()


def deep_search_started(page: Page):
    return page.expect_response(
        lambda response: (
            response.request.method == "POST" and response.url.endswith("/deep-search")
        )
    )


def deep_search_cancelled(page: Page, started):
    """The answer to the cancel of the deep search that ``started`` answered."""
    return page.expect_response(
        lambda response: (
            response.request.method == "POST"
            and response.url == f"{started.url}/cancel"
        ),
        timeout=10_000,
    )


@ONE_PER_CITY
def test_a_deep_search_shows_its_progress_locks_its_city_and_can_be_cancelled(
    page: Page, app_url: str, flight_gates
):
    """The dialog offers both ways of a round trip with their requests. While
    the deep search runs, its notice counts against the total the server
    answered, and neither tab offers a second one of the same city."""
    search(page, app_url)
    lisbon = city_group(page, COMPLETE_PAIRS, "Lisbon")
    deep_button(lisbon).click()
    dialog = page.get_by_role("dialog")
    expect(
        dialog.get_by_role("button", name=re.compile(r"^All days of this city \(≈ \d+"))
    ).to_be_enabled(timeout=2000)
    confirm = dialog.get_by_role(
        "button", name=re.compile(r"^Confirm next \d+ pairs \(≈ \d+")
    )
    expect(confirm).to_be_enabled()

    fetch = flight_gates.block_next("LIS")
    with deep_search_started(page) as started:
        confirm.click()
    total = started.value.json()["total"]
    assert fetch.entered.wait(5), "the job did not reach its flight fetch"
    expect(dialog).to_be_hidden(timeout=2000)
    notice = deep_search_notice(page, "Lisbon")
    expect(notice).to_contain_text(
        re.compile(rf"Lisbon · Round trip · Deep search \d+ / {total}(?!\d)")
    )
    expect(deep_button(lisbon)).to_be_disabled()
    expect(deep_button(lisbon)).to_have_css("cursor", "wait")
    page.get_by_role("tab", name="Outbound first").click()
    expect(deep_button(city_group(page, OUTBOUND_FLIGHTS, "Lisbon"))).to_be_disabled()
    page.get_by_role("tab", name="Complete pairs").click()

    with deep_search_cancelled(page, started.value) as cancelled:
        notice.get_by_role("button", name="Cancel").click()
    assert cancelled.value.status == 202
    fetch.release.set()

    expect(notice).to_contain_text("cancelled", timeout=5000)
    expect(notice.get_by_role("button", name="Cancel")).to_be_hidden()
    expect(flight_cards(lisbon).first).to_be_visible()


@ONE_PER_CITY
def test_a_deep_search_that_fails_says_so_in_its_notice(
    page: Page, app_url: str, monkeypatch
):
    """A failure must not look like a deep search that found nothing new."""
    search(page, app_url)

    def outage(*args, **kwargs):
        raise RuntimeError("fake outage")

    use_provider(monkeypatch, outage)
    confirm_next(page, city_group(page, COMPLETE_PAIRS, "Lisbon"))

    notice = deep_search_notice(page, "Lisbon")
    expect(notice).to_contain_text("Deep search failed", timeout=15_000)
    expect(notice).not_to_contain_text("new pairs")


@ONE_PER_CITY
def test_finished_deep_search_names_new_results_and_leads_to_the_city(
    page: Page, app_url: str
):
    page.set_viewport_size({"width": 1280, "height": 600})
    search(page, app_url)
    lisbon = city_group(page, COMPLETE_PAIRS, "Lisbon")
    start_all_days(page, lisbon)

    notice = deep_search_notice(page, "Lisbon")
    expect(notice).to_contain_text(NEW_PAIRS, timeout=15_000)
    page.evaluate("window.scrollTo(0, 0)")
    notice.get_by_role("button", name="show").click()
    expect(lisbon).to_be_in_viewport(timeout=2000)


@ONE_PER_CITY
def test_an_estimated_date_pair_can_be_checked_from_the_matrix(
    page: Page, app_url: str
):
    search(page, app_url)
    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=2500)
    page.get_by_text("Outbound × return", exact=True).click(timeout=2500)
    pick_single(page, "Destination city", "Lisbon")
    estimates = matrix.get_by_role("cell").filter(has_text="≈")
    expect(estimates.first).to_be_visible(timeout=2500)
    before = estimates.count()

    estimates.first.click()
    dialog = page.get_by_role("dialog")
    check = dialog.get_by_role("button", name=re.compile("Check this date pair"))
    expect(check).to_be_visible(timeout=2000)
    expect(dialog).to_contain_text(re.compile(r"≈\s*2\b"))
    check.click()

    expect(estimates).to_have_count(before - 1, timeout=15_000)


@pytest.mark.parametrize(
    "app_url",
    [{"per_city": 1, "return_days": ("sat", "sun"), "min_nights": 1, "max_nights": 2}],
    indirect=True,
)
def test_an_estimated_return_alternative_can_be_checked_from_the_overview(
    page: Page, app_url: str
):
    search(page, app_url)
    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=2500)
    lisbon = matrix.get_by_role("row").filter(has_text="Lisbon")
    estimated = lisbon.get_by_role("button").filter(has_text="≈")
    expect(estimated.first).to_be_visible(timeout=2500)
    before = estimated.count()

    estimated.first.click()
    alternative = (
        page.locator("#matrix-alternatives")
        .get_by_role("listitem")
        .filter(has_text="≈")
        .first
    )
    expect(alternative).to_be_visible(timeout=2000)
    check = alternative.get_by_role("button", name="check", exact=True)
    expect(check).to_be_visible(timeout=2000)
    check.click()

    dialog = page.get_by_role("dialog")
    start = dialog.get_by_role(
        "button", name=re.compile(r"Check this date pair\s*\(≈\s*2\)")
    )
    expect(start).to_be_visible(timeout=2000)
    start.click()

    expect(estimated).to_have_count(before - 1, timeout=15_000)


@ONE_PER_CITY
def test_a_choice_estimated_at_zero_requests_is_greyed_out_beside_one_with_work(
    page: Page, app_url: str
):
    def one_way_left(route):
        if route.request.method != "GET" or LISBON_KEY not in route.request.url:
            route.continue_()
            return
        route.fulfill(
            json={
                "choices": [
                    {"kind": "next", "requests": 2, "pairs": 1},
                    {"kind": "all", "requests": 0, "pairs": 0},
                ]
            }
        )

    page.route(re.compile(r"/deep-search$"), one_way_left)
    search(page, app_url)

    deep_button(city_group(page, COMPLETE_PAIRS, "Lisbon")).click()
    dialog = page.get_by_role("dialog")
    nothing_left = dialog.get_by_role(
        "button", name=re.compile(r"All days of this city\s*\(≈\s*0\)")
    )
    expect(nothing_left).to_be_visible(timeout=2000)
    expect(nothing_left).to_be_disabled()
    expect(
        dialog.get_by_role("button", name=re.compile(r"Confirm next 1 pairs"))
    ).to_be_enabled()


@ONE_PER_CITY
def test_a_city_with_nothing_left_to_search_is_fully_searched(page: Page, app_url: str):
    search(page, app_url)
    lisbon = city_group(page, COMPLETE_PAIRS, "Lisbon")
    start_all_days(page, lisbon)
    expect(deep_search_notice(page, "Lisbon")).to_contain_text(
        NEW_PAIRS, timeout=15_000
    )

    done = lisbon.get_by_role("button", name="Fully searched")
    expect(done).to_be_visible(timeout=5000)
    expect(done).to_be_disabled()
    # Only a running deep search shows the wait cursor.
    expect(done).to_have_css("cursor", "default")
    expect(deep_button(lisbon)).to_have_count(0)
    expect(deep_button(city_group(page, COMPLETE_PAIRS, "Rome"))).to_be_enabled()


@ONE_PER_CITY
def test_a_deep_search_of_the_hidden_mode_keeps_its_toast_and_leads_back(
    page: Page, app_url: str, flight_gates
):
    page.set_viewport_size({"width": 1280, "height": 600})
    search(page, app_url)
    lisbon = city_group(page, COMPLETE_PAIRS, "Lisbon")
    fetch = flight_gates.block_next("LIS")
    start_all_days(page, lisbon)

    edit_search(page)
    page.get_by_text("One-way", exact=True).click()

    notice = deep_search_notice(page, "Lisbon")
    expect(notice.get_by_role("button", name="Cancel")).to_be_visible(timeout=2000)
    expect(notice).to_contain_text("Round trip")
    fetch.release.set()
    expect(notice).to_contain_text(NEW_PAIRS, timeout=15_000)
    notice.get_by_role("button", name="show").click()
    expect(page.get_by_role("button", name="Round trip")).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(lisbon).to_be_in_viewport(timeout=2000)


@ONE_PER_CITY
def test_a_new_search_cancels_the_running_deep_searches_of_the_replaced_run(
    page: Page, app_url: str, flight_gates
):
    """An unseen deep search would go on sending requests to Google (ADR 0005)."""
    open_app(page, app_url)
    submit = submit_button(page)
    first_day = date.fromisoformat(page.locator("#search [name=start]").input_value())
    page.get_by_text("One-way", exact=True).click(timeout=2500)
    page.locator("#search [name=end]").fill((first_day + timedelta(days=1)).isoformat())
    submit.click()
    rome = city_group(page, SEARCH_RESULTS, "Rome")
    expect(deep_button(rome)).to_be_visible(timeout=15_000)
    fetch = flight_gates.block_next("CIA")
    with deep_search_started(page) as started:
        start_all_days(page, rome)
    assert fetch.entered.wait(5), "the old job did not reach its flight fetch"
    notice = deep_search_notice(page, "Rome", "One-way")
    expect(notice).to_be_visible()

    edit_search(page)
    with deep_search_cancelled(page, started.value) as cancelled:
        submit.click()
    assert cancelled.value.status == 202
    fetch.release.set()

    expect(deep_button(rome)).to_be_enabled(timeout=5000)
    expect(notice).to_have_count(0)
