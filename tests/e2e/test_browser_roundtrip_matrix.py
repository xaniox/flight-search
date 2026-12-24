"""The round-trip matrix: its two views share the selected departure airport
and show return alternatives, and the status says when all prices are
estimates."""

import re

import pytest
from browser_results import matrix_detail_results
from fake_flights import use_provider
from page_helpers import open_app, submit_button
from picker_controls import combobox, pick_single
from playwright.sync_api import Page, expect
from results_page import (
    COMPLETE_PAIRS,
    area,
    city_groups,
    confirm_next,
    flight_cards,
    search,
)


@pytest.mark.parametrize(
    "app_url",
    [
        {
            "origins": ("FRA", "STR"),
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
    use_provider(monkeypatch, matrix_detail_results)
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
    """Without a confirmed pair and without an estimate the
    result area stays hidden."""
    use_provider(monkeypatch, lambda *args, **kwargs: [])
    search_without_results(page, app_url)

    status = page.get_by_role("status")
    expect(status).to_contain_text("No confirmed pairs found")
    expect(status).to_contain_text("Adjust the search filters or the date range.")
    expect(page.locator("#results")).to_be_hidden()


def search_without_results(page: Page, app_url: str) -> None:
    open_app(page, app_url)
    submit = submit_button(page)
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
def test_the_status_names_only_estimates_until_a_deep_search_confirms_a_pair(
    page: Page, app_url: str
):
    """While no pair is confirmed, the status says that the prices of the
    shown matrix are only estimates. It follows the run's data, so a pair that
    a deep search confirms ends the note."""
    page.route(
        re.compile(r".*/api/searches/[^/]+$"), with_pending_but_no_confirmed_pairs
    )
    search_without_results(page, app_url)
    status = page.get_by_role("status")
    expect(status).to_contain_text(
        "Only phase-1 estimates, see the price matrix", timeout=5_000
    )
    expect(status).to_contain_text("No confirmed pairs found")
    expect(page.get_by_role("table", name="Price matrix")).to_be_visible()

    confirm_next(page, city_groups(page, COMPLETE_PAIRS).first)

    expect(flight_cards(area(page, COMPLETE_PAIRS)).first).to_be_visible(timeout=15_000)
    expect(page.get_by_text("No confirmed pairs found")).to_be_hidden(timeout=2_500)
    expect(page.get_by_text("Only phase-1 estimates")).to_be_hidden(timeout=2_500)
