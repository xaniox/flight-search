"""Outbound first on a wide screen: compact cards, a sticky return column and
the combination panel.

Both columns list the same compact card, a toggle button
with ``aria-pressed``. The return column sticks while the
outbound flights scroll; above its list the shown
outbound and return flight form the combination ``#combination``, named by
the pair of their ids. Below 700 px of
window height the panel leaves out its segment lines.
"""

from __future__ import annotations

import re

from outbound_first_page import (
    DESKTOP,
    SHORT_DESKTOP,
    choose_return,
    chosen_pair,
    first_by_price,
    in_viewport,
    open_all_folds,
    open_outbound_first,
    outbound_cards,
    outbound_cards_in,
    outbound_ids_in_order,
    return_cards,
)
from page_helpers import attribute, bounds
from playwright.sync_api import Page, expect
from results_page import (
    OUTBOUND_FLIGHTS,
    PRICE,
    RETURN_FLIGHTS,
    area,
    checked,
    city_group,
    combination,
    link,
    money,
    price_parts,
    run_data,
    shown,
    stop_label,
    visible_segment_lines,
)


def choose_in_rome(page: Page) -> None:
    """Chooses the first outbound flight to Rome, which offers four returns."""
    outbound_cards_in(city_group(page, OUTBOUND_FLIGHTS, "Rome")).first.click()
    expect(return_cards(page)).to_have_count(4, timeout=2000)


def scroll_into_the_outbounds(page: Page) -> float:
    """Scrolls to the middle of a long outbound list and returns how far the
    page scrolled; the list must still reach below the window."""
    open_all_folds(page)
    page.evaluate(
        """() => {
            const list = document.querySelector('#outbounds').getBoundingClientRect();
            window.scrollTo(0, window.scrollY + list.top + list.height / 2
                - window.innerHeight / 2);
        }"""
    )
    page.wait_for_function("() => window.scrollY > 0")
    return page.evaluate("window.scrollY")


def test_a_chosen_outbound_and_return_form_the_combination(page: Page, app_url: str):
    """The line above the return flights names day and time of the chosen
    outbound flight; the combination shows price, stops and the links of both
    chosen flights. The page shows a pair from the start, but only a flight the
    user chose has a check."""
    open_outbound_first(page, app_url)
    picker = page.locator("#picker")
    expect(shown(picker)).to_have_count(2)
    expect(checked(picker)).to_have_count(0)
    outbound = outbound_cards_in(city_group(page, OUTBOUND_FLIGHTS, "Rome")).nth(1)
    # Like `Fri 24 Mar · 18:40 – 20:35`.
    day, times = outbound.locator("strong").inner_text().split(" · ")

    outbound.click()

    expect(outbound).to_have_attribute("aria-pressed", "true")
    expect(checked(picker)).to_have_count(1)
    expect(shown(picker)).to_have_count(2)
    context = page.locator("#selected-context")
    expect(context).to_contain_text(day)
    expect(context).to_contain_text(times[:5])
    expect(return_cards(page)).to_have_count(4, timeout=2000)
    second = return_cards(page).nth(1)
    total_text, _ = price_parts(second)
    single_price = re.search(PRICE, second.locator("small").inner_text())
    assert single_price
    single = money(single_price.group(1))

    second.click()

    expect(second).to_have_attribute("aria-pressed", "true")
    expect(checked(picker)).to_have_count(2)
    data = run_data(page)
    outbound_id, return_id = chosen_pair(page)
    departure = data["options"][outbound_id]["departure"]
    assert departure[11:16] == times[:5]
    entry = next(e for e in data["returns"][outbound_id] if e["id"] == return_id)
    assert entry["keys"]["price"] == money(total_text)
    assert data["options"][return_id]["price"] == single
    panel = combination(page)
    for which in ("outbound", "return", "round"):
        expect(link(panel, which)).to_be_visible()
        expect(link(panel, which)).to_have_attribute("target", "_blank")
    assert (
        link(panel, "outbound").get_attribute("href")
        == (data["options"][outbound_id]["booking_url"])
    )
    assert (
        link(panel, "return").get_attribute("href")
        == (data["options"][return_id]["booking_url"])
    )
    # The panel shows its price in the same box as the chosen return card.
    assert price_parts(panel) == price_parts(second)
    stops = sum(data["options"][id_]["stops"] for id_ in (outbound_id, return_id))
    expect(panel.get_by_text(stop_label(stops), exact=True)).to_be_visible()
    href = attribute(link(panel, "round"), "href")
    assert href.startswith(f"{data['url']}/booking?")


def test_the_chosen_return_stays_with_another_outbound_that_offers_it(
    page: Page, app_url: str
):
    open_outbound_first(page, app_url)
    choose_in_rome(page)
    choose_return(page, 1)
    first_outbound, chosen = chosen_pair(page)
    open_all_folds(page)

    data = run_data(page)
    ids = outbound_ids_in_order(page)
    assert len(ids) == outbound_cards(page).count()
    expect(outbound_cards(page).nth(ids.index(first_outbound))).to_have_attribute(
        "aria-pressed", "true"
    )
    other = next(
        id_
        for id_ in ids
        if id_ != first_outbound
        and chosen in [entry["id"] for entry in data["returns"][id_]]
    )
    assert first_by_price(data["returns"][other]) != chosen

    target = outbound_cards(page).nth(ids.index(other))
    target.click()

    expect(target).to_have_attribute("aria-pressed", "true")
    assert run_data(page)["selected"] == other
    # Shown further on, but the address names only the new outbound flight.
    expect(return_cards(page).nth(1)).to_have_attribute("aria-current", "true")
    expect(return_cards(page).nth(1)).to_have_attribute("aria-pressed", "false")
    assert chosen_pair(page) == (other, chosen)


def test_the_return_column_stays_in_view_while_scrolling_the_outbounds(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    open_outbound_first(page, app_url)
    choose_in_rome(page)
    column = area(page, RETURN_FLIGHTS)
    top_before = bounds(column)["y"]

    scrolled = scroll_into_the_outbounds(page)

    assert scrolled > top_before
    box = bounds(column)
    assert 0 <= box["y"] <= 24, box
    assert box["y"] + box["height"] <= DESKTOP["height"] + 0.5
    panel = combination(page)
    expect(panel).to_be_visible()
    assert in_viewport(bounds(panel), DESKTOP), bounds(panel)
    for which in ("outbound", "return", "round"):
        assert in_viewport(bounds(link(panel, which)), DESKTOP)
    # The list of return flights follows the combination in the column.
    assert page.evaluate(
        """() => Boolean(document.querySelector('#combination')
            .compareDocumentPosition(document.querySelector('#returns'))
            & Node.DOCUMENT_POSITION_FOLLOWING)"""
    )


def test_on_a_short_window_the_panel_drops_its_segment_lines_and_stays_in_view(
    page: Page, app_url: str
):
    page.set_viewport_size(SHORT_DESKTOP)
    open_outbound_first(page, app_url)
    choose_in_rome(page)
    column = area(page, RETURN_FLIGHTS)

    scroll_into_the_outbounds(page)

    assert 0 <= bounds(column)["y"] <= 24
    panel = combination(page)
    expect(panel).to_be_visible()
    assert visible_segment_lines(panel) == 0
    expect(panel.get_by_text("total travel time")).to_be_visible()
    for which in ("outbound", "return", "round"):
        assert in_viewport(bounds(link(panel, which)), SHORT_DESKTOP)

    page.set_viewport_size(DESKTOP)
    lines = panel.locator("section li")
    expect(lines.first).to_be_visible()
    assert visible_segment_lines(panel) == lines.count()
