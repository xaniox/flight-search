"""The address mirrors the search form as a shareable link (design note P2, §5.3).

LOG-REQUIREMENT-18: after searching, the address carries the search so it can
be shared. LOG-DECISION-48: the address follows every saved edit through
``history.replaceState``. LOG-DECISION-20: an opened link fills the form, the
search starts only by a click. LOG-DECISION-62, -64, -65: link and saved form
share one query, with the names of the CLI options, lists separated by commas
and empty fields left out; a missing field is empty.
"""

import re
from datetime import date, timedelta
from urllib.parse import parse_qs, urlencode, urlparse

from picker_controls import chips, choose
from playwright.sync_api import Page, expect

KEY = "flight-search:roundtrip-search-input"
# A list in the address: commas, escaped or not.
COMMA = "(,|%2C)"


def submit_button(page: Page):
    return page.get_by_role("button", name="Search flights")


def open_form(page: Page, url: str) -> None:
    """Opens the form; every search gets a stub answer, none runs."""
    page.route(
        "**/api/searches",
        lambda route: route.fulfill(status=500, json={"error": "Search stub"}),
    )
    page.goto(url)
    expect(submit_button(page)).to_be_enabled()


def query(page: Page) -> dict[str, list[str]]:
    return parse_qs(urlparse(page.url).query, keep_blank_values=True)


def saved_query(page: Page, key: str = KEY) -> dict[str, list[str]]:
    return parse_qs(page.evaluate("key => localStorage.getItem(key)", key))


def watch_search_requests(page: Page) -> list:
    requests = []
    page.on(
        "request",
        lambda request: (
            requests.append(request) if "/api/searches" in request.url else None
        ),
    )
    return requests


def test_address_follows_the_form_without_new_history_entries(page: Page, app_url: str):
    open_form(page, app_url)
    expect(page).to_have_url(re.compile(r"[?&]mode=roundtrip(&|$)"))
    start = page.get_by_label("Start", exact=True).input_value()
    fields = query(page)
    assert fields["from"] == ["FRA"]
    assert fields["start"] == [start]
    assert fields["region"] == ["europe"]
    # Empty fields are left out, and the former names are gone.
    assert all(value for values in fields.values() for value in values), fields
    for name in ("home", "destination", "airline_codes", "airlines", "depart_after"):
        assert name not in fields, name
    entries = page.evaluate("history.length")

    page.locator("summary", has_text="More search filters").click()
    page.get_by_label("Max. nights").fill("3")
    expect(page).to_have_url(re.compile(r"[?&]max_nights=3(&|$)"))
    choose(page, "Home airports", "BCN", "BCN")
    expect(page).to_have_url(re.compile(rf"[?&]from=FRA{COMMA}BCN(&|$)"))

    assert page.evaluate("history.length") == entries
    page.route(
        "**/api/searches",
        lambda route: route.fulfill(status=400, json={"error": "Test answer"}),
    )
    with page.expect_response("**/api/searches"):
        submit_button(page).click()
    assert query(page)["mode"] == ["roundtrip"]
    assert query(page)["from"] == ["FRA,BCN"]
    assert query(page)["max_nights"] == ["3"]


def test_opened_link_fills_the_form_without_searching(page: Page, app_url: str):
    open_form(page, app_url)
    page.locator("summary", has_text="More search filters").click()
    choose(page, "Home airports", "BCN", "BCN")
    page.get_by_label("Max. nights").fill("3")
    page.get_by_label("Outbound after", exact=True).fill("09:00")
    expect(page).to_have_url(re.compile(r"[?&]depart_after=09(:|%3A)00(&|$)"))
    link = page.url

    other = page.context.browser.new_context()
    try:
        receiver = other.new_page()
        searches = watch_search_requests(receiver)
        open_form(receiver, link)

        expect(chips(receiver, "Home airports")).to_have_text(["FRA", "BCN"])
        expect(receiver.get_by_label("Max. nights")).to_have_value("3")
        expect(receiver.get_by_label("Outbound after", exact=True)).to_have_value(
            "09:00"
        )
        expect(receiver.locator(".request-estimate")).to_have_text(
            re.compile(r"≈ \d+ requests")
        )
        assert not searches
    finally:
        other.close()


