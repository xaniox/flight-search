"""One-way results rendered from the real offline search."""

import re
from datetime import date, datetime, time, timedelta

import pytest
from fake_flights import FakeLeg, FakeResult, SegmentResult
from playwright.sync_api import Page, expect
from test_browser_search import ONE_PER_CITY, city_group, en_gb_date, money, sort_by

from flight_search import fli_api


@pytest.fixture
def oneway_results(monkeypatch, app_url: str, page: Page):
    """Rome has a cheap connection on day two and a faster direct flight."""
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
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

    monkeypatch.setattr(fli_api, "_search_results", detail)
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
    expect(trip).to_contain_text(en_gb_date(oneway_results))
    expect(trip).to_contain_text(re.compile(r"\b1 stop\b"), use_inner_text=True)
    expect(trip.get_by_text(re.compile(r"FRA 07:10.*MUC 08:10.*LH100"))).to_be_visible()
    expect(trip.get_by_text(re.compile(r"MUC 08:55.*CIA 10:25.*LH101"))).to_be_visible()
    expect(trip.get_by_text(re.compile(r"Connection MUC.*45m"))).to_be_visible()
    links = trip.get_by_role("link", name=re.compile(r"^Google Flights"))
    expect(links).to_have_count(1)
    expect(links.first).to_have_attribute(
        "href", re.compile(r"^https://www\.google\.com/travel/flights(?:[/?]|$)")
    )
    expect(
        trip.get_by_text(re.compile(r"nights|at destination|Length of stay"))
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
    sort_by(page, "Stops")
    expect(names).to_have_text(["Lisbon", "Rome"])
    expect(visible_cards.first).to_contain_text(
        re.compile(r"\b0 stops\b"), use_inner_text=True
    )
    sort_by(page, "Travel time")
    expect(names).to_have_text(["Rome", "Lisbon"])
    sort_by(page, "Price")
    sort_by(page, "Price")
    expect(names).to_have_text(["Rome", "Lisbon"])
    assert money(visible_cards.first.locator(".trip-heading .price").inner_text()) == 88
    assert money(minimum.inner_text()) == 41

    calls = []

    def record(request):
        if "/api/searches" in request.url:
            calls.append(request.url)

    page.on("request", record)
    rome.get_by_text(re.compile(r"^Show 1 more\b")).click()
    expect(visible_cards).to_have_count(2)
    assert calls == []


def test_empty_oneway_search_shows_a_status_and_hides_results(
    monkeypatch, page: Page, app_url: str
):
    monkeypatch.setattr(fli_api, "_search_results", lambda *args, **kwargs: [])
    page.goto(app_url)
    page.get_by_text("One-way", exact=True).click()
    page.get_by_role("button", name="Search flights").click()

    expect(page.get_by_role("status")).to_contain_text("No one-way flights found")
    expect(page.locator("#results")).to_be_hidden()


@pytest.fixture
def overnight_flight(monkeypatch, app_url: str, page: Page) -> date:
    """One one-way flight to Rome that leaves at 22:10 and lands at 01:25.

    The steps find their controls by id and class, not by text."""
    page.goto(app_url)
    submit = page.locator("#search button[type=submit]")
    expect(submit).to_be_enabled()
    day = date.fromisoformat(page.locator("#search [name=start]").input_value())
    page.locator(".mode-tabs button").first.click()
    page.locator("#search [name=end]").fill(day.isoformat())

    def detail(origins, destinations, travel_date, *_args, **_kwargs):
        if travel_date != day or "CIA" not in destinations:
            return []
        departure = datetime.combine(day, time(22, 10))
        leg = FakeLeg("FRA", "CIA", departure, 195, ("LH", "Lufthansa"), "200")
        return [SegmentResult([leg], price=41)]

    monkeypatch.setattr(fli_api, "_search_results", detail)
    submit.click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)
    return day


# The width at which `+1` first stands on another line than its arrival time,
# while the line narrows pixel by pixel; null if it never does.
SPLIT_WIDTH = """(line) => {
    const nodes = [];
    const walker = document.createTreeWalker(line, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) nodes.push(walker.currentNode);
    const text = nodes.map((node) => node.data).join('');
    const at = (index) => {
        for (const node of nodes) {
            if (index <= node.data.length) return [node, index];
            index -= node.data.length;
        }
    };
    const top = (start, end) => {
        const range = document.createRange();
        range.setStart(...at(start));
        range.setEnd(...at(end));
        return range.getBoundingClientRect().top;
    };
    const time = text.indexOf('01:25');
    const mark = text.indexOf('+1');
    for (let width = line.getBoundingClientRect().width; width > 40; width -= 1) {
        line.style.width = width + 'px';
        if (Math.abs(top(time, time + 5) - top(mark, mark + 2)) > 1) return width;
    }
    return null;
}"""


def test_a_one_way_card_marks_an_arrival_on_the_next_day(
    page: Page, overnight_flight: date
):
    """LOG-DECISION-24: 24-hour clock with ``+1`` for an arrival on the next
    day, ``24 Mar 2027``, ``€41`` and ``3h 15m``. On a narrow screen ``+1``
    never wraps away from the arrival time it belongs to."""
    card = page.locator("#oneway .trip").first
    expect(card).to_be_visible(timeout=3500)

    heading = card.locator(".trip-heading")
    expect(heading.locator("strong").first).to_have_text(en_gb_date(overnight_flight))
    expect(heading.locator("small")).to_have_text("0 stops")
    expect(heading.locator(".price")).to_have_text("€41")
    expect(card.get_by_role("heading", level=3)).to_have_text("Outbound · 3h 15m")
    expect(card.locator(".segments li")).to_have_text(
        "FRA 22:10 → CIA 01:25 +1 · Lufthansa LH200"
    )

    # Narrows the line, so it comes after the texts.
    line = card.locator(".segments li").first
    assert line.evaluate(SPLIT_WIDTH) is None
