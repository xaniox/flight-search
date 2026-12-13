"""Every combination of a date pair in its card of ``Complete pairs``.

One card per date pair of a city, over all its airports.
Closed, it shows the first combination of the current sort;
``details.combinations`` lists all of them, as a matrix of
outbound flights by return flights or, beyond 3 returns or 6 outbounds and on
a window of at most 820 px, as a list. Each combination is a
``button[aria-pressed]``; a click shows it in the card, and
its ``Round trip`` link names both flights. The choice and the open list live in
the view.

The fake flights give every single-airport city two outbound flights
(07:10, 18:40) and two return flights (10:15, 20:05) per date pair; Rome has
two airports, so four of each.
"""

from __future__ import annotations

import base64
import re
from typing import Literal
from urllib.parse import parse_qs, urljoin, urlparse

import pytest
from attributes import attribute
from geometry import bounds
from outbound_first_page import BUTTONS, clean, price_parts, run_data
from playwright.sync_api import Locator, Page, ViewportSize, expect
from test_browser_search import (
    ONE_PER_CITY,
    city_group,
    money,
    open_filters,
    search,
    show_one_card_per_city,
    sort_by,
)

DESKTOP: ViewportSize = {"width": 1280, "height": 900}
# An iPhone Pro, the phone the app is checked on.
PHONE: ViewportSize = {"width": 402, "height": 874}
PRICE = r"€([\d,]+(?:\.\d{2})?)"
TIME = r"\b\d{2}:\d{2}\b"


def card_of(page: Page, city: str) -> Locator:
    card = city_group(page, "#pairs", city).locator(".trip").first
    expect(card).to_be_visible(timeout=2000)
    return card


def heading_dates(card: Locator) -> str:
    return card.locator(".trip-heading strong").first.inner_text()


def link(card: Locator, which: str) -> Locator:
    return card.locator(".booking-links").get_by_role(
        "link", name=BUTTONS[which], exact=True
    )


def shown_ids(card: Locator) -> tuple[str, str]:
    """The ``(outbound id, return id)`` of the card's round-trip link."""
    href = attribute(link(card, "round"), "href")
    query = parse_qs(urlparse(href).query)
    assert {"outbound", "return"} <= set(query), f"no combination named: {href}"
    (outbound,) = query["outbound"]
    (back,) = query["return"]
    return outbound, back


def combinations_list(card: Locator) -> Locator:
    return card.locator("details.combinations")


def open_combinations(card: Locator) -> Locator:
    details = combinations_list(card)
    expect(details).to_have_count(1, timeout=2000)
    if details.get_attribute("open") is None:
        details.locator(":scope > summary").click()
    expect(details).to_have_attribute("open", "")
    return details


def choices(card: Locator) -> Locator:
    return combinations_list(card).locator("button[aria-pressed]")


def total(scope: Locator) -> float:
    return money(scope.locator(".pricebox .total").first.inner_text())


def combinations_of(data: dict, outbound_id: str, return_id: str) -> list[dict]:
    """Every combination of the date pair of one shown combination, from the
    run's ``outbound_choices``: ``{out, ret, price, travel, stops}``."""
    (group,) = [g for g in data["groups"] if outbound_id in g["options"]]
    day = next(
        entry["date"]
        for entry in data["returns"][outbound_id]
        if entry["id"] == return_id
    )
    return [
        {"out": out, "ret": entry["id"], **entry["keys"]}
        for out in group["options"]
        for entry in data["returns"][out]
        if entry["date"] == day
    ]


def order_key(data: dict, combination: dict, first: str, descending=False):
    """The order of the cards' combinations: the sort key, then the price,
    then fewer stops, shorter travel, earlier outbound and earlier return,
    by local departure."""
    options = data["options"]
    sign = -1 if descending else 1
    return (
        sign * combination[first],
        combination["price"],
        combination["stops"],
        combination["travel"],
        options[combination["out"]]["departure"],
        options[combination["ret"]]["departure"],
    )


def pressed(card: Locator) -> Locator:
    return combinations_list(card).locator("button[aria-pressed=true]")


def unpressed(card: Locator) -> list[Locator]:
    """The combinations of a card not chosen now, each pinned by its place, so
    it stays the same button after a click."""
    buttons = choices(card)
    states = buttons.evaluate_all(
        "nodes => nodes.map(node => node.getAttribute('aria-pressed'))"
    )
    return [
        buttons.nth(index) for index, state in enumerate(states) if state == "false"
    ]


