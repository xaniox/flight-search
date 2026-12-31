"""One-way results rendered from the real offline search."""

import re
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import pytest
from fake_flights import fake_option, flight_leg, flight_option, use_provider
from outbound_first_page import PHONE
from page_helpers import bounds, open_app, submit_button, watch_search_requests
from playwright.sync_api import Page, expect
from results_page import (
    ONE_PER_CITY,
    SEARCH_RESULTS,
    checked,
    city_group,
    city_groups,
    en_gb_date,
    flight_cards,
    shown,
    sort_by,
)


@pytest.fixture
def oneway_results(monkeypatch, app_url: str, page: Page):
    """Rome has a cheap overnight connection on day two and a faster direct
    flight."""
    open_app(page, app_url)
    submit = submit_button(page)
    first_day = date.fromisoformat(page.locator("#search [name=start]").input_value())
    second_day = first_day + timedelta(days=1)
    page.get_by_text("One-way", exact=True).click(timeout=2500)
    page.locator("#search [name=end]").fill(second_day.isoformat())

    def detail(origins, destinations, travel_date, *_args, **_kwargs):
        assert tuple(origins) == ("FRA",)
        direct_departure = datetime.combine(travel_date, time(9, 15))
        rows = []
        if travel_date == first_day:
            if "CIA" in destinations:
                rows.append(fake_option("FRA", "CIA", 88, direct_departure, 0))
            if "LIS" in destinations:
                rows.append(fake_option("FRA", "LIS", 55, direct_departure, 0))
        elif travel_date == second_day and "CIA" in destinations:
            airline = ("LH", "Lufthansa")
            departure = datetime.combine(second_day, time(21, 40))
            legs = [
                flight_leg("FRA", "MUC", departure, 60, airline, "100"),
                flight_leg(
                    "MUC", "CIA", departure + timedelta(minutes=105), 90, airline, "101"
                ),
            ]
            rows.append(replace(flight_option(legs, price=41), duration=195))
        return rows

    use_provider(monkeypatch, detail)
    submit.click()
    return second_day


@ONE_PER_CITY
def test_oneway_card_shows_one_dated_flight_with_booking_and_segments(
    page: Page, oneway_results: date
):
    """The arrival after midnight carries ``+1``: without it the flight would
    seem to land on the day it leaves."""
    card = flight_cards(city_group(page, SEARCH_RESULTS, "Rome")).first

    expect(card).to_have_accessible_name(en_gb_date(oneway_results), timeout=3500)
    for text in (en_gb_date(oneway_results), "1 stop", "€41"):
        expect(card.get_by_text(text, exact=True)).to_be_visible()
    expect(card.get_by_role("heading")).to_have_text("Outbound · 3h 15m")
    expect(card.get_by_role("listitem")).to_have_text(
        [
            "FRA 21:40 → MUC 22:40 · Lufthansa LH100",
            "Connection MUC · 45m",
            "MUC 23:25 → CIA 00:55 +1 · Lufthansa LH101",
        ]
    )
    links = card.get_by_role("link", name=re.compile(r"^Google Flights"))
    expect(links).to_have_count(1)
    expect(links).to_have_attribute(
        "href", re.compile(r"^https://www\.google\.com/travel/flights(?:[/?]|$)")
    )
    expect(
        card.get_by_text(re.compile(r"nights|at destination|Length of stay"))
    ).to_have_count(0)


@ONE_PER_CITY
def test_oneway_sort_and_local_reveal_keep_the_city_minimum(
    page: Page, oneway_results: date
):
    groups = city_groups(page, SEARCH_RESULTS)
    rome = city_group(page, SEARCH_RESULTS, "Rome")
    cards = flight_cards(rome)

    def expect_order(*cities: str) -> None:
        expect(groups).to_have_count(len(cities), timeout=3500)
        for index, city in enumerate(cities):
            expect(groups.nth(index)).to_have_accessible_name(city)

    expect_order("Rome", "Lisbon")
    expect(cards).to_have_count(1)
    minimum = rome.get_by_text("from €41", exact=True)
    expect(minimum).to_be_visible()

    # Sorting reorders the cities by their first row but preserves the lowest
    # price in the city heading, regardless of criterion and direction.
    sort_by(page, "Stops")
    expect_order("Lisbon", "Rome")
    expect(cards.get_by_text("0 stops", exact=True)).to_be_visible()
    sort_by(page, "Travel time")
    expect_order("Rome", "Lisbon")
    sort_by(page, "Price")
    sort_by(page, "Price")
    expect_order("Rome", "Lisbon")
    expect(cards.get_by_text("€88", exact=True)).to_be_visible()
    expect(minimum).to_be_visible()

    requests = watch_search_requests(page)
    rome.get_by_role("button", name="Show 1 more").click()
    choices = rome.get_by_role("button", name=re.compile(r"€(?:41|88)")).and_(
        rome.locator("button[aria-pressed]")
    )
    expect(choices).to_have_count(2)
    expect(cards).to_have_count(1)
    flights = page.locator("#oneway")
    # Each city shows a flight, but only the one in the address has a check.
    expect(shown(rome)).to_contain_text("€88")
    expect(checked(flights)).to_have_count(0)
    # On a phone the card above the list grows by the second segment; Safari
    # has no scroll anchoring that would keep the clicked flight in place.
    page.set_viewport_size(PHONE)
    page.add_style_tag(content="* { overflow-anchor: none !important; }")
    cheaper = choices.filter(has_text="€41")
    cheaper.scroll_into_view_if_needed()
    top = bounds(cheaper)["y"]
    cheaper.click()
    for selection in (checked(flights), shown(rome)):
        expect(selection).to_contain_text("€41")
    expect(cards.get_by_text("€41", exact=True)).to_be_visible()
    assert abs(bounds(cheaper)["y"] - top) <= 2
    shown(city_group(page, SEARCH_RESULTS, "Lisbon")).click()
    expect(checked(flights)).to_contain_text("€55")
    expect(shown(rome)).to_contain_text("€41")
    expect(minimum).to_be_visible()
    assert requests == []


def test_empty_oneway_search_shows_a_status_and_hides_results(
    monkeypatch, page: Page, app_url: str
):
    use_provider(monkeypatch, lambda *args, **kwargs: [])
    open_app(page, app_url)
    page.get_by_text("One-way", exact=True).click()
    submit_button(page).click()

    expect(page.get_by_role("status")).to_contain_text("No one-way flights found")
    expect(page.locator("#results")).to_be_hidden()
    expect(submit_button(page)).to_be_visible()
