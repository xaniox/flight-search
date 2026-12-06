"""Individual destination airports in the picker and search submissions."""

import re
from datetime import date, timedelta
from time import monotonic

import pytest
from picker_controls import chip_remove as picker_chip_remove
from picker_controls import choose, combobox, listbox
from playwright.sync_api import Page, expect

from flight_search.destinations import DestinationChoice

BROAD_TARGETS = {
    "destination": DestinationChoice(countries=frozenset({"ES", "IT"})),
}
CONFIGURED_TARGETS = {
    "destination": DestinationChoice(countries=frozenset({"ES"}), added_codes=("LIS",)),
}


def choose_short_range(page: Page) -> str:
    start = date.fromisoformat(page.locator("#search [name=start]").input_value())
    end = (start + timedelta(days=2)).isoformat()
    page.locator("#search [name=end]").fill(end)
    return end


def choose_airport(page: Page, code: str) -> None:
    choose(page, "Destinations", re.compile(rf"^{code}\b"), code)


def chip_remove(page: Page, code: str):
    return picker_chip_remove(page, "Destinations", code)


def close_picker(page: Page) -> None:
    box = combobox(page, "Destinations")
    box.press("Escape")
    expect(listbox(page, "Destinations")).to_be_hidden()


def search_with_destinations(
    page: Page, *, mode: str, countries: list[str], airports: list[str]
) -> None:
    submit = page.get_by_role("button", name="Search flights")
    with page.expect_response(
        lambda response: (
            response.request.method == "POST" and response.url.endswith("/api/searches")
        )
    ) as started:
        submit.click()
    response = started.value
    assert response.status == 202, response.text()
    body = response.request.post_data_json
    assert body is not None
    assert body["type"] == mode
    assert body["region"] == []
    assert body["countries"] == countries
    assert body["dest"] == airports

    url = f"{response.url}/{response.json()['id']}"
    deadline = monotonic() + 5
    while True:
        poll = page.request.get(url, timeout=1000)
        assert poll.ok, poll.text()
        state = poll.json()
        if state["status"] != "running":
            break
        assert monotonic() < deadline, f"Search at {url} did not finish: {state}"
        page.wait_for_timeout(25)
    assert state["status"] == "done", state
    expect(submit).to_be_enabled(timeout=4500)
    expect(page.locator("#status.error")).to_be_hidden()
    expect(page.locator("#results")).to_be_visible(timeout=4500)


@pytest.mark.parametrize("app_url", [BROAD_TARGETS], indirect=True)
@pytest.mark.parametrize(
    ("mode_label", "mode"), [("Round trip", "roundtrip"), ("One-way", "oneway")]
)
def test_picker_adds_individual_airports_alongside_countries_in_both_modes(
    page: Page, app_url: str, mode_label: str, mode: str
):
    page.goto(app_url)
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled(
        timeout=2000
    )
    page.get_by_text(mode_label, exact=True).click(timeout=2000)
    choose_short_range(page)

    # BCN also belongs to the selected Spain; LIS comes from the catalogue
    # although Portugal is not selected.
    choose_airport(page, "BCN")
    choose_airport(page, "LIS")
    close_picker(page)
    expect(chip_remove(page, "BCN")).to_be_visible(timeout=1700)
    expect(chip_remove(page, "LIS")).to_be_visible(timeout=1700)
    search_with_destinations(
        page, mode=mode, countries=["ES", "IT"], airports=["BCN", "LIS"]
    )


@pytest.mark.parametrize("app_url", [BROAD_TARGETS], indirect=True)
def test_empty_oneway_form_takes_over_individual_airports_from_roundtrip(
    page: Page, app_url: str
):
    page.goto(app_url)
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled(
        timeout=2000
    )
    choose_airport(page, "LIS")
    close_picker(page)

    page.get_by_text("One-way", exact=True).click(timeout=2000)
    expect(chip_remove(page, "LIS")).to_be_visible(timeout=1700)
    choose_short_range(page)
    search_with_destinations(
        page, mode="oneway", countries=["ES", "IT"], airports=["LIS"]
    )


@pytest.mark.parametrize("app_url", [CONFIGURED_TARGETS], indirect=True)
def test_configured_added_airport_is_shown_saved_submitted_and_removable(
    page: Page, app_url: str
):
    page.goto(app_url)
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled(
        timeout=2000
    )
    expect(chip_remove(page, "LIS")).to_be_visible(timeout=1700)

    page.get_by_text("One-way", exact=True).click(timeout=2000)
    expect(chip_remove(page, "LIS")).to_be_visible(timeout=1700)
    end = choose_short_range(page)
    choose(page, "Destinations", re.compile(r"^Italy"), "Italy")
    close_picker(page)

    page.reload()
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled(
        timeout=2000
    )
    page.get_by_text("One-way", exact=True).click(timeout=2000)
    expect(chip_remove(page, "LIS")).to_be_visible(timeout=1700)
    expect(page.locator("#search [name=end]")).to_have_value(end)
    search_with_destinations(
        page, mode="oneway", countries=["ES", "IT"], airports=["LIS"]
    )

    cities = page.locator("#oneway .city-head")
    lisbon = cities.get_by_text("Lisbon", exact=True)
    expect(lisbon).to_be_visible()
    chip_remove(page, "LIS").click()
    expect(chip_remove(page, "LIS")).to_have_count(0)
    search_with_destinations(page, mode="oneway", countries=["ES", "IT"], airports=[])
    expect(cities.get_by_text("Barcelona", exact=True)).to_be_visible()
    expect(lisbon).to_have_count(0)

    page.reload()
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled(
        timeout=2000
    )
    page.get_by_text("One-way", exact=True).click(timeout=2000)
    expect(chip_remove(page, "LIS")).to_have_count(0)
