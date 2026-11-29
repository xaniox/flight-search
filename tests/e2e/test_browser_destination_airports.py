"""The group "Flughäfen" in the destination picker of both browser modes.

LOG-DECISION-37: both web modes offer individual destination airports.
LOG-DECISION-02: they join the countries, each IATA code once.
LOG-DECISION-05 / LOG-DECISION-41: they are fetched alone per date (and
direction), not in the batches.
LOG-DECISION-22: an empty form takes them over from the other mode.
LOG-DECISION-90: ``add_dest`` of the config shows in the form.
"""

import re
from collections import Counter
from datetime import date, timedelta

import pytest
from fake_flights import fake_detail_results
from playwright.sync_api import Page, expect

from flight_search import fli_api
from flight_search.destinations import DestinationChoice

BROAD_TARGETS = {
    "destination": DestinationChoice(countries=frozenset({"ES", "IT"})),
}
CONFIGURED_TARGETS = {
    "destination": DestinationChoice(countries=frozenset({"ES"}), added_codes=("LIS",)),
}


@pytest.fixture
def leg_fetches(app_url, monkeypatch):
    """One-way leg fetches as (direction, day, sorted destination codes)."""
    fetches = []

    def record(origins, destinations, day, *args, **kwargs):
        if kwargs.get("return_date") is None:
            if tuple(origins) == ("FRA",):
                fetches.append(("out", day, tuple(sorted(destinations))))
            else:
                fetches.append(("ret", day, tuple(sorted(origins))))
        return fake_detail_results(origins, destinations, day, *args, **kwargs)

    monkeypatch.setattr(fli_api, "detail_results", record)
    return fetches


def choose_short_range(page: Page) -> date:
    start = date.fromisoformat(page.locator("#search [name=start]").input_value())
    page.locator("#search [name=end]").fill((start + timedelta(days=2)).isoformat())
    return start


def choose_airport(picker, code: str) -> None:
    picker.get_by_role("searchbox").fill(code)
    airport = picker.get_by_role("group", name="Flughäfen", exact=True).get_by_role(
        "checkbox", name=re.compile(rf"\b{code}\b")
    )
    expect(airport).to_be_visible(timeout=1700)
    airport.check(timeout=1500)


def chip_remove(picker, code: str):
    return picker.locator("summary").get_by_role(
        "button", name=re.compile(rf"\b{code}\b.*entfernen")
    )


def search_until_done(page: Page, app_url: str) -> None:
    """Start a search and wait until the server reports it finished."""
    with page.expect_response(
        lambda response: (
            response.request.method == "POST" and response.url.endswith("/api/searches")
        )
    ) as started:
        page.get_by_role("button", name="Flüge suchen").click()
    path = f"{app_url}/api/searches/{started.value.json()['id']}"
    for _ in range(100):
        if page.request.get(path).json()["status"] != "running":
            break
        page.wait_for_timeout(50)
    else:
        raise AssertionError(f"search did not finish: {path}")
    expect(page.locator("#results")).to_be_visible(timeout=4500)


def single_fetches(leg_fetches, codes):
    return Counter(fetch for fetch in leg_fetches if set(codes).intersection(fetch[2]))


@pytest.mark.parametrize("app_url", [BROAD_TARGETS], indirect=True)
@pytest.mark.parametrize("mode", ["Hin & zurück", "Einweg"])
def test_picker_adds_individual_airports_alongside_countries_in_both_modes(
    page: Page, app_url: str, leg_fetches, mode: str
):
    page.goto(app_url)
    expect(page.get_by_role("button", name="Flüge suchen")).to_be_enabled(timeout=2000)
    page.get_by_text(mode, exact=True).click(timeout=2000)
    start = choose_short_range(page)

    picker = page.locator("#destination-picker")
    picker.locator("summary").click()
    # BCN also belongs to the selected Spain; LIS comes from the catalogue
    # although Portugal is not selected.
    choose_airport(picker, "BCN")
    choose_airport(picker, "LIS")
    picker.locator("summary").click()
    expect(chip_remove(picker, "BCN")).to_be_visible(timeout=1700)
    expect(chip_remove(picker, "LIS")).to_be_visible(timeout=1700)
    search_until_done(page, app_url)

    expected_legs = (
        [("out", start), ("ret", start + timedelta(days=2))]
        if mode == "Hin & zurück"
        else [("out", start + timedelta(days=offset)) for offset in range(3)]
    )
    assert single_fetches(leg_fetches, {"BCN", "LIS"}) == Counter(
        (direction, day, (code,))
        for direction, day in expected_legs
        for code in ("BCN", "LIS")
    )
    # Italy and the other Spanish airport remain in the broad batch.
    for direction, day in expected_legs:
        assert (direction, day, ("CIA", "FCO", "PMI")) in leg_fetches


@pytest.mark.parametrize("app_url", [BROAD_TARGETS], indirect=True)
def test_empty_oneway_form_takes_over_individual_airports_from_roundtrip(
    page: Page, app_url: str, leg_fetches
):
    page.goto(app_url)
    expect(page.get_by_role("button", name="Flüge suchen")).to_be_enabled(timeout=2000)
    picker = page.locator("#destination-picker")
    picker.locator("summary").click()
    choose_airport(picker, "LIS")
    picker.locator("summary").click()

    page.get_by_text("Einweg", exact=True).click(timeout=2000)
    expect(chip_remove(picker, "LIS")).to_be_visible(timeout=1700)
    start = choose_short_range(page)
    search_until_done(page, app_url)

    assert single_fetches(leg_fetches, {"LIS"}) == Counter(
        ("out", start + timedelta(days=offset), ("LIS",)) for offset in range(3)
    )


@pytest.mark.parametrize("app_url", [CONFIGURED_TARGETS], indirect=True)
def test_configured_added_airport_is_shown_saved_fetched_alone_and_removable(
    page: Page, app_url: str, leg_fetches
):
    page.goto(app_url)
    expect(page.get_by_role("button", name="Flüge suchen")).to_be_enabled(timeout=2000)
    picker = page.locator("#destination-picker")
    expect(chip_remove(picker, "LIS")).to_be_visible(timeout=1700)

    page.get_by_text("Einweg", exact=True).click(timeout=2000)
    expect(chip_remove(picker, "LIS")).to_be_visible(timeout=1700)
    start = choose_short_range(page)
    # Editing the destination sends the picker's whole choice to the server.
    picker.locator("summary").click()
    picker.get_by_role("searchbox").fill("Italien")
    picker.get_by_role("checkbox", name=re.compile(r"Italien")).check(timeout=1500)
    picker.locator("summary").click()

    page.reload()
    expect(page.get_by_role("button", name="Flüge suchen")).to_be_enabled(timeout=2000)
    page.get_by_text("Einweg", exact=True).click(timeout=2000)
    expect(chip_remove(picker, "LIS")).to_be_visible(timeout=1700)
    search_until_done(page, app_url)

    assert single_fetches(leg_fetches, {"LIS"}) == Counter(
        ("out", start + timedelta(days=offset), ("LIS",)) for offset in range(3)
    )

    leg_fetches.clear()
    chip_remove(picker, "LIS").click()
    expect(chip_remove(picker, "LIS")).to_have_count(0)
    search_until_done(page, app_url)

    assert leg_fetches
    assert all("LIS" not in codes for _, _, codes in leg_fetches)
