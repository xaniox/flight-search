"""The round-trip matrix: its two views share the selected departure airport,
show return alternatives and the run's status, and their controls look like
the rest of the app in both themes."""

import re

import pytest
from picker_controls import combobox, pick_single
from playwright.sync_api import Page, expect
from test_browser_oneway_matrix import assert_picker_looks_like_a_field, token
from test_browser_search import search
from test_roundtrip_matrix import matrix_detail_results

from flight_search import fli_api


@pytest.mark.parametrize(
    "app_url",
    [
        {
            "home": ("FRA", "STR"),
            "return_days": ("sat", "sun"),
            "min_nights": 1,
            "max_nights": 2,
            "max_candidates": 1,
        }
    ],
    indirect=True,
)
def test_roundtrip_matrix_displays_return_alternatives_and_preserves_origin(
    page: Page, app_url: str, monkeypatch
):
    monkeypatch.setattr(fli_api, "_search_results", matrix_detail_results)
    search(page, app_url)
    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=2_500)
    overview = page.get_by_text("Destinations × outbound", exact=True)
    dates = page.get_by_text("Outbound × return", exact=True)
    origin = combobox(page, "Departure airport")
    pick_single(page, "Departure airport", "FRA")
    lisbon = matrix.get_by_role("row").filter(has_text="Lisbon")
    expect(lisbon).to_be_visible(timeout=2_500)
    first_checked = lisbon.get_by_role("cell").filter(has_text=re.compile(r"\b180\b"))
    expect(first_checked).to_be_visible(timeout=2_500)
    first_checked.click(timeout=2_500)
    expect(page.get_by_text(re.compile(r"≈\s*€62\b")).first).to_be_visible(
        timeout=2_500
    )
    alternatives = page.locator("#matrix-alternatives")
    expect(alternatives).to_contain_text(
        re.compile(
            r"More return days · Lisbon · Outbound [A-Z][a-z]{2} \d{1,2} [A-Z][a-z]{2}"
        )
    )

    pick_single(page, "Departure airport", "STR")
    dates.click(timeout=2_500)
    expect(origin).to_have_value("STR", timeout=2_500)
    pick_single(page, "Destination city", "Lisbon")
    expect(matrix.get_by_role("columnheader").first).to_have_text("Outbound / return")
    expect(
        matrix.get_by_role("cell").filter(has_text=re.compile(r"≈\s*€82\b")).first
    ).to_be_visible(timeout=2_500)

    overview.click(timeout=2_500)
    expect(origin).to_have_value("STR", timeout=2_500)
    expect(lisbon).to_contain_text("210", timeout=2_500)


def test_roundtrip_search_without_any_price_shows_a_status_and_hides_results(
    monkeypatch, page: Page, app_url: str
):
    """LOG-DECISION-188: without a confirmed pair and without an estimate the
    result area stays hidden."""
    monkeypatch.setattr(fli_api, "_search_results", lambda *args, **kwargs: [])
    search_without_results(page, app_url)

    status = page.get_by_role("status")
    expect(status).to_contain_text("No confirmed pairs found")
    expect(status).to_contain_text("Adjust the search filters or the date range.")
    expect(page.locator("#results")).to_be_hidden()


def without_confirmed_pairs(route) -> None:
    """Answer the run's snapshot as if phase 2 had confirmed no pair."""
    response = route.fetch()
    body = response.json()
    result = body.get("result")
    if result and "matrix" in result:
        result["pairs"] = []
        result["outbound_choices"]["outbound_groups"] = []
        result["pending"] = {}
        for city in result["cities"]:
            city["rows"] = []
    route.fulfill(response=response, json=body)


