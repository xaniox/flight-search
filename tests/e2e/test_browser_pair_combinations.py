"""Every combination of a date pair in its card of ``Complete pairs``.

One card per date pair of a city, over all its airports.
Closed, it shows the first combination of the current sort;
its fold lists all of them, as a matrix of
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

import re
from typing import Literal
from urllib.parse import urlparse

import pytest
from page_helpers import (
    attribute,
    bounds,
    open_filters,
    submit_button,
)
from playwright.sync_api import Locator, Page, ViewportSize, expect
from results_page import (
    COMPLETE_PAIRS,
    ONE_PER_CITY,
    PRICE,
    area,
    checked,
    choices,
    city_group,
    clean,
    combinations_list,
    flight_cards,
    fold,
    link,
    money,
    open_combinations,
    run_data,
    search,
    show_one_card_per_city,
    shown,
    shown_pair,
    sort_by,
)

DESKTOP: ViewportSize = {"width": 1280, "height": 900}

TIME = r"\b\d{2}:\d{2}\b"


def card_of(page: Page, city: str) -> Locator:
    card = flight_cards(city_group(page, COMPLETE_PAIRS, city)).first
    expect(card).to_be_visible(timeout=2000)
    return card


def total(scope: Locator) -> float:
    return money(scope.get_by_test_id("price").inner_text())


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


def not_shown(card: Locator) -> list[Locator]:
    """The combinations the card does not show now, each pinned by its place,
    so it stays the same button after a click."""
    buttons = choices(card)
    states = buttons.evaluate_all(
        "nodes => nodes.map(node => node.getAttribute('aria-current'))"
    )
    return [buttons.nth(index) for index, state in enumerate(states) if state != "true"]


def matrix_heads(table: Locator) -> Locator:
    """The heads of the flights, without the corner of both axes."""
    return table.locator("thead th:not(:first-child), tbody th")


def cell_of(button: Locator) -> Locator:
    """The table cell of a combination button."""
    return button.locator("xpath=ancestor::td[1]")


def click_at_edge(page: Page, button: Locator, edge: Literal["top", "bottom"]) -> None:
    """Click the cell of a combination 3 px inside its upper or lower edge."""
    box = bounds(cell_of(button))
    y = box["y"] + 3 if edge == "top" else box["y"] + box["height"] - 3
    page.mouse.click(box["x"] + box["width"] / 2, y)


@ONE_PER_CITY
def test_a_card_counts_its_combinations_and_spans_their_prices(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    cards = flight_cards(area(page, COMPLETE_PAIRS))
    expect(cards.first).to_be_visible(timeout=2000)
    data = run_data(page)

    assert cards.count() > 1
    for card in cards.all():
        expected = combinations_of(data, *shown_pair(card))
        details = open_combinations(card)
        buttons = choices(card)
        prices = [total(button) for button in buttons.all()]
        summary = clean(details.locator(":scope > summary").inner_text())
        counted = re.match(r"\d+", summary)
        assert counted, summary
        count = int(counted.group())
        span = [money(amount) for amount in re.findall(PRICE, summary)][:2]
        cheapest = (
            buttons.get_by_test_id("price-mark").filter(has_text="cheapest").count()
        )

        assert len(prices) == count == len(expected), summary
        assert span == [min(prices), max(prices)], summary
        assert sorted(prices) == sorted(c["price"] for c in expected)
        # The summary counts the cheapest only when they tie.
        assert cheapest == prices.count(min(prices))
        if cheapest > 1:
            assert re.search(rf"\b{cheapest} cheapest\b", summary), summary
        else:
            assert "cheapest" not in summary, summary


@ONE_PER_CITY
def test_choosing_a_cell_shows_its_combination_in_the_card(page: Page, app_url: str):
    """A click anywhere in a cell of the matrix, also 3 px inside its edge,
    shows that combination in the card: price, surcharge and links."""
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    card = card_of(page, "Lisbon")
    data = run_data(page)
    before = shown_pair(card)
    open_combinations(card)
    table = combinations_list(card).get_by_role("table")
    expect(table).to_be_visible()
    cells = table.locator("button[aria-pressed]")
    expect(cells).to_have_count(4)
    minimum = min(total(cell) for cell in cells.all())
    near_the_bottom, *_, cell = not_shown(card)
    price = total(cell)

    click_at_edge(page, near_the_bottom, "bottom")
    expect(near_the_bottom).to_have_attribute("aria-pressed", "true")
    click_at_edge(page, cell, "top")

    expect(cell).to_have_attribute("aria-pressed", "true")
    expect(checked(card)).to_have_count(1)
    outbound, back = shown_pair(card)
    assert (outbound, back) != before
    options = data["options"]
    (entry,) = [e for e in data["returns"][outbound] if e["id"] == back]
    assert entry["keys"]["price"] == price
    # The price of the card stands above those of its combinations.
    assert money(card.get_by_test_id("price").first.inner_text()) == price
    below = clean(card.get_by_test_id("price-mark").first.inner_text())
    if price == minimum:
        assert below == "cheapest", below
    else:
        assert re.match(r"^\+€[\d,]+(?:\.\d{2})?$", below), below
        assert money(below) == pytest.approx(price - minimum)
    assert (
        link(card, "outbound").get_attribute("href") == options[outbound]["booking_url"]
    )
    assert link(card, "return").get_attribute("href") == options[back]["booking_url"]
    href = attribute(link(card, "round"), "href")
    assert urlparse(href).path == f"{data['url']}/booking"


@ONE_PER_CITY
def test_a_cell_and_the_announcement_name_the_flights_of_a_combination(
    page: Page, app_url: str
):
    """A screen reader hears the times and the price of the chosen combination.
    Flights of one airport pair name no airport."""
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    card = card_of(page, "Lisbon")
    options = run_data(page)["options"]
    table = open_combinations(card).get_by_role("table")
    expect(table).to_be_visible()
    labels = [attribute(cell, "aria-label") for cell in choices(card).all()]
    for text in (*matrix_heads(table).all_inner_texts(), *labels):
        assert not re.search(r"\b(FRA|LIS)\b", text), text
    # What is said, not its wording.
    live = card.locator("[aria-live=polite]")
    expect(live).to_have_count(1)
    expect(live).to_have_text("")
    cell = not_shown(card)[-1]

    cell.click()

    expect(cell).to_have_attribute("aria-pressed", "true")
    times = [options[id_]["departure"][11:16] for id_ in shown_pair(card)]
    assert re.findall(TIME, attribute(cell, "aria-label")) == times
    for time in times:
        expect(live).to_contain_text(time)
    announced = re.search(PRICE, live.text_content() or "")
    assert announced, live.text_content()
    assert money(announced.group()) == total(cell)


def test_combinations_name_their_airports_where_they_differ(page: Page, app_url: str):
    """Rome's combinations mix FCO and CIA: the heads of the matrix, the name
    of each cell and the announcement name the airports, so a screen reader
    tells the four cells of the same times apart. A date pair with a single
    combination has no list."""
    page.set_viewport_size(DESKTOP)
    open_filters(page, app_url)
    # Only the evening flights are left: one combination per airport pair.
    page.get_by_label("Outbound after", exact=True).fill("15:00")
    page.get_by_label("Return after", exact=True).fill("15:00")
    submit_button(page).click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)
    lisbon = card_of(page, "Lisbon")
    rome = card_of(page, "Rome")
    data = run_data(page)
    options = data["options"]

    assert len(combinations_of(data, *shown_pair(lisbon))) == 1
    expect(combinations_list(lisbon)).to_have_count(0)
    expect(lisbon.locator("button[aria-pressed]")).to_have_count(0)

    open_combinations(rome)
    table = combinations_list(rome).get_by_role("table")
    expect(table).to_be_visible()
    heads = matrix_heads(table).all_inner_texts()
    assert len(heads) == 4
    for text in heads:
        assert re.search(r"\b(FCO|CIA)\b", text), text
        assert "FRA" in text, text

    def names_both(text: str, there: str, home: str) -> None:
        going, _, coming = text.partition("return")
        assert there in going and home in coming, text
        assert ({"FCO", "CIA"} - {there}).pop() not in going, text

    cells = choices(rome)
    expect(cells).to_have_count(4)
    live = rome.locator("[aria-live=polite]")
    seen = set()
    for index in range(4):
        cell = cells.nth(index)
        cell.click()
        expect(cell).to_have_attribute("aria-pressed", "true")
        outbound, back = shown_pair(rome)
        there = options[outbound]["legs"][-1]["destination"]
        home = options[back]["legs"][0]["origin"]
        names_both(attribute(cell, "aria-label"), there, home)
        expect(live).to_contain_text(home)
        names_both(live.text_content() or "", there, home)
        seen.add((there, home))
    assert len(seen) == 4


@pytest.mark.parametrize("app_url", [{"per_city": 2}], indirect=True)
def test_a_chosen_combination_stays_across_sorts_folds_and_tabs(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    show_one_card_per_city(page)
    search(page, app_url)
    lisbon = city_group(page, COMPLETE_PAIRS, "Lisbon")
    card = card_of(page, "Lisbon")
    dates = attribute(card, "aria-label")
    open_combinations(card)
    choice = not_shown(card)[-1]
    choice.click()
    expect(choice).to_have_attribute("aria-pressed", "true")
    chosen = shown_pair(card)

    # Price descending puts the other date pair of Lisbon first, so this card
    # moves into the fold and is drawn anew.
    sort_by(page, "Price")
    rest = fold(lisbon)
    expect(rest).not_to_have_attribute("open", "")
    rest.locator(":scope > summary").click()
    moved = rest.get_by_role("article", name=dates, exact=True)
    expect(moved).to_be_visible(timeout=2000)
    assert shown_pair(moved) == chosen
    expect(combinations_list(moved)).to_have_attribute("open", "")

    sort_by(page, "Price")
    page.get_by_role("tab", name="Outbound first").click()
    page.get_by_role("tab", name="Complete pairs").click()
    again = lisbon.get_by_role("article", name=dates, exact=True)
    expect(again).to_be_visible(timeout=2000)
    assert shown_pair(again) == chosen
    expect(combinations_list(again)).to_have_attribute("open", "")
    expect(checked(again)).to_have_count(1)


@ONE_PER_CITY
@pytest.mark.parametrize(("width", "layout"), [(820, "list"), (821, "table")])
def test_up_to_820_px_the_combinations_form_a_list(
    page: Page, app_url: str, width: int, layout: Literal["list", "table"]
):
    """In both forms the card shows a combination from the start, which gets its
    check only when the user chooses it."""
    page.set_viewport_size({"width": width, "height": 900})
    search(page, app_url)
    card = card_of(page, "Lisbon")
    open_combinations(card)
    other = "table" if layout == "list" else "list"

    expect(combinations_list(card).get_by_role(layout)).to_be_visible()
    expect(combinations_list(card).get_by_role(other)).to_have_count(0)
    expect(choices(card)).to_have_count(4)
    expect(shown(card)).to_have_count(1)
    expect(checked(card)).to_have_count(0)
    shown(card).click()
    expect(checked(card).and_(shown(card))).to_have_count(1)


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
    lines = card.locator("section").get_by_role("listitem")
    before_lines = lines.count()
    cell = next(
        cell
        for cell in not_shown(card)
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


def look(button: Locator) -> list[str]:
    """How the cell of a combination is painted: the background and frame of
    the cell, its button and the overlay of the button."""
    return cell_of(button).evaluate(
        """cell => {
            const button = cell.querySelector('button');
            return [[cell], [button], [button, '::after']].flatMap((part) => {
                const style = getComputedStyle(...part);
                return [style.backgroundColor, style.boxShadow, style.border];
            });
        }"""
    )


@ONE_PER_CITY
def test_the_chosen_matrix_cell_stands_out_also_under_the_pointer(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    search(page, app_url)
    card = card_of(page, "Lisbon")
    open_combinations(card)
    expect(combinations_list(card).get_by_role("table")).to_be_visible()
    cell = not_shown(card)[-1]
    resting = look(cell)
    name = attribute(shown(card), "aria-label")
    preselected = card.get_by_role("button", name=name, exact=True)
    framed = look(preselected)
    cell.hover()
    hovered = look(cell)

    cell.click()

    expect(cell).to_have_attribute("aria-pressed", "true")
    assert look(cell) != hovered
    page.mouse.move(0, 0)
    assert look(cell) != resting
    assert look(preselected) != framed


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
    wrapper = table.locator("xpath=..")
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
