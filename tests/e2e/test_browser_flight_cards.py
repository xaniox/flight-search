"""Compact flight cards of a round trip search (slice 3).

A card (``.trip``) in ``Complete pairs`` and the combination ``#combination``
of ``Outbound first`` (design note P3) is no fold: it has no ``summary`` to click. Without a click
it shows the segments of both directions, each under a heading that starts with
``Outbound`` or ``Return`` (LOG-REQUIREMENT-08, LOG-REQUIREMENT-09). With
enough width the two directions stand side by side, else one below the other
(plan-oneway, ``Kompakte Flugkarten``).

Each card has three Google Flights buttons (LOG-REQUIREMENT-11), links that
open in a new tab, named ``Google Flights: Outbound``, ``Google Flights:
Return`` and ``Google Flights: Round trip``. ``Outbound`` and ``Return``
open each one-way ticket, ``Round trip`` the round trip. The URLs come from
the backend (LOG-DECISION-14): for a pair card and for the combination the
``booking_url`` of both options and the run's ``/booking`` endpoint for the
shown combination (design note P4).
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urljoin, urlparse

from outbound_first_page import BUTTONS, run_data, search, stop_label
from playwright.sync_api import Page, expect


def button(card, which: str):
    return card.get_by_role("link", name=BUTTONS[which], exact=True)


def hrefs(card) -> dict[str, str]:
    return {which: button(card, which).get_attribute("href") for which in BUTTONS}


def direction_heading(card, label: str):
    return card.get_by_role("heading", name=re.compile(f"^{label}"))


def combination_card(page: Page, app_url: str):
    search(page, app_url)
    page.get_by_role("tab", name="Outbound first").click()
    card = page.locator("#combination")
    expect(card).to_be_visible(timeout=2000)
    return card


def assert_compact(card) -> None:
    # The list of a date pair's other combinations (design note P4) is a fold
    # below the card; the card itself is none.
    expect(card.locator("summary:not(details.combinations > summary)")).to_have_count(0)
    for label in ("Outbound", "Return"):
        expect(direction_heading(card, label)).to_be_visible()
    segments = card.locator(".segments li")
    expect(segments.first).to_be_visible()
    for index in range(segments.count()):
        expect(segments.nth(index)).to_be_visible()


def test_a_pair_card_shows_the_segments_of_both_directions_without_a_click(
    page: Page, app_url: str
):
    search(page, app_url)
    card = page.locator("#pairs .trip").first
    expect(card).to_be_visible(timeout=2000)

    assert_compact(card)


def test_the_combination_shows_the_segments_of_both_directions_without_a_click(
    page: Page, app_url: str
):
    card = combination_card(page, app_url)

    assert_compact(card)


def test_a_pair_card_has_three_google_flights_buttons_for_its_combination(
    page: Page, app_url: str
):
    """Design note P4: a pair card shows one combination of its date pair;
    ``Outbound`` and ``Return`` open the one-way tickets of its two flights,
    ``Round trip`` asks the run's ``/booking`` for both, by their ids
    (LOG-DECISION-81, LOG-DECISION-88)."""
    search(page, app_url)
    cards = page.locator("#pairs .trip")
    expect(cards.first).to_be_visible(timeout=2000)

    for which in BUTTONS:
        expect(button(cards.first, which)).to_be_visible()
        expect(button(cards.first, which)).to_have_attribute("target", "_blank")
    data = run_data(page)
    shown = []
    for card in cards.all():
        if not card.is_visible():  # cards of a collapsed city group
            continue
        links = hrefs(card)
        round_trip = urlparse(links["round"])
        assert round_trip.path == f"{data['url']}/booking"
        query = parse_qs(round_trip.query)
        (outbound,) = query["outbound"]
        (return_id,) = query["return"]
        assert links["outbound"] == data["options"][outbound]["booking_url"]
        assert links["return"] == data["options"][return_id]["booking_url"]
        assert any(entry["id"] == return_id for entry in data["returns"][outbound])
        shown.append((outbound, return_id))
    assert shown
    assert len(set(shown)) == len(shown)
    response = page.request.get(
        urljoin(page.url, hrefs(cards.first)["round"]), max_redirects=0
    )
    assert response.status == 302


def test_with_enough_width_the_directions_stand_side_by_side(page: Page, app_url: str):
    page.set_viewport_size({"width": 1280, "height": 900})
    search(page, app_url)
    card = page.locator("#pairs .trip").first
    expect(card).to_be_visible(timeout=2000)

    outbound = direction_heading(card, "Outbound").bounding_box()
    back = direction_heading(card, "Return").bounding_box()
    assert abs(outbound["y"] - back["y"]) < 2
    assert back["x"] > outbound["x"] + outbound["width"]


def test_on_a_narrow_screen_the_directions_stack_and_all_buttons_fit(
    page: Page, app_url: str
):
    page.set_viewport_size({"width": 390, "height": 844})
    search(page, app_url)
    card = page.locator("#pairs .trip").first
    expect(card).to_be_visible(timeout=2000)

    assert_compact(card)
    outbound = direction_heading(card, "Outbound").bounding_box()
    back = direction_heading(card, "Return").bounding_box()
    assert back["y"] >= outbound["y"] + outbound["height"]
    for which in BUTTONS:
        expect(button(card, which)).to_be_visible()
        box = button(card, which).bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (
        "the page must not scroll sideways"
    )


def test_a_pair_card_counts_the_stops_the_sort_bar_sorts_by(page: Page, app_url: str):
    """LOG-DECISION-107: the card names the size the sort bar calls
    ``Stops``, the stops of the combination it shows (design note P4), as
    ``1 stop`` or ``n stops``."""
    search(page, app_url)
    cards = page.locator("#pairs .trip")
    expect(cards.first).to_be_visible(timeout=2000)
    data = run_data(page)
    options = data["options"]

    assert cards.count() > 1
    for card in cards.all():
        href = hrefs(card)["round"]
        query = parse_qs(urlparse(href).query)
        assert {"outbound", "return"} <= set(query), f"no combination named: {href}"
        (outbound,) = query["outbound"]
        (return_id,) = query["return"]
        (entry,) = [e for e in data["returns"][outbound] if e["id"] == return_id]
        stops = options[outbound]["stops"] + options[return_id]["stops"]
        assert entry["keys"]["stops"] == stops
        facts = card.locator(".trip-heading small").filter(has_text="nights")
        # The count stays `n stops`, also for 0 (no `direct`).
        expect(facts).to_have_text(re.compile(rf"\bnights · {stop_label(stops)}$"))
