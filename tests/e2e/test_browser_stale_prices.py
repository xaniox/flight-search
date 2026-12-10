"""A stale price shows its age on its card; a fresh one shows nothing.

The cache is on for these tests. A first search fills it, then the outbound
fetches of the first departure day and the return fetches of the second
return day are moved back two days, beyond the default ``stale_after`` of 24
hours; the second search reads them all. A card whose price is a round trip
takes the age of that round trip, the older of its two flights: a pair card,
a card of ``Outbound first`` (the round trip its price names, the cheapest)
and each return card of the chosen outbound. A one-way card takes the age
of its own flight; its test ages the fetches of the first day only.
A stale card shows an age pill beside its price, whose ``title`` and
accessible name carry the time the price was cached; every other card shows
none. The words of the age come from ``priceAge``
(``tests/js/price-age.test.js``).
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from time import monotonic, sleep
from urllib.parse import parse_qs, urljoin, urlparse

import pytest
from attributes import attribute
from cache_db import age
from outbound_first_page import (
    BUTTONS,
    last_result,
    open_all_folds,
    outbound_cards,
    outbound_ids_in_order,
    return_cards,
    run_data,
    search,
    watch_states,
)
from playwright.sync_api import Locator, Page, expect
from test_browser_search import en_gb_date

# A day and a clock time, as the cached time reads in the pill's title.
CACHED_TIME = re.compile(r"\b\d{1,2} [A-Z][a-z]{2} \d{2}:\d{2}\b")


@pytest.fixture
def app_options(tmp_path):
    return {"cache_enabled": True, "cache_dir": tmp_path / "cache"}


def finished_search(page: Page, app_url: str) -> dict:
    """Search from the form and wait until the run has ended."""
    search(page, app_url)
    path, _ = last_result(page)
    deadline = monotonic() + 15
    while monotonic() < deadline:
        state = page.request.get(urljoin(page.url, path)).json()
        if state["status"] != "running":
            assert state["status"] == "done", state
            return state["result"]
        sleep(0.05)
    raise AssertionError(f"search did not finish: {path}")


def finished_oneway_search(page: Page, app_url: str) -> str:
    """Search one-way from the form, wait until the run has ended and return
    its first day."""
    states = watch_states(page)
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    page.get_by_text("One-way", exact=True).click(timeout=2500)
    start = page.locator("#search [name=start]").input_value()
    seen = len(states)
    submit.click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)
    deadline = monotonic() + 15
    while monotonic() < deadline:
        if len(states) > seen:
            state = page.request.get(states[-1].url).json()
            if state["status"] != "running":
                assert state["status"] == "done", state
                return start
        sleep(0.05)
    raise AssertionError("one-way search did not finish")


def age_pill(card: Locator) -> Locator:
    return card.get_by_title(CACHED_TIME)


def assert_marked(card: Locator, stale: bool) -> None:
    pill = age_pill(card)
    if not stale:
        expect(pill).to_have_count(0)
        return
    expect(pill).to_have_count(1)
    expect(pill).to_be_visible()
    expect(pill).to_contain_text("2 days ago")
    expect(pill).to_have_attribute("aria-label", CACHED_TIME)


def test_only_a_card_with_a_stale_price_shows_its_age_with_the_cached_time(
    page: Page, app_url: str, app_options: dict
):
    start = finished_search(page, app_url)["query"]["start"]
    # Departures on Fridays, returns two days later: the second Sunday.
    late_return = (date.fromisoformat(start) + timedelta(days=9)).isoformat()
    for direction, day in (("out", start), ("ret", late_return)):
        age(
            app_options["cache_dir"],
            "direction = ? AND day = ?",
            (direction, day),
            by=timedelta(days=2),
        )

    finished_search(page, app_url)
    data = run_data(page)

    def stale(option_id: str) -> bool:
        return data["options"][option_id]["departure"][:10] in {start, late_return}

    def cheapest_return(outbound_id: str) -> str:
        entries = data["returns"][outbound_id]
        return min(entries, key=lambda entry: entry["keys"]["price"])["id"]

    def trip_stale(outbound_id: str) -> bool:
        return stale(outbound_id) or stale(cheapest_return(outbound_id))

    seen = set()
    cards = page.locator("#pairs .trip")
    expect(cards.first).to_be_visible(timeout=2000)
    for card in cards.all():
        if not card.is_visible():  # cards of a collapsed city group
            continue
        link = card.get_by_role("link", name=BUTTONS["round"], exact=True)
        query = parse_qs(urlparse(attribute(link, "href")).query)
        marked = stale(query["outbound"][0]) or stale(query["return"][0])
        assert_marked(card, marked)
        seen.add(marked)
    assert seen == {True, False}

    page.get_by_role("tab", name="Outbound first").click()
    expect(outbound_cards(page).first).to_be_visible(timeout=2000)
    open_all_folds(page)
    ids = outbound_ids_in_order(page)
    assert len(ids) == outbound_cards(page).count()
    for index, option_id in enumerate(ids):
        assert_marked(outbound_cards(page).nth(index), trip_stale(option_id))
    # Fresh outbounds whose cheapest round trip has a stale return are marked.
    assert any(trip_stale(i) and not stale(i) for i in ids)
    assert any(not trip_stale(i) for i in ids)

    # The returns of a stale outbound, of one with stale returns and of a
    # fresh one: the first outbound of each departure day.
    days = {}
    for index, option_id in enumerate(ids):
        days.setdefault(data["options"][option_id]["departure"][:10], index)
    assert len(days) == 3
    for index in days.values():
        outbound_id = ids[index]
        outbound_cards(page).nth(index).click()
        expect(return_cards(page)).to_have_count(len(data["returns"][outbound_id]))
        for entry, card in zip(
            data["returns"][outbound_id], return_cards(page).all(), strict=True
        ):
            assert_marked(card, stale(outbound_id) or stale(entry["id"]))


def test_a_oneway_card_shows_the_age_of_its_own_stale_flight(
    page: Page, app_url: str, app_options: dict
):
    start = finished_oneway_search(page, app_url)
    age(
        app_options["cache_dir"],
        "direction = 'out' AND day = ?",
        (start,),
        by=timedelta(days=2),
    )

    finished_oneway_search(page, app_url)

    stale_day = en_gb_date(date.fromisoformat(start))
    cards = page.locator("#results .trip")
    expect(cards.first).to_be_visible(timeout=2000)
    seen = set()
    for card in cards.all():
        if not card.is_visible():  # cards of a collapsed city group
            continue
        heading = card.locator(".trip-heading strong").first.inner_text()
        marked = heading == stale_day
        assert_marked(card, marked)
        seen.add(marked)
    assert seen == {True, False}