def test_roundtrip_search_with_only_estimates_shows_the_matrix_and_says_so(
    page: Page, app_url: str
):
    """LOG-DECISION-188: estimates alone show the result area with its matrix
    and a status that names them as estimates."""
    page.route(re.compile(r".*/api/searches/[^/]+$"), without_confirmed_pairs)
    search_without_results(page, app_url)

    status = page.get_by_role("status")
    expect(status).to_contain_text("No confirmed pairs found")
    expect(status).to_contain_text("Only phase-1 estimates, see the price matrix")
    expect(page.locator("#results")).to_be_visible()
    expect(page.get_by_role("table", name="Price matrix")).to_be_visible()


def search_without_results(page: Page, app_url: str) -> None:
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    submit.click()


def with_pending_but_no_confirmed_pairs(route) -> None:
    """Answer the run's first result as if phase 2 had confirmed no pair yet,
    while candidates of every city stay pending; a deep search's merged result
    comes with a later revision and stays untouched."""
    response = route.fetch()
    body = response.json()
    result = body.get("result")
    if result and "matrix" in result and result["revision"] == 1:
        result["pairs"] = []
        result["outbound_choices"]["outbound_groups"] = []
        for city in result["cities"]:
            city["rows"] = []
    route.fulfill(response=response, json=body)


@pytest.mark.parametrize("app_url", [{"per_city": 1}], indirect=True)
def test_status_of_only_estimates_goes_once_a_deep_search_confirms_a_pair(
    page: Page, app_url: str
):
    """review:F-6a6a4ff0: the status follows the run's data, so a pair that
    a deep search confirms ends the note on only estimates."""
    page.route(
        re.compile(r".*/api/searches/[^/]+$"), with_pending_but_no_confirmed_pairs
    )
    search_without_results(page, app_url)
    status = page.get_by_role("status")
    expect(status).to_contain_text("Only phase-1 estimates", timeout=5_000)

    page.locator("#pairs .city-group").first.get_by_role(
        "button", name=re.compile("Deep search")
    ).click(timeout=2_500)
    page.get_by_role("dialog").get_by_role(
        "button", name=re.compile(r"Confirm next.*pairs")
    ).click(timeout=2_500)

    expect(page.locator("#pairs .trip").first).to_be_visible(timeout=15_000)
    expect(page.get_by_text("No confirmed pairs found")).to_be_hidden(timeout=2_500)
    expect(page.get_by_text("Only phase-1 estimates")).to_be_hidden(timeout=2_500)


def assert_roundtrip_controls_look_like_the_app(page: Page) -> None:
    """The view tabs show the pressed one and Destination city is styled like a field."""
    overview = page.get_by_role("button", name="Destinations × outbound", exact=True)
    dates = page.get_by_role("button", name="Outbound × return", exact=True)
    expect(dates).to_have_attribute("aria-pressed", "true")
    expect(dates).to_have_css("color", token(page, "--blue"))
    expect(dates).to_have_css("background-color", token(page, "--raised"))
    expect(dates).to_have_css("border-top-color", token(page, "--line"))
    expect(overview).to_have_css("background-color", "rgba(0, 0, 0, 0)")

    assert_picker_looks_like_a_field(page, "Destination city")


@pytest.mark.parametrize(
    "app_url",
    [
        {
            "home": ("FRA", "STR"),
            "return_days": ("sat", "sun"),
            "min_nights": 1,
            "max_nights": 2,
            "max_candidates": 1,
        }
    ],
    indirect=True,
)
def test_roundtrip_matrix_controls_look_like_the_app_in_both_themes(
    page: Page, app_url: str, monkeypatch
):
    monkeypatch.setattr(fli_api, "_search_results", matrix_detail_results)
    search(page, app_url)
    expect(page.get_by_role("table", name="Price matrix")).to_be_visible(timeout=2_500)
    page.get_by_role("button", name="Outbound × return", exact=True).click()

    assert_roundtrip_controls_look_like_the_app(page)
    page.get_by_role("switch", name="Light mode").click()
    expect(page.locator("html")).to_have_css("color-scheme", "light")
    assert_roundtrip_controls_look_like_the_app(page)
