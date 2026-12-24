"""The flight cards of ``Complete pairs``.

A card shows the flights of both directions without a click and links to
Google Flights: ``Outbound`` and ``Return`` open the one-way tickets,
``Round trip`` asks the run's ``/booking`` for the shown combination.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from page_helpers import attribute, bounds
from playwright.sync_api import Locator, Page, expect
from results_page import (
    BUTTONS,
    COMPLETE_PAIRS,
    area,
    flight_cards,
    link,
    run_data,
    search,
    shown_pair,
    stop_label,
)


def direction(card: Locator | Page, label: str) -> Locator:
    """The heading over the flights of one direction."""
    return card.get_by_role("heading", name=re.compile(f"^{label}"))


def test_a_pair_card_links_its_combination_and_counts_its_stops(
    page: Page, app_url: str
):
    """Each card links the two flights it shows, by their one-way tickets and
    as a round trip, and names the stops the sort bar calls ``Stops``."""
    search(page, app_url)
    cards = flight_cards(area(page, COMPLETE_PAIRS))
    data = run_data(page)

    shown = []
    for card in cards.all():
        for which in BUTTONS:
            expect(link(card, which)).to_be_visible()
            expect(link(card, which)).to_have_attribute("target", "_blank")
        outbound, back = shown_pair(card)
        round_trip = urlparse(attribute(link(card, "round"), "href"))
        assert round_trip.path == f"{data['url']}/booking"
        for which, flight in (("outbound", outbound), ("return", back)):
            expect(link(card, which)).to_have_attribute(
                "href", data["options"][flight]["booking_url"]
            )
        (entry,) = [e for e in data["returns"][outbound] if e["id"] == back]
        # The count stays `n stops`, also for 0 (no `direct`).
        expect(
            card.get_by_text(
                re.compile(rf"nights · {stop_label(entry['keys']['stops'])}$")
            )
        ).to_be_visible()
        shown.append((outbound, back))
    assert len(shown) > 1
    assert len(set(shown)) == len(shown)
    response = page.request.get(
        urljoin(page.url, attribute(link(cards.first, "round"), "href")),
        max_redirects=0,
    )
    assert response.status == 302


def test_a_pair_card_shows_both_directions_side_by_side_or_stacked_on_a_phone(
    page: Page, app_url: str
):
    page.set_viewport_size({"width": 1280, "height": 900})
    search(page, app_url)
    card = flight_cards(area(page, COMPLETE_PAIRS)).first

    def expect_flights_of_both_directions() -> None:
        for label in ("Outbound", "Return"):
            flights = card.locator("section").filter(has=direction(page, label))
            expect(flights.get_by_role("listitem").first).to_be_visible()

    expect_flights_of_both_directions()
    outbound = bounds(direction(card, "Outbound"))
    back = bounds(direction(card, "Return"))
    assert abs(outbound["y"] - back["y"]) < 2
    assert back["x"] > outbound["x"] + outbound["width"]

    page.set_viewport_size({"width": 390, "height": 844})

    expect_flights_of_both_directions()
    outbound = bounds(direction(card, "Outbound"))
    back = bounds(direction(card, "Return"))
    assert back["y"] >= outbound["y"] + outbound["height"]
    for which in BUTTONS:
        box = bounds(link(card, which))
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