@ONE_PER_CITY
def test_a_card_counts_its_combinations_and_spans_their_prices(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    cards = page.locator("#pairs .trip")
    expect(cards.first).to_be_visible(timeout=2000)
    data = run_data(page)

    assert cards.count() > 1
    for card in cards.all():
        expected = combinations_of(data, *shown_ids(card))
        details = open_combinations(card)
        buttons = choices(card)
        prices = [total(button) for button in buttons.all()]
        summary = clean(details.locator(":scope > summary").inner_text())
        counted = re.match(r"\d+", summary)
        assert counted, summary
        count = int(counted.group())
        span = [money(amount) for amount in re.findall(PRICE, summary)][:2]
        cheapest = buttons.filter(has=card.page.locator(".pricebox .best")).count()

        assert len(prices) == count == len(expected), summary
        assert span == [min(prices), max(prices)], summary
        assert sorted(prices) == sorted(c["price"] for c in expected)
        # The summary counts the cheapest only when they tie.
        assert cheapest == prices.count(min(prices))
        if cheapest > 1:
            assert re.search(rf"\b{cheapest} cheapest\b", summary), summary
        else:
            assert "cheapest" not in summary, summary


def test_a_date_pair_with_one_combination_has_no_list_of_combinations(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    open_filters(page, app_url)
    # Only the evening flights are left: one combination per airport pair.
    page.get_by_label("Outbound after", exact=True).fill("15:00")
    page.get_by_label("Return after", exact=True).fill("15:00")
    page.get_by_role("button", name="Search flights").click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)
    lisbon = card_of(page, "Lisbon")
    rome = card_of(page, "Rome")
    data = run_data(page)

    assert len(combinations_of(data, *shown_ids(lisbon))) == 1
    expect(combinations_list(lisbon)).to_have_count(0)
    expect(lisbon.locator("button[aria-pressed]")).to_have_count(0)
    assert len(combinations_of(data, *shown_ids(rome))) == 4
    expect(combinations_list(rome)).to_have_count(1)


@ONE_PER_CITY
def test_choosing_a_cell_shows_its_combination_in_the_card(page: Page, app_url: str):
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    card = card_of(page, "Lisbon")
    data = run_data(page)
    before = shown_ids(card)
    open_combinations(card)
    table = combinations_list(card).get_by_role("table")
    expect(table).to_be_visible()
    cells = table.locator("button[aria-pressed]")
    expect(cells).to_have_count(4)
    expect(pressed(card)).to_have_count(1)
    minimum = min(total(cell) for cell in cells.all())
    # The card announces a choice: what is said, not its wording.
    live = card.locator("[aria-live=polite]")
    expect(live).to_have_count(1)
    expect(live).to_have_text("")

    cell = unpressed(card)[-1]
    price = total(cell)
    label = attribute(cell, "aria-label")
    cell.click()

    expect(cell).to_have_attribute("aria-pressed", "true")
    expect(pressed(card)).to_have_count(1)
    outbound, back = shown_ids(card)
    assert (outbound, back) != before
    options = data["options"]
    # The cell and the announcement name the times of both flights its
    # combination is made of.
    assert re.findall(TIME, label)[:2] == [
        options[outbound]["departure"][11:16],
        options[back]["departure"][11:16],
    ], label
    for departure in (options[outbound]["departure"], options[back]["departure"]):
        expect(live).to_contain_text(departure[11:16])
    announced = re.search(PRICE, live.text_content() or "")
    assert announced, live.text_content()
    assert money(announced.group()) == price
    (entry,) = [e for e in data["returns"][outbound] if e["id"] == back]
    assert entry["keys"]["price"] == price
    heading_total, below = price_parts(card.locator(".trip-heading"))
    assert money(heading_total) == price
    if price == minimum:
        assert below == "cheapest", below
    else:
        assert re.match(r"^\+€[\d,]+(?:\.\d{2})?$", below), below
        assert money(below) == pytest.approx(price - minimum)
    assert (
        link(card, "outbound").get_attribute("href") == options[outbound]["booking_url"]
    )
    assert link(card, "return").get_attribute("href") == options[back]["booking_url"]
    href = link(card, "round").get_attribute("href")
    assert urlparse(href).path == f"{data['url']}/booking"
    response = page.request.get(urljoin(page.url, href), max_redirects=0)
    assert response.status == 302


@ONE_PER_CITY
def test_the_card_shows_the_first_combination_of_the_sort_until_one_is_chosen(
    page: Page, app_url: str
):
    search(page, app_url)
    card = card_of(page, "Lisbon")
    data = run_data(page)
    every = combinations_of(data, *shown_ids(card))
    # The fake flights of a route share one duration, so
    # the price sort turned around tells the first of the sort apart.

    def first(descending: bool) -> tuple[str, str]:
        best = min(every, key=lambda c: order_key(data, c, "price", descending))
        return best["out"], best["ret"]

    assert shown_ids(card) == first(descending=False)
    sort_by(page, "Price")
    expect(link(card, "round")).not_to_have_attribute(
        "href", re.compile(re.escape(first(descending=False)[1])), timeout=2000
    )
    assert shown_ids(card) == first(descending=True)
    assert total(card.locator(".trip-heading")) == max(c["price"] for c in every)
    # ``from €…`` stays a lower bound of the city.
    head = city_group(page, "#pairs", "Lisbon").locator(".city-head .price")
    expect(head).to_have_text(
        re.compile(rf"^from €{min(c['price'] for c in every):g}$")
    )


@pytest.mark.parametrize("app_url", [{"per_city": 2}], indirect=True)
def test_a_chosen_combination_stays_across_sorts_folds_and_tabs(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    show_one_card_per_city(page)
    search(page, app_url)
    lisbon = city_group(page, "#pairs", "Lisbon")
    card = card_of(page, "Lisbon")
    dates = heading_dates(card)
    open_combinations(card)
    choice = unpressed(card)[-1]
    choice.click()
    expect(choice).to_have_attribute("aria-pressed", "true")
    chosen = shown_ids(card)

    # Price descending puts the other date pair of Lisbon first, so this card
    # moves into the fold and is drawn anew.
    sort_by(page, "Price")
    fold = lisbon.locator("details.more")
    expect(fold.locator(".trip-heading strong", has_text=dates)).to_have_count(
        1, timeout=2000
    )
    if fold.get_attribute("open") is None:
        fold.locator(":scope > summary").click()
    moved = lisbon.locator(".trip").filter(
        has=page.locator(".trip-heading strong", has_text=dates)
    )
    expect(moved).to_be_visible(timeout=2000)
    assert shown_ids(moved) == chosen
    expect(combinations_list(moved)).to_have_attribute("open", "")

    sort_by(page, "Price")
    page.get_by_role("tab", name="Outbound first").click()
    page.get_by_role("tab", name="Complete pairs").click()
    again = lisbon.locator(".trip").filter(
        has=page.locator(".trip-heading strong", has_text=dates)
    )
    expect(again).to_be_visible(timeout=2000)
    assert shown_ids(again) == chosen
    expect(combinations_list(again)).to_have_attribute("open", "")
    expect(pressed(again)).to_have_count(1)


@ONE_PER_CITY
def test_rome_with_two_airports_has_one_card_listing_every_combination(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    rome = city_group(page, "#pairs", "Rome")
    expect(rome.locator(".trip")).to_have_count(1, timeout=2000)
    card = card_of(page, "Rome")
    data = run_data(page)
    every = combinations_of(data, *shown_ids(card))
    airports = {data["options"][c["out"]]["legs"][-1]["destination"] for c in every}
    date_pairs = {
        (pair["city_key"], pair["depart_date"], pair["return_date"])
        for pair in data["pairs"]
    }
    cities = {pair["city_key"] for pair in data["pairs"]}

    assert airports == {"FCO", "CIA"}
    # Four returns are more than the matrix holds: the combinations form a list.
    open_combinations(card)
    expect(combinations_list(card).get_by_role("table")).to_have_count(0)
    expect(combinations_list(card).get_by_role("list")).to_be_visible()
    expect(choices(card)).to_have_count(len(every))
    expect(page.locator("#context")).to_have_text(
        f"{len(date_pairs)} flight pairs in {len(cities)} cities"
    )


def test_matrix_heads_name_the_airports_only_where_an_axis_mixes_them(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    open_filters(page, app_url)
    # Rome keeps its evening flights of both airports: a 2 × 2 matrix whose
    # axes mix FCO and CIA.
    page.get_by_label("Outbound after", exact=True).fill("15:00")
    page.get_by_label("Return after", exact=True).fill("15:00")
    page.get_by_role("button", name="Search flights").click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)
    card = card_of(page, "Rome")
    open_combinations(card)
    table = combinations_list(card).get_by_role("table")
    expect(table).to_be_visible()
    heads = table.locator("thead th:not(:first-child), tbody th")
    expect(heads).to_have_count(4)

    for head in heads.all():
        text = head.inner_text()
        assert re.search(r"\b(FCO|CIA)\b", text), text
        assert "FRA" in text, text


@ONE_PER_CITY
def test_matrix_heads_of_one_airport_name_no_airport(page: Page, app_url: str):
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    card = card_of(page, "Lisbon")
    open_combinations(card)
    table = combinations_list(card).get_by_role("table")
    expect(table).to_be_visible()
    heads = table.locator("thead th:not(:first-child), tbody th")
    expect(heads).to_have_count(4)

    for head in heads.all():
        text = head.inner_text()
        assert not re.search(r"\b(FRA|LIS)\b", text), text


# The 820-px boundary between matrix and list, and a phone.
@ONE_PER_CITY
@pytest.mark.parametrize(
    ("width", "layout"), [(820, "list"), (821, "table"), (390, "list")]
)
def test_up_to_820_px_the_combinations_form_a_list(
    page: Page, app_url: str, width: int, layout: Literal["list", "table"]
):
    page.set_viewport_size({"width": width, "height": 900})
    search(page, app_url)
    card = card_of(page, "Lisbon")
    open_combinations(card)
    other = "table" if layout == "list" else "list"

    expect(combinations_list(card).get_by_role(layout)).to_be_visible()
    expect(combinations_list(card).get_by_role(other)).to_have_count(0)
    expect(choices(card)).to_have_count(4)


def text_outside_its_card(cards: Locator) -> list[str]:
    """Texts inside ``cards`` whose box leaves their card."""
    return cards.evaluate_all(
        """cards => cards.flatMap(card => {
            const outer = card.getBoundingClientRect();
            const walker = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
            const out = [];
            for (let text = walker.nextNode(); text; text = walker.nextNode()) {
                if (!text.textContent.trim()) continue;
                const range = document.createRange();
                range.selectNodeContents(text);
                for (const box of range.getClientRects()) {
                    if (box.left < outer.left - 0.5 || box.right > outer.right + 0.5)
                        out.push(text.textContent.trim());
                }
            }
            return out;
        })"""
    )


@ONE_PER_CITY
def test_on_a_phone_no_text_of_the_combinations_runs_out_of_its_card(
    page: Page, app_url: str
):
    page.set_viewport_size(PHONE)
    search(page, app_url)
    cards = page.locator("#pairs .group-list > .trip")
    expect(cards.first).to_be_visible(timeout=2000)
    for card in cards.all():
        open_combinations(card)

    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert text_outside_its_card(cards) == []
    for card in cards.all():
        box = bounds(card)
        assert box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"], box


def with_a_stop_on_the_evening_outbound(route) -> None:
    """Answer the run's snapshots with a connection in Madrid on Lisbon's
    evening outbound flight, so its combinations show one more segment."""
    response = route.fetch()
    body = response.json()
    choices_ = (body.get("result") or {}).get("outbound_choices")
    if choices_:
        for group in choices_["outbound_groups"]:
            for flight_id in group["options"]:
                flight = choices_["options"][flight_id]
                leg = flight["legs"][0]
                # Departures read like `2026-12-18T18:40:00`.
                if leg["destination"] != "LIS" or leg["departure"][11:16] != "18:40":
                    continue
                first = {**leg, "destination": "MAD", "flight_number": "4711"}
                second = {**leg, "origin": "MAD", "flight_number": "4712"}
                flight["legs"] = [first, second]
                flight["layovers"] = [{"airport": "MAD", "minutes": 60}]
                flight["segments"] = 2
                flight["stops"] = 1
    route.fulfill(response=response, json=body)


@ONE_PER_CITY
def test_a_clicked_cell_stays_in_place_when_the_card_above_it_grows(
    page: Page, app_url: str
):
    page.set_viewport_size({"width": 1280, "height": 720})
    page.route(
        re.compile(r".*/api/searches/[^/]+$"), with_a_stop_on_the_evening_outbound
    )
    search(page, app_url)
    # Without the browser's scroll anchoring the page itself must keep the
    # cell in place, as Safari needs it.
    page.add_style_tag(content="* { overflow-anchor: none !important; }")
    card = card_of(page, "Lisbon")
    open_combinations(card)
    data = run_data(page)
    evening = next(
        flight_id
        for flight_id, flight in data["options"].items()
        if len(flight["legs"]) == 2
    )
    table = combinations_list(card).get_by_role("table")
    expect(table).to_be_visible()
    lines = card.locator(".trip-segments .segments li")
    before_lines = lines.count()
    cell = next(
        cell
        for cell in unpressed(card)
        if re.findall(TIME, attribute(cell, "aria-label"))[0]
        == data["options"][evening]["departure"][11:16]
    )
    cell.evaluate("node => node.scrollIntoView({ block: 'center' })")
    top = bounds(cell)["y"]

    cell.click()

    expect(cell).to_have_attribute("aria-pressed", "true")
    # The second leg and the line `Connection MAD · 1h` between both legs.
    expect(lines).to_have_count(before_lines + 2)
    assert abs(bounds(cell)["y"] - top) <= 2


@ONE_PER_CITY
def test_the_combination_matrix_wears_the_frame_of_the_price_matrix(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    card = card_of(page, "Lisbon")
    open_combinations(card)
    combinations = combinations_list(card).get_by_role("table")
    prices = page.get_by_role("table", name="Price matrix")
    expect(combinations).to_be_visible()
    expect(prices).to_be_visible(timeout=2500)

    frame = """table => {
        const style = getComputedStyle(table);
        const first = getComputedStyle(table.querySelector('th'));
        return [style.borderSpacing, style.fontVariantNumeric, first.position];
    }"""
    for table in (combinations, prices):
        expect(table).to_have_class(re.compile(r"\bmatrix-table\b"))
    assert combinations.evaluate(frame) == prices.evaluate(frame)
    assert combinations.evaluate(frame)[2] == "sticky"
    # The table is as wide as its cells, not as the card.
    width = bounds(combinations)["width"]
    assert width < bounds(card)["width"] - 100, width


def without_combinations_of(*cities: str):
    """Answer the run's snapshots without the outbound groups of ``cities``,
    as if the run listed no combination of their date pairs."""

    def rewrite(route) -> None:
        response = route.fetch()
        body = response.json()
        choices_ = (body.get("result") or {}).get("outbound_choices")
        if choices_:
            choices_["outbound_groups"] = [
                group
                for group in choices_["outbound_groups"]
                if group["city"] not in cities
            ]
        route.fulfill(response=response, json=body)

    return rewrite


def shown_links(card: Locator) -> tuple[str, str, str]:
    outbound, back, round_trip = (
        attribute(link(card, which), "href")
        for which in ("outbound", "return", "round")
    )
    return outbound, back, round_trip


@ONE_PER_CITY
def test_confirmed_pairs_without_combinations_stay_choosable_with_their_own_links(
    page: Page, app_url: str
):
    """Never drop a confirmed pair silently. Rome confirms one pair per airport pair
    of its date pair; without combinations in ``outbound_choices`` each of
    them is listed and chosen with the links of its pair, no ``/booking``
    link. A single pair stays without a list."""
    page.set_viewport_size(DESKTOP)
    page.route(
        re.compile(r".*/api/searches/[^/]+$"), without_combinations_of("Rome", "Lisbon")
    )
    search(page, app_url)
    data = run_data(page)

    def triples(city: str) -> list[tuple[str, str, str]]:
        return [
            (pair["outbound_url"], pair["return_url"], pair["booking_url"])
            for pair in data["pairs"]
            if pair["city"] == city
        ]

    rome = card_of(page, "Rome")
    expected = triples("Rome")
    assert len(expected) > 1
    open_combinations(rome)
    buttons = choices(rome)
    expect(buttons).to_have_count(len(expected))
    seen = set()
    for index in range(len(expected)):
        button = buttons.nth(index)
        button.click()
        expect(button).to_have_attribute("aria-pressed", "true")
        links = shown_links(rome)
        assert not urlparse(links[2]).path.startswith("/api/searches"), links
        seen.add(links)
    assert seen == set(expected)

    lisbon = card_of(page, "Lisbon")
    expect(combinations_list(lisbon)).to_have_count(0)
    assert [shown_links(lisbon)] == triples("Lisbon")


def cell_of(button: Locator) -> Locator:
    """The table cell of a combination button."""
    return button.locator("xpath=ancestor::td[1]")


@ONE_PER_CITY
def test_a_click_anywhere_in_a_matrix_cell_chooses_it(page: Page, app_url: str):
    """The whole cell chooses its combination, also near its upper and lower
    edge (3 px inside)."""
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    card = card_of(page, "Lisbon")
    open_combinations(card)
    expect(combinations_list(card).get_by_role("table")).to_be_visible()
    first, *_, last = unpressed(card)

    for button, edge in ((last, "top"), (first, "bottom")):
        box = bounds(cell_of(button))
        y = box["y"] + 3 if edge == "top" else box["y"] + box["height"] - 3
        page.mouse.click(box["x"] + box["width"] / 2, y)
        expect(button).to_have_attribute("aria-pressed", "true")


# The outer ring of an element's screenshot, decoded in the page.
RING = """async ([png, width]) => {
    const image = new Image();
    image.src = 'data:image/png;base64,' + png;
    await image.decode();
    const canvas = document.createElement('canvas');
    canvas.width = image.width;
    canvas.height = image.height;
    const context = canvas.getContext('2d');
    context.drawImage(image, 0, 0);
    const { data } = context.getImageData(0, 0, image.width, image.height);
    const ring = [];
    for (let y = 0; y < image.height; y += 1)
        for (let x = 0; x < image.width; x += 1) {
            const edge = Math.min(x, y, image.width - 1 - x, image.height - 1 - y);
            if (edge >= width) continue;
            const at = (y * image.width + x) * 4;
            ring.push([data[at], data[at + 1], data[at + 2]]);
        }
    return ring;
}"""


def ring(page: Page, element: Locator, width: int = 2) -> list[list[int]]:
    png = base64.b64encode(element.screenshot(animations="disabled")).decode()
    return page.evaluate(RING, [png, width])


def differing(one: list[list[int]], other: list[list[int]]) -> int:
    """How many pixels of two rings of the same size differ visibly."""
    assert len(one) == len(other)
    return sum(
        1
        for a, b in zip(one, other, strict=True)
        if max(abs(x - y) for x, y in zip(a, b, strict=True)) > 16
    )


@ONE_PER_CITY
def test_the_chosen_matrix_cell_keeps_its_frame_under_the_pointer(
    page: Page, app_url: str
):
    """The chosen cell has a 2-px
    frame, and the pointer over it does not paint it away. The oracle is the
    outer 2 px of the cell as drawn, not a CSS rule."""
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    card = card_of(page, "Lisbon")
    open_combinations(card)
    expect(combinations_list(card).get_by_role("table")).to_be_visible()
    chosen = unpressed(card)[-1]
    page.mouse.move(0, 0)
    unchosen = ring(page, cell_of(chosen))
    chosen.click()
    expect(chosen).to_have_attribute("aria-pressed", "true")

    page.mouse.move(0, 0)
    resting = ring(page, cell_of(chosen))
    box = bounds(chosen)
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    hovered = ring(page, cell_of(chosen))

    # The frame sets the cell apart from itself before the choice... The
    # screenshot rounds the cell's fractional box outward, so the outer pixel
    # of the ring can be the neighbouring grid line: measured 357 of 732 on
    # macOS, 488 of 720 on Linux.
    assert differing(resting, unchosen) > len(resting) // 3
    # ...and stays as it is under the pointer.
    assert differing(hovered, resting) == 0


def test_a_cell_of_mixed_airports_names_them(page: Page, app_url: str):
    """Where an
    axis mixes airports, the name of a cell and the announcement name the
    airports of that axis, so the four Rome cells of the same times differ
    for a screen reader."""
    page.set_viewport_size(DESKTOP)
    open_filters(page, app_url)
    # Rome keeps its evening flights of both airports.
    page.get_by_label("Outbound after", exact=True).fill("15:00")
    page.get_by_label("Return after", exact=True).fill("15:00")
    page.get_by_role("button", name="Search flights").click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)
    card = card_of(page, "Rome")
    open_combinations(card)
    expect(combinations_list(card).get_by_role("table")).to_be_visible()
    cells = choices(card)
    expect(cells).to_have_count(4)
    options = run_data(page)["options"]
    live = card.locator("[aria-live=polite]")

    def names_both(text: str, there: str, home: str) -> None:
        going, _, coming = text.partition("return")
        assert there in going and home in coming, text
        assert ({"FCO", "CIA"} - {there}).pop() not in going, text

    for index in range(4):
        cell = cells.nth(index)
        cell.click()
        expect(cell).to_have_attribute("aria-pressed", "true")
        outbound, back = shown_ids(card)
        there = options[outbound]["legs"][-1]["destination"]
        home = options[back]["legs"][0]["origin"]
        names_both(attribute(cell, "aria-label"), there, home)
        expect(live).to_contain_text(home)
        names_both(live.text_content() or "", there, home)


@ONE_PER_CITY
def test_a_cell_of_one_airport_names_no_airport(page: Page, app_url: str):
    """Without mixed airports the name of a cell stays as it is, times and
    price only."""
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    card = card_of(page, "Lisbon")
    open_combinations(card)
    cells = combinations_list(card).get_by_role("table").locator("button[aria-pressed]")
    expect(cells).to_have_count(4)

    for label in [attribute(cell, "aria-label") for cell in cells.all()]:
        assert len(re.findall(TIME, label)) == 2, label
        assert not re.search(r"\b(FRA|LIS)\b", label), label


@ONE_PER_CITY
def test_the_card_keeps_its_height_between_cheapest_and_a_surcharge(
    page: Page, app_url: str
):
    """Choosing between the cheapest combination and one
    with a surcharge swaps `cheapest` and `+€n` below the price in the card's
    heading; the heading keeps its height and what follows it stays in place
    (0.5 px)."""
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    card = card_of(page, "Lisbon")
    open_combinations(card)
    expect(combinations_list(card).get_by_role("table")).to_be_visible()
    heading = card.locator(".trip-heading")
    segments = card.locator(".trip-segments")

    def layout() -> tuple[float, float]:
        top = bounds(card)["y"]
        return (
            bounds(heading)["height"],
            bounds(segments)["y"] - top,
        )

    states = choices(card).evaluate_all(
        "nodes => nodes.map(node => node.getAttribute('aria-pressed'))"
    )
    cheapest = choices(card).nth(states.index("true"))
    assert price_parts(heading)[1] == "cheapest"
    before = layout()

    surcharge = unpressed(card)[-1]
    surcharge.click()
    expect(surcharge).to_have_attribute("aria-pressed", "true")
    assert price_parts(heading)[1].startswith("+€")
    dearer = layout()
    cheapest.click()
    expect(cheapest).to_have_attribute("aria-pressed", "true")
    back = layout()

    # (heading height, top of the segments in the card) for each choice.
    assert dearer == pytest.approx(before, abs=0.5), (before, dearer)
    assert back == pytest.approx(before, abs=0.5), (before, back)


@ONE_PER_CITY
def test_the_outbound_heads_stay_on_top_when_the_matrix_scrolls_sideways(
    page: Page, app_url: str
):
    """With a larger base font the combination matrix
    runs wider than its card and scrolls sideways; the sticky heads of the
    outbound flights stay above the cells and take the clicks on them
    (32 px base font, twice the default, at 821 px)."""
    page.set_viewport_size({"width": 821, "height": 900})
    search(page, app_url)
    page.add_style_tag(content=":root { font-size: 32px !important; }")
    card = card_of(page, "Lisbon")
    open_combinations(card)
    table = combinations_list(card).get_by_role("table")
    expect(table).to_be_visible()
    wrapper = table.locator("xpath=ancestor::div[contains(@class,'matrix-scroll')][1]")
    overflow = wrapper.evaluate("node => node.scrollWidth - node.clientWidth")
    assert overflow > 40, f"the matrix must scroll sideways, overflow {overflow}"
    table.evaluate("node => node.scrollIntoView({ block: 'center' })")
    wrapper.evaluate("node => { node.scrollLeft = node.scrollWidth; }")

    heads = table.locator("tbody th")
    expect(heads).to_have_count(2)
    for head in heads.all():
        box = bounds(head)
        assert 0 <= box["y"] and box["y"] + box["height"] <= 900, box
        middle = box["y"] + box["height"] / 2
        # The centre and, where the scrolled cells pass below the head, a
        # point 4 px inside its right edge.
        for x in (box["x"] + box["width"] / 2, box["x"] + box["width"] - 4):
            hit = head.evaluate(
                """(head, [x, y]) => {
                    const hit = document.elementFromPoint(x, y);
                    return head.contains(hit) ? '' : `${hit?.tagName}.${hit?.className}`;
                }""",
                [x, middle],
            )
            assert hit == "", f"{hit} covers the head {head.inner_text()!r} at x={x}"
