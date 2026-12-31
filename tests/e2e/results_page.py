"""Reading the results of a search in browser tests.

The way to a card leads from the area of the results over the city to the
card: ``flight_cards(city_group(page, COMPLETE_PAIRS, "Rome"))``. A flight
card is an ``article`` named by its dates; a selectable flight of ``Outbound
first`` and a combination of a pair card are buttons with ``aria-pressed``.
A locator by role finds only what is shown: no card in a closed fold and
nothing of the hidden tab.
"""

from __future__ import annotations

import re
from datetime import date
from urllib.parse import parse_qs, urlparse

import pytest
from page_helpers import STATES, attribute, open_app, submit_button
from playwright.sync_api import Locator, Page, expect

COMPLETE_PAIRS = "Complete pairs"
OUTBOUND_FLIGHTS = "Outbound flights"
RETURN_FLIGHTS = "Return flights"
# All results; the one area of a one-way search.
SEARCH_RESULTS = "Search results"

ONE_PER_CITY = pytest.mark.parametrize("app_url", [{"per_city": 1}], indirect=True)
TWO_PER_CITY = pytest.mark.parametrize("app_url", [{"per_city": 2}], indirect=True)
PRICE = r"€([\d,]+(?:\.\d{2})?)"
BUTTONS = {
    "outbound": "Google Flights: Outbound",
    "return": "Google Flights: Return",
    "round": "Google Flights: Round trip",
}
# The button of a city group, also once nothing is left to search.
DEEP_SEARCH = re.compile("^(Deep search|Fully searched)")
MONTHS = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]


# Searching.


def search(page: Page, url: str, *, retry: bool = True, oneway: bool = False) -> None:
    """Open the app, start its search and wait for the results; ``retry`` as
    in ``open_app``."""
    open_app(page, url, retry=retry)
    if oneway:
        page.get_by_role("button", name="One-way", exact=True).click()
    submit_button(page).click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)


def show_one_card_per_city(page: Page) -> None:
    """Answer the run's snapshots with ``per_city`` 1, so the second date
    pair of each city folds away: the server confirms ``per_city`` date pairs
    per city and shows as many, and since one card holds a whole date pair
    only this gives a fold at the start."""

    def rewrite(route) -> None:
        response = route.fetch()
        body = response.json()
        if body.get("result") and "per_city" in body["result"]:
            body["result"]["per_city"] = 1
        route.fulfill(response=response, json=body)

    page.route(re.compile(r".*/api/searches/[^/]+$"), rewrite)


def last_result(page: Page) -> tuple[str, dict]:
    """The path and the result of the newest round-trip state the page polled
    since ``open_app``."""
    for response in reversed(STATES[page]):
        if response.ok:
            result = response.json().get("result") or {}
            if "outbound_choices" in result:
                return urlparse(response.url).path, result
    raise AssertionError("the page polled no round-trip result")


def run_data(page: Page) -> dict:
    """The run the page shows, as the server sent it, and the outbound flight
    of the combination in ``Outbound first`` (``None`` without one)."""
    url, result = last_result(page)
    choices = result["outbound_choices"]
    chosen = combination(page)
    return {
        "url": url,
        "pairs": result["pairs"],
        "options": choices["options"],
        "groups": choices["outbound_groups"],
        "returns": choices["returns_by_outbound"],
        "selected": shown_pair(chosen)[0] if chosen.count() else None,
    }


# Area, city, card.


def area(page: Page, name: str) -> Locator:
    """An area of the results by its name, one of the constants above."""
    if name == COMPLETE_PAIRS:
        return page.get_by_role("tabpanel", name=name, exact=True)
    region = page.get_by_role("region", name=name, exact=True)
    if name == RETURN_FLIGHTS:
        # On a narrow window they follow the chosen outbound flight, as a
        # group named by the line above them.
        nested = page.get_by_role("group", name=re.compile(r"^\d+ return flights? for"))
        return region.or_(nested)
    return region


def city_groups(page: Page, area_name: str) -> Locator:
    """The groups of all cities of an area, in the order of the page."""
    return (
        area(page, area_name)
        .get_by_role("group")
        .filter(has=page.get_by_role("button", name=DEEP_SEARCH))
    )


