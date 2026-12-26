"""Individual destination airports in the picker and in the start of a search."""

import pytest
from page_helpers import open_app, submit_button
from picker_controls import chip_remove, choose
from playwright.sync_api import Page, expect

from flight_search.destinations import DestinationChoice

BROAD_TARGETS = {
    "destination": DestinationChoice(countries=frozenset({"ES", "IT"})),
}


@pytest.mark.parametrize("app_url", [BROAD_TARGETS], indirect=True)
def test_an_airport_added_to_countries_moves_to_the_oneway_form_and_its_search(
    page: Page, app_url: str
):
    """An airport outside the chosen countries adds to them. The one-way form,
    empty so far, takes it over, and its search asks for both."""
    page.route(
        "**/api/searches",
        lambda route: route.fulfill(status=400, json={"error": "Test answer"}),
    )
    open_app(page, app_url)
    choose(page, "Destinations", "LIS", "LIS")

    page.get_by_role("button", name="One-way").click()
    expect(chip_remove(page, "Destinations", "LIS")).to_be_visible()
    with page.expect_request("**/api/searches") as request:
        submit_button(page).click()

    body = request.value.post_data_json
    assert body is not None
    assert body["mode"] == "oneway"
    assert body["region"] == []
    assert body["countries"] == ["ES", "IT"]
    assert body["dest"] == ["LIS"]
