"""Compact flight cards of a round trip search (slice 3).

A card (``.trip``) in ``Fertige Paare`` and in ``Passende Rückflüge`` of
``Hinflug zuerst`` is no fold: it has no ``summary`` to click. Without a click
it shows the segments of both directions, each under a heading that starts with
``Hinflug`` or ``Rückflug`` (LOG-REQUIREMENT-08, LOG-REQUIREMENT-09). With
enough width the two directions stand side by side, else one below the other
(plan-oneway, ``Kompakte Flugkarten``).

Each card has three Google Flights buttons (LOG-REQUIREMENT-11), links that
open in a new tab, named ``Google Flights: Hinflug``, ``Google Flights:
Rückflug`` and ``Google Flights: Hin & zurück``. ``Hinflug`` and ``Rückflug``
open each one-way ticket, ``Hin & zurück`` the round trip. The URLs come from
the backend as today (LOG-DECISION-14): for a pair ``outbound_url``,
``return_url`` and ``booking_url``; for a return card the ``booking_url`` of
both options and the run's ``/booking`` endpoint for the chosen combination.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import Page, expect

BUTTONS = {
    "outbound": "Google Flights: Hinflug",
    "return": "Google Flights: Rückflug",
    "round": "Google Flights: Hin & zurück",
}


def search(page: Page, app_url: str) -> None:
    page.goto(app_url)
    submit = page.get_by_role("button", name="Flüge suchen")
    expect(submit).to_be_enabled()
    submit.click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)


def run_data(page: Page) -> dict:
    return page.evaluate(
        """async () => {
            const { storeKey } = await import('/assets/store.js');
            const app = document.querySelector('#app').__vue_app__;
            const store = app._context.provides[storeKey];
            const run = store.runs.roundtrip;
            return {
                url: run.url,
                pairs: run.data.pairs,
                options: run.data.outbound_choices.options,
                selected: store.view.selectedOutbound,
            };
        }"""
    )


def button(card, which: str):
    return card.get_by_role("link", name=BUTTONS[which], exact=True)


def hrefs(card) -> dict[str, str]:
    return {which: button(card, which).get_attribute("href") for which in BUTTONS}


def direction_heading(card, label: str):
    return card.get_by_role("heading", name=re.compile(f"^{label}"))


def first_return_card(page: Page, app_url: str):
    search(page, app_url)
    page.get_by_role("tab", name="Hinflug zuerst").click()
    card = page.locator("#returns > .trip").first
    expect(card).to_be_visible(timeout=2000)
    return card


def assert_compact(card) -> None:
    expect(card.locator("summary")).to_have_count(0)
    for label in ("Hinflug", "Rückflug"):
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


def test_a_return_card_shows_the_segments_of_both_directions_without_a_click(
    page: Page, app_url: str
):
    card = first_return_card(page, app_url)

    assert_compact(card)


def test_a_pair_card_has_three_google_flights_buttons_with_the_pair_links(
    page: Page, app_url: str
):
    search(page, app_url)
    cards = page.locator("#pairs .trip")
    expect(cards.first).to_be_visible(timeout=2000)

    for which in BUTTONS:
        expect(button(cards.first, which)).to_be_visible()
        expect(button(cards.first, which)).to_have_attribute("target", "_blank")
    shown = []
    for card in cards.all():
        if not card.is_visible():  # cards of a collapsed city group
            continue
        links = hrefs(card)
        assert len(set(links.values())) == 3
        shown.append((links["outbound"], links["return"], links["round"]))
    expected = [
        (pair["outbound_url"], pair["return_url"], pair["booking_url"])
        for pair in run_data(page)["pairs"]
    ]
    # Each card must carry the three links of exactly one pair, so a Rückflug
    # button with the URL of another pair is no triple of the payload.
    assert shown
    for triple in shown:
        assert expected.count(triple) == 1, triple
    assert len(set(shown)) == len(shown)


def test_a_return_card_has_three_google_flights_buttons_for_its_combination(
    page: Page, app_url: str
):
    card = first_return_card(page, app_url)

    for which in BUTTONS:
        expect(button(card, which)).to_be_visible()
        expect(button(card, which)).to_have_attribute("target", "_blank")
    links = hrefs(card)
    data = run_data(page)
    selected = data["selected"]
    assert links["outbound"] == data["options"][selected]["booking_url"]
    round_trip = urlparse(links["round"])
    assert round_trip.path == f"{data['url']}/booking"
    query = parse_qs(round_trip.query)
    assert query["outbound"] == [selected]
    (return_id,) = query["return"]
    assert links["return"] == data["options"][return_id]["booking_url"]


def test_with_enough_width_the_directions_stand_side_by_side(page: Page, app_url: str):
    page.set_viewport_size({"width": 1280, "height": 900})
    search(page, app_url)
    card = page.locator("#pairs .trip").first
    expect(card).to_be_visible(timeout=2000)

    outbound = direction_heading(card, "Hinflug").bounding_box()
    back = direction_heading(card, "Rückflug").bounding_box()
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
    outbound = direction_heading(card, "Hinflug").bounding_box()
    back = direction_heading(card, "Rückflug").bounding_box()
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
    ``Stopps``, ``keys.stops`` of the pair, as ``1 Stopp`` or ``n Stopps``."""
    search(page, app_url)
    cards = page.locator("#pairs .trip")
    expect(cards.first).to_be_visible(timeout=2000)
    pairs = run_data(page)["pairs"]

    def label(stops: int) -> str:
        return f"{stops} {'Stopp' if stops == 1 else 'Stopps'}"

    facts = sorted(cards.locator("small", has_text="Nächte").all_text_contents())
    assert facts == sorted(
        f"{pair['nights']} Nächte · {label(pair['keys']['stops'])}" for pair in pairs
    )


def test_a_return_card_counts_the_stops_of_both_flights(page: Page, app_url: str):
    """LOG-DECISION-110: a return card in ``Hinflug zuerst`` names the stops of
    outbound and return flight as ``1 Stopp`` or ``n Stopps``, like a pair card."""
    first_return_card(page, app_url)
    cards = page.locator("#returns > .trip")
    data = run_data(page)
    outbound = data["options"][data["selected"]]

    def label(stops: int) -> str:
        return f"{stops} {'Stopp' if stops == 1 else 'Stopps'}"

    assert cards.count()
    for card in cards.all():
        (return_id,) = parse_qs(urlparse(hrefs(card)["round"]).query)["return"]
        stops = outbound["stops"] + data["options"][return_id]["stops"]
        count = card.locator("small").filter(has_text=re.compile(r"Stopp|Segment"))
        expect(count).to_have_text(label(stops))
