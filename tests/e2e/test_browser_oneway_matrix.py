"""A real one-way run supplies the browser matrix alongside its result list."""

import re

import pytest
from fake_flights import fake_detail_results, use_provider
from page_helpers import open_app, submit_button
from picker_controls import pick_single
from playwright.sync_api import Page, expect
from results_page import SEARCH_RESULTS, area, flight_cards


@pytest.mark.parametrize("app_url", [{"origins": ("FRA", "BCN")}], indirect=True)
def test_oneway_matrix_pages_and_changes_origin_without_filtering_the_list(
    page: Page, app_url: str, monkeypatch
):
    def fetch(origins, destinations, *args, **kwargs):
        return fake_detail_results(
            tuple(origin for origin in origins if origin == "FRA"),
            destinations,
            *args,
            **kwargs,
        )

    use_provider(monkeypatch, fetch)
    open_app(page, app_url)
    submit = submit_button(page)
    page.get_by_text("One-way", exact=True).click()
    submit.click()

    cards = flight_cards(area(page, SEARCH_RESULTS))
    expect(cards.first).to_be_visible(timeout=5_000)
    list_before = cards.all_inner_texts()

    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=3_000)
    headers = matrix.get_by_role("columnheader")
    expect(headers).to_have_count(15)
    first_date_page = headers.all_inner_texts()[1:]
    page.get_by_role("button", name=re.compile(r"Next")).click()
    expect(headers).to_have_count(4)
    assert not set(first_date_page) & set(headers.all_inner_texts()[1:])

    pick_single(page, "Departure airport", "FRA")
    rome = matrix.get_by_role("row").filter(has_text="Rome")
    expect(rome).to_be_visible()
    pick_single(page, "Departure airport", "BCN")
    expect(rome).to_have_count(0)
    page.get_by_role("checkbox", name="Show destinations without flights").check()
    expect(rome).to_be_visible()
    assert cards.all_inner_texts() == list_before


def add_destinations(route, count: int) -> None:
    """Answer the run's snapshot with ``count`` more priced destinations."""
    response = route.fetch()
    body = response.json()
    result = body.get("result") or {}
    if "matrix" in result:
        for index in range(count):
            key = f"X{index:02d}"
            result["cities"].append(
                {"key": key, "name": f"Extra {index:02d}", "country": "XX"}
                | {"best": None, "rank": 99, "rows": [], "gone": []}
            )
            for cells in result["matrix"].values():
                cells[key] = [
                    ["found", 500.0 + index] for _ in result["axis"]["depart"]
                ]
    route.fulfill(response=response, json=body)


def test_oneway_matrix_shows_the_top_15_destinations_until_all_are_requested(
    page: Page, app_url: str
):
    page.route(
        re.compile(r".*/api/searches/[^/]+$"), lambda route: add_destinations(route, 16)
    )
    open_app(page, app_url)
    submit = submit_button(page)
    page.get_by_text("One-way", exact=True).click()
    submit.click()

    matrix = page.get_by_role("table", name="Price matrix")
    expect(matrix).to_be_visible(timeout=5_000)
    city_rows = matrix.locator("tbody tr")
    expect(city_rows).to_have_count(15)
    expect(matrix.get_by_text("Extra 15")).to_have_count(0)
    show_all = page.get_by_role(
        "button", name=re.compile(r"^Show all \d+ destinations$")
    )
    count = re.search(r"\d+", show_all.inner_text())
    assert count
    total = int(count.group())
    assert total > 16
    show_all.click()
    expect(city_rows).to_have_count(total)
    expect(city_rows.last).to_contain_text("Extra 15")
    page.get_by_role("button", name="Show 15 destinations", exact=True).click()
    expect(city_rows).to_have_count(15)