def test_link_wins_over_the_saved_form_and_becomes_the_saved_form(
    page: Page, app_url: str
):
    open_form(page, app_url)
    page.locator("summary", has_text="More search filters").click()
    page.get_by_label("Max. nights").fill("4")
    expect(page).to_have_url(re.compile(r"[?&]max_nights=4(&|$)"))
    fields = query(page)
    fields["max_nights"] = ["2"]
    fields["min_nights"] = ["1"]

    page.goto(f"{app_url}/?{urlencode(fields, doseq=True)}")
    expect(submit_button(page)).to_be_enabled()

    expect(page.get_by_label("Min. nights")).to_have_value("1")
    expect(page.get_by_label("Max. nights")).to_have_value("2")
    saved = saved_query(page)
    assert (saved["min_nights"], saved["max_nights"]) == (["1"], ["2"])


def test_link_opens_its_mode_and_switching_the_mode_changes_the_address(
    page: Page, app_url: str
):
    open_form(page, app_url)
    start = page.get_by_label("Start", exact=True).input_value()
    end = page.get_by_label("End", exact=True).input_value()
    link = urlencode(
        [
            ("mode", "oneway"),
            ("from", "BCN"),
            ("start", start),
            ("end", end),
            ("countries", "IT"),
            ("depart_days", "fri"),
        ]
    )

    page.goto(f"{app_url}/?{link}")
    expect(submit_button(page)).to_be_enabled()

    expect(page.get_by_role("button", name="One-way")).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(chips(page, "Home airports")).to_have_text(["BCN"])
    expect(chips(page, "Destinations")).to_have_text(["Italy"])
    page.get_by_role("button", name="Round trip").click()
    expect(page).to_have_url(re.compile(r"[?&]mode=roundtrip(&|$)"))


def test_linked_past_start_date_stays_and_shows_its_error(page: Page, app_url: str):
    searches = watch_search_requests(page)
    open_form(page, app_url)
    start = page.get_by_label("Start", exact=True)
    minimum = date.fromisoformat(start.get_attribute("min"))
    past = (minimum - timedelta(days=3)).isoformat()
    fields = query(page)
    fields["start"] = [past]

    page.goto(f"{app_url}/?{urlencode(fields, doseq=True)}")
    expect(submit_button(page)).to_be_enabled()

    expect(start).to_have_value(past)
    expect(page.locator("#error-start")).to_have_text("Choose today or a later date.")
    assert not searches


def test_reload_keeps_the_mode_of_the_address_and_the_saved_entries(
    page: Page, app_url: str
):
    """LOG-DECISION-56: a reload of the mirrored address takes its mode from
    the address; the entries still come from storage."""
    searches = watch_search_requests(page)
    open_form(page, app_url)
    page.get_by_role("button", name="One-way").click()
    expect(page).to_have_url(re.compile(r"[?&]mode=oneway(&|$)"))
    choose(page, "Home airports", "BCN", "BCN")
    expect(page).to_have_url(re.compile(rf"[?&]from=FRA{COMMA}BCN(&|$)"))

    page.reload()
    expect(submit_button(page)).to_be_enabled()

    expect(page.get_by_role("button", name="One-way")).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(page).to_have_url(re.compile(r"[?&]mode=oneway(&|$)"))
    expect(chips(page, "Home airports")).to_have_text(["FRA", "BCN"])
    assert not searches


def test_field_missing_in_a_link_stays_empty(page: Page, app_url: str):
    """LOG-DECISION-62: the link gives the sender's form; the receiver's
    defaults do not fill what it leaves out."""
    searches = watch_search_requests(page)
    open_form(page, app_url)

    page.goto(f"{app_url}/?mode=roundtrip&from=BCN&countries=IT")
    expect(submit_button(page)).to_be_enabled()

    expect(chips(page, "Home airports")).to_have_text(["BCN"])
    expect(chips(page, "Destinations")).to_have_text(["Italy"])
    expect(page.get_by_label("Start", exact=True)).to_have_value("")
    expect(page.get_by_label("End", exact=True)).to_have_value("")
    expect(page.get_by_label("Max. nights")).to_have_value("")
    assert page.locator("[name=depart_days]:checked").count() == 0
    assert not searches
