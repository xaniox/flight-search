"""One-way results rendered from the real offline search."""

import re
from datetime import date, datetime, time, timedelta

import pytest
from fake_flights import FakeLeg, FakeResult, SegmentResult
from playwright.sync_api import Page, expect
from test_browser_search import ONE_PER_CITY, city_group, money, sort_by

from flight_search import fli_api


@pytest.fixture
def oneway_results(monkeypatch, app_url: str, page: Page):
    """Rome has a cheap connection on day two and a faster direct flight."""
    page.goto(app_url)
    submit = page.get_by_role("button", name="Flüge suchen")
    expect(submit).to_be_enabled()
    first_day = date.fromisoformat(page.locator("#search [name=start]").input_value())
    second_day = first_day + timedelta(days=1)
    page.get_by_text("Einweg", exact=True).click(timeout=2500)
    page.locator("#search [name=end]").fill(second_day.isoformat())

    def detail(origins, destinations, travel_date, *_args, **_kwargs):
        assert tuple(origins) == ("FRA",)
        direct_departure = datetime.combine(travel_date, time(9, 15))
        rows = []
        if travel_date == first_day:
            if "CIA" in destinations:
                rows.append(FakeResult("FRA", "CIA", 88, direct_departure, 0))
            if "LIS" in destinations:
                rows.append(FakeResult("FRA", "LIS", 55, direct_departure, 0))
        elif travel_date == second_day and "CIA" in destinations:
            airline = ("LH", "Lufthansa")
            departure = datetime.combine(second_day, time(7, 10))
            legs = [
                FakeLeg("FRA", "MUC", departure, 60, airline, "100"),
                FakeLeg(
                    "MUC", "CIA", departure + timedelta(minutes=105), 90, airline, "101"
                ),
            ]
            option = SegmentResult(legs, price=41)
            option.duration = 195
            rows.append(option)
        return rows

    monkeypatch.setattr(fli_api, "detail_results", detail)
    submit.click()
    return second_day


@ONE_PER_CITY
@pytest.mark.parametrize("width", [390, 1280])
def test_oneway_card_shows_one_dated_flight_with_booking_and_segments(
    page: Page, width: int, oneway_results: date
):
    page.set_viewport_size({"width": width, "height": 850})
    rome = city_group(page, "#results", "Rome")
    trip = rome.locator(".trip:visible").first

    expect(trip).to_be_visible(timeout=3500)
    expect(trip).to_contain_text(oneway_results.strftime("%d.%m.%Y"))
    expect(trip).to_contain_text(re.compile(r"\b1 Stopp\b"), use_inner_text=True)
    expect(trip.get_by_text(re.compile(r"FRA 07:10.*MUC 08:10.*LH100"))).to_be_visible()
    expect(trip.get_by_text(re.compile(r"MUC 08:55.*CIA 10:25.*LH101"))).to_be_visible()
    expect(trip.get_by_text(re.compile(r"Umstieg MUC.*45 min"))).to_be_visible()
    links = trip.get_by_role("link", name=re.compile(r"^Google Flights"))
    expect(links).to_have_count(1)
    expect(links.first).to_have_attribute(
        "href", re.compile(r"^https://www\.google\.com/travel/flights(?:[/?]|$)")
    )
    expect(
        trip.get_by_text(re.compile(r"Nächte|am Ziel|Aufenthaltszeit"))
    ).to_have_count(0)


@ONE_PER_CITY
def test_oneway_sort_and_local_reveal_keep_the_city_minimum(
    page: Page, oneway_results: date
):
    results = page.locator("#results")
    names = results.locator(".city-head strong")
    rome = city_group(page, "#results", "Rome")
    visible_cards = rome.locator(".trip:visible")
    expect(names).to_have_text(["Rome", "Lisbon"], timeout=3500)
    expect(visible_cards).to_have_count(1)
    minimum = rome.locator(".city-head .price")
    assert money(minimum.inner_text()) == 41

    # Sorting reorders the cities by their first row but preserves the lowest
    # price in the city heading, regardless of criterion and direction.
    sort_by(page, "Stopps")
    expect(names).to_have_text(["Lisbon", "Rome"])
    expect(visible_cards.first).to_contain_text(
        re.compile(r"\b0 Stopps\b"), use_inner_text=True
    )
    sort_by(page, "Reisezeit")
    expect(names).to_have_text(["Rome", "Lisbon"])
    sort_by(page, "Preis")
    sort_by(page, "Preis")
    expect(names).to_have_text(["Rome", "Lisbon"])
    assert money(visible_cards.first.locator(".trip-heading .price").inner_text()) == 88
    assert money(minimum.inner_text()) == 41

    calls = []

    def record(request):
        if "/api/searches" in request.url:
            calls.append(request.url)

    page.on("request", record)
    rome.get_by_text(re.compile(r"^1 weitere\b")).click()
    expect(visible_cards).to_have_count(2)
    assert calls == []


def test_empty_oneway_search_shows_a_status_and_hides_results(
    monkeypatch, page: Page, app_url: str
):
    monkeypatch.setattr(fli_api, "detail_results", lambda *args, **kwargs: [])
    page.goto(app_url)
    page.get_by_text("Einweg", exact=True).click()
    page.get_by_role("button", name="Flüge suchen").click()

    expect(page.get_by_role("status")).to_contain_text("Keine Einwegflüge gefunden")
    expect(page.locator("#results")).to_be_hidden()
