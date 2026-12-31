"""Opening and sharing search results through the real browser and local cache."""

import re
import urllib.request
from datetime import date, timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from fake_flights import fake_detail_results
from fake_paid import KEY, SERPAPI_HOST, FakeHttp, serpapi_account
from market_compare_page import use_markets
from outbound_first_page import (
    choose_return,
    chosen_pair,
    open_outbound_first,
    outbound_cards,
)
from page_helpers import (
    filters_summary,
    open_app,
    request_estimate,
    submit_button,
)
from picker_controls import chips
from playwright.sync_api import Browser, Page, expect
from recorded_searches import recording
from results_page import (
    COMPLETE_PAIRS,
    SEARCH_RESULTS,
    area,
    checked,
    city_group,
    en_gb_date,
    flight_cards,
    search,
)

from flight_search.settings_file import ProviderSettings

LINKED_FLIGHT_MISSING = re.compile("The linked flight is")


@pytest.fixture
def accounts(monkeypatch):
    http = FakeHttp(outcomes={SERPAPI_HOST: serpapi_account(KEY, 30)})
    monkeypatch.setattr(urllib.request, "urlopen", http)
    return http


@pytest.fixture
def app_options(tmp_path, accounts):
    return {
        "cache_enabled": True,
        "cache_dir": tmp_path,
        "providers": {"serpapi": ProviderSettings(api_key=KEY)},
    }


def fields_of(page: Page) -> dict[str, str]:
    return {
        key: values[0] for key, values in parse_qs(urlsplit(page.url).query).items()
    }


def test_a_round_trip_link_and_reload_restore_results_with_an_editable_summary(
    page: Page, browser: Browser, app_url: str, monkeypatch, accounts
):
    """The shared result stays visible while the summary follows edits."""
    google = recording(monkeypatch)
    with page.expect_response("**/api/status"):
        open_app(page, app_url)
    with page.expect_response("**/api/status"):
        submit_button(page).click()
        expect(page.locator("#results")).to_be_visible(timeout=15_000)
    assert google.calls
    google.calls.clear()
    accounts.requests.clear()

    receiver = browser.new_page()
    try:
        receiver.goto(page.url)
        results = receiver.locator("#results")
        expect(results).to_be_visible(timeout=10_000)
        edit = receiver.get_by_role("button", name="Edit search", exact=True)
        expect(edit).to_be_visible()
        receiver.reload()
        expect(results).to_be_visible(timeout=10_000)
        expect(edit).to_be_visible()
        assert google.calls == []
        assert accounts.requests == []

        edit.click()
        expect(chips(receiver, "Origins")).to_have_text(["FRA"])
        filters_summary(receiver).click()
        adults = receiver.get_by_label("Adults", exact=True)
        initial = adults.input_value()
        adults.fill("3")
        receiver.get_by_label("Up to 1", exact=True).check()
        hint = receiver.get_by_text("Form changed – search again", exact=True)
        expect(hint).to_be_visible()
        receiver.get_by_role("button", name="Hide search").click()
        expect(submit_button(receiver)).to_be_hidden()
        expect(
            receiver.get_by_text(
                re.compile(r"Round trip.*3 adults.*Economy.*Up to 1 stop$")
            )
        ).to_be_visible()
        expect(hint).to_be_visible()

        edit.click()
        adults.fill(initial)
        receiver.get_by_role("group", name="Max. stops").get_by_label("Any").check()
        expect(hint).to_be_hidden()
        expect(results).to_be_visible()
    finally:
        receiver.close()


def test_a_reload_keeps_the_tab_and_the_chosen_pair(
    page: Page, browser: Browser, app_url: str, monkeypatch
):
    """The link itself names no tab: elsewhere it opens the complete pair."""
    recording(monkeypatch)
    open_outbound_first(page, app_url)
    outbound_cards(page).nth(1).click()
    choose_return(page, 1)
    pair = chosen_pair(page)

    page.reload()

    expect(checked(page.locator("#picker"))).to_have_count(2, timeout=10_000)
    expect(page.get_by_role("tab", name="Outbound first")).to_have_attribute(
        "aria-selected", "true"
    )
    assert chosen_pair(page) == pair
    shared = page.url

    outbound_cards(page).first.click()
    page.get_by_role("tab", name="Complete pairs").click()
    page.reload()
    expect(area(page, COMPLETE_PAIRS)).to_be_visible(timeout=10_000)

    page.get_by_role("tab", name="Outbound first").click()
    page.evaluate(
        "link => history.replaceState(history.state, '', link)",
        re.sub(r"(flight=.*?%2C)[^&]*", r"\1XX1%402027-01-01", shared),
    )
    page.reload()
    gone = page.get_by_text(LINKED_FLIGHT_MISSING)
    expect(gone).to_be_visible(timeout=10_000)

    receiver = browser.new_page()
    try:
        receiver.goto(shared)
        expect(checked(area(receiver, COMPLETE_PAIRS))).to_have_count(1, timeout=10_000)
    finally:
        receiver.close()


