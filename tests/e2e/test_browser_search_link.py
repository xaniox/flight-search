"""The address mirrors the search form as a shareable link.

After searching, the address carries the search so it can
be shared. The address follows every saved edit through
``history.replaceState``. An opened link fills the form, the
search starts only by a click. Link and saved form
share one query, with the names of the CLI options, lists separated by commas
and empty fields left out; a missing field is empty.
"""

import re
from urllib.parse import parse_qs, urlencode, urlparse

from page_helpers import (
    filters_summary,
    open_app,
    open_form,
    request_estimate,
    submit_button,
    watch_search_requests,
)
from picker_controls import chips, choose
from playwright.sync_api import Browser, Page, expect

# A list in the address: commas, escaped or not.
COMMA = "(,|%2C)"


def query(page: Page) -> dict[str, list[str]]:
    return parse_qs(urlparse(page.url).query, keep_blank_values=True)


def test_address_follows_the_form_without_new_history_entries(page: Page, app_url: str):
    open_form(page, app_url)
    expect(page).to_have_url(re.compile(r"[?&]mode=roundtrip(&|$)"))
    start = page.get_by_label("Start", exact=True).input_value()
    fields = query(page)
    assert fields["origin"] == ["FRA"]
    assert fields["start"] == [start]
    assert fields["region"] == ["europe"]
    # Empty fields are left out.
    assert all(value for values in fields.values() for value in values), fields
    entries = page.evaluate("history.length")

    filters_summary(page).click()
    page.get_by_label("Max. nights").fill("3")
    expect(page).to_have_url(re.compile(r"[?&]max_nights=3(&|$)"))
    choose(page, "Origins", "BCN", "BCN")
    expect(page).to_have_url(re.compile(rf"[?&]origin=FRA{COMMA}BCN(&|$)"))

    assert page.evaluate("history.length") == entries
    page.route(
        "**/api/searches",
        lambda route: route.fulfill(status=400, json={"error": "Test answer"}),
    )
    with page.expect_response("**/api/searches"):
        submit_button(page).click()
    assert query(page)["mode"] == ["roundtrip"]
    assert query(page)["origin"] == ["FRA,BCN"]
    assert query(page)["max_nights"] == ["3"]


def test_opened_link_fills_the_form_without_searching(
    page: Page, browser: Browser, app_url: str
):
    open_form(page, app_url)
    filters_summary(page).click()
    choose(page, "Origins", "BCN", "BCN")
    page.get_by_label("Max. nights").fill("3")
    page.get_by_label("Outbound after", exact=True).fill("09:00")
    expect(page).to_have_url(re.compile(r"[?&]depart_after=09(:|%3A)00(&|$)"))
    link = page.url

    other = browser.new_context()
    try:
        receiver = other.new_page()
        searches = watch_search_requests(receiver)
        open_form(receiver, link)

        expect(chips(receiver, "Origins")).to_have_text(["FRA", "BCN"])
        expect(receiver.get_by_label("Max. nights")).to_have_value("3")
        expect(receiver.get_by_label("Outbound after", exact=True)).to_have_value(
            "09:00"
        )
        expect(request_estimate(receiver)).to_have_text(re.compile(r"≈ \d+ requests"))
        assert not searches
    finally:
        other.close()


def test_link_opens_its_mode_and_wins_over_the_saved_form(page: Page, app_url: str):
    """The link of a mode fills its form and becomes its saved form, whatever
    was saved before; switching the mode changes the address."""
    open_form(page, app_url)
    page.get_by_role("button", name="One-way").click()
    choose(page, "Origins", "LIS", "LIS")
    expect(page).to_have_url(re.compile(rf"[?&]origin=FRA{COMMA}LIS(&|$)"))
    fields = query(page)
    assert fields["mode"] == ["oneway"]
    fields["origin"] = ["BCN"]
    del fields["region"]
    fields["countries"] = ["IT"]
    page.get_by_role("button", name="Round trip").click()
    expect(page).to_have_url(re.compile(r"[?&]mode=roundtrip(&|$)"))

    open_app(page, f"{app_url}/?{urlencode(fields, doseq=True)}")

    expect(page.get_by_role("button", name="One-way")).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(chips(page, "Origins")).to_have_text(["BCN"])
    expect(chips(page, "Destinations")).to_have_text(["Italy"])
    page.get_by_role("button", name="Round trip").click()
    expect(page).to_have_url(re.compile(r"[?&]mode=roundtrip(&|$)"))

    # Without a link the saved forms fill in.
    open_app(page, app_url)
    page.get_by_role("button", name="One-way").click()
    expect(chips(page, "Origins")).to_have_text(["BCN"])
    expect(chips(page, "Destinations")).to_have_text(["Italy"])


def test_reload_keeps_the_mode_of_the_address_and_the_saved_entries(
    page: Page, app_url: str
):
    """A reload of the mirrored address takes its mode from
    the address; the entries still come from storage."""
    searches = watch_search_requests(page)
    open_form(page, app_url)
    page.get_by_role("button", name="One-way").click()
    expect(page).to_have_url(re.compile(r"[?&]mode=oneway(&|$)"))
    choose(page, "Origins", "BCN", "BCN")
    expect(page).to_have_url(re.compile(rf"[?&]origin=FRA{COMMA}BCN(&|$)"))

    page.reload()
    expect(submit_button(page)).to_be_enabled()

    expect(page.get_by_role("button", name="One-way")).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(page).to_have_url(re.compile(r"[?&]mode=oneway(&|$)"))
    expect(chips(page, "Origins")).to_have_text(["FRA", "BCN"])
    assert not searches