def city_group(page: Page, area_name: str, city: str) -> Locator:
    return area(page, area_name).get_by_role("group", name=city, exact=True)


def checked(scope: Locator) -> Locator:
    """The flights with a check: exactly those ``flight`` in the address names."""
    return scope.locator("button[aria-pressed=true]")


def shown(scope: Locator) -> Locator:
    """The flights the page shows in detail, also those it chose itself."""
    return scope.locator("button[aria-current=true]")


def flight_cards(scope: Locator) -> Locator:
    """The shown flight cards of an area or a city."""
    return scope.get_by_role("article")


def fold(group: Locator) -> Locator:
    """The fold ``n more`` of a city group."""
    return group.locator("details").filter(has_text=re.compile(r"\d+ more ·"))


def combination(page: Page) -> Locator:
    """The card of the chosen outbound and return flight of ``Outbound first``."""
    return page.get_by_role("article", name="Your combination", exact=True)


# The deep search of a city.


def deep_button(group: Locator) -> Locator:
    return group.get_by_role("button", name=re.compile("Deep search"))


def confirm_next(page: Page, group: Locator) -> None:
    """Start the deep search of the city's next pairs."""
    button = deep_button(group)
    expect(button).to_be_visible(timeout=2000)
    button.click()
    dialog = page.get_by_role("dialog")
    confirm = dialog.get_by_role("button", name=re.compile(r"Confirm next.*pairs"))
    expect(confirm).to_be_visible(timeout=2000)
    confirm.click()


def deep_search_notice(page: Page, city: str, mode: str = "Round trip") -> Locator:
    """The notice of the city's deep search in the run of ``mode``: its
    progress, then its outcome."""
    return page.get_by_role("group", name=f"Deep search {city} · {mode}", exact=True)


# The combinations of a pair card.


def combinations_list(card: Locator) -> Locator:
    """The fold of a pair card with every combination of its date pair."""
    return card.locator("details", has_text="combinations on this date pair")


def open_combinations(card: Locator) -> Locator:
    details = combinations_list(card)
    expect(details).to_have_count(1, timeout=2000)
    if details.get_attribute("open") is None:
        details.locator(":scope > summary").click()
    expect(details).to_have_attribute("open", "")
    return details


def choices(card: Locator) -> Locator:
    """The buttons that choose a combination of a pair card."""
    return combinations_list(card).locator("button[aria-pressed]")


# What a card shows.


def link(scope: Locator, which: str) -> Locator:
    """The Google Flights link of a card, ``which`` a key of ``BUTTONS``."""
    return scope.get_by_role("link", name=BUTTONS[which], exact=True)


def shown_pair(card: Locator) -> tuple[str, str]:
    """The ``(outbound id, return id)`` the card's round-trip link names."""
    href = attribute(link(card, "round"), "href")
    query = parse_qs(urlparse(href).query)
    assert {"outbound", "return"} <= set(query), f"no combination named: {href}"
    (outbound,) = query["outbound"]
    (back,) = query["return"]
    return outbound, back


def price_parts(scope: Locator) -> tuple[str, str]:
    """The total of the one price in ``scope`` and the mark below it, like
    ``('from €297', '+€4')`` or ``('€293', 'cheapest')``."""
    return (
        clean(scope.get_by_test_id("price").text_content() or ""),
        clean(scope.get_by_test_id("price-mark").text_content() or ""),
    )


def money(text: str) -> float:
    return float(re.sub(r"[^\d.]", "", text))


def clean(text: str) -> str:
    """A text with the no-break space of the currency format and any run of
    blanks turned into one blank."""
    return " ".join(text.replace("\xa0", " ").split())


def en_gb_date(day: date) -> str:
    """A date as the interface writes it, like ``24 Mar 2027``."""
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def stop_label(stops: int) -> str:
    return f"{stops} {'stop' if stops == 1 else 'stops'}"


def visible_segment_lines(card: Locator) -> int:
    """How many lines of its flights a card shows."""
    return card.locator("section").get_by_role("listitem").count()


def sort_by(page: Page, label: str) -> None:
    """Clicks a button of the sort bar; the first click on the active one
    turns its direction around."""
    page.get_by_role("group", name="Sort results").get_by_role(
        "button", name=label
    ).click()