def test_a_cold_link_offers_to_search_and_an_invalid_link_marks_the_field(
    page: Page, app_url: str, monkeypatch
):
    """A missing answer leaves the form open, and an incomplete link names the field."""
    google = recording(monkeypatch)
    open_app(page, app_url)
    fields = fields_of(page)
    for name in ("adults", "cabin", "max_stops"):
        fields.pop(name, None)
    page.goto(f"{app_url}/?{urlencode(fields | {'flight': 'LH1@2027-01-01'})}")

    expect(page.get_by_text(re.compile("No cached results"))).to_be_visible()
    expect(page.get_by_text(LINKED_FLIGHT_MISSING)).to_have_count(0)
    expect(submit_button(page)).to_be_enabled()
    expect(request_estimate(page)).to_have_text(re.compile(r"≈ \d+ requests"))
    expect(chips(page, "Origins")).to_have_text(["FRA"])
    assert google.calls == []

    fields.pop("origin")
    page.goto(f"{app_url}/?{urlencode(fields)}")
    expect(page.locator("#error-origin")).to_be_visible()
    expect(page.locator("#results")).to_be_hidden()
    assert google.calls == []


@pytest.mark.parametrize("app_url", [{"per_city": 2}], indirect=True)
def test_a_oneway_link_marks_the_chosen_dated_flight_behind_the_comparison(
    page: Page, browser: Browser, app_url: str, monkeypatch
):
    """A chosen flight changes the common card and survives reopening the link."""
    use_markets(monkeypatch)
    recording(
        monkeypatch, lambda *args, **kwargs: fake_detail_results(*args, **kwargs)[:1]
    )
    open_app(page, app_url)
    start = date.fromisoformat(page.get_by_label("Start", exact=True).input_value())
    later = start + timedelta(days=1)
    fields = {
        "mode": "oneway",
        "start": start.isoformat(),
        "end": later.isoformat(),
        "origin": "FRA",
        "dest": "LIS",
        "adults": "2",
        "cabin": "BUSINESS",
    }
    search(page, f"{app_url}/?{urlencode(fields)}")
    lisbon = city_group(page, SEARCH_RESULTS, "Lisbon")
    assert "flight" not in fields_of(page)

    date_text = en_gb_date(later)
    rows = lisbon.get_by_role("button", name=re.compile(re.escape(date_text)))
    chosen = rows.and_(lisbon.locator("button[aria-pressed]")).first
    expect(chosen).to_be_visible()
    chosen.click()
    expect(chosen).to_have_attribute("aria-pressed", "true")
    flight = fields_of(page)["flight"]
    assert f"@{later.isoformat()}" in flight
    card = flight_cards(lisbon)
    expect(card).to_have_count(1)
    expect(card).to_contain_text(flight.split("@", 1)[0])
    expect(card).to_have_accessible_name(en_gb_date(later))

    receiver = browser.new_page()
    try:
        receiver.goto(f"{page.url}&compare=true")
        dialog = receiver.get_by_role("dialog", name="Market prices")
        expect(dialog).to_be_visible(timeout=10_000)
        expect(dialog.get_by_role("button", name="Start comparison")).to_be_enabled()
        dialog.get_by_role("button", name="Close", exact=True).click()

        restored = city_group(receiver, SEARCH_RESULTS, "Lisbon")
        restored_card = flight_cards(restored)
        expect(restored_card).to_be_in_viewport()
        expect(restored_card).to_contain_text(flight.split("@", 1)[0])
        expect(checked(restored)).to_contain_text(date_text)
        expect(
            restored_card.get_by_text(re.compile(r"2 adults.*Business"))
        ).to_be_in_viewport()
        assert fields_of(receiver)["flight"] == flight
        assert "compare" not in fields_of(receiver)

        receiver.get_by_role("button", name="Edit search", exact=True).click()
        receiver.get_by_label("End", exact=True).fill(
            (later + timedelta(days=1)).isoformat()
        )
        expect(receiver).not_to_have_url(re.compile(r"[?&]flight="))
        expect(checked(restored)).to_have_count(0)
    finally:
        receiver.close()


def test_a_partial_link_searches_the_rest_from_its_summary(
    page: Page, app_url: str, monkeypatch
):
    """Its button waits while the search runs, and a failure opens the form."""
    recording(monkeypatch)
    open_app(page, app_url)
    start = page.get_by_label("Start", exact=True).input_value()
    fields = {"mode": "oneway", "start": start, "end": start, "origin": "FRA"}
    search(page, f"{app_url}/?{urlencode({**fields, 'dest': 'LIS'})}")
    page.goto(f"{app_url}/?{urlencode({**fields, 'dest': 'LIS,PMI'})}")
    expect(
        page.get_by_text(re.compile("Cached results are incomplete"))
    ).to_be_visible()
    expect(page.get_by_role("form", name="Flight search")).to_be_hidden()
    state = {"status": "running", "total": 0}
    page.route(
        "**/api/searches", lambda route: route.fulfill(status=202, json={"id": "held"})
    )
    page.route("**/api/searches/held", lambda route: route.fulfill(json=state))

    submit_button(page).click()

    expect(submit_button(page)).to_be_disabled()
    state = {"status": "error", "error": "Stopped"}
    # The error stands in the form, so the form opens.
    expect(page.get_by_role("form", name="Flight search")).to_be_visible()
    expect(submit_button(page)).to_be_enabled()
