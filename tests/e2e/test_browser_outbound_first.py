"""Outbound first on a wide screen: compact cards, a sticky return column and
the combination panel (design note P3, LOG-DECISION-17).

Both columns list the same compact card (LOG-REQUIREMENT-20), a toggle button
with ``aria-pressed`` (LOG-DECISION-79). The return column sticks while the
outbound flights scroll (LOG-REQUIREMENT-21); at its bottom the chosen
outbound and return flight form the combination ``#combination``, named by
the pair of their ids (LOG-DECISION-81, LOG-REQUIREMENT-26). Below 700 px of
window height the panel leaves out its segment lines (LOG-DECISION-75).
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

from outbound_first_page import (
    DESKTOP,
    PRICE,
    SHORT_DESKTOP,
    choose_return,
    chosen_pair,
    city_group,
    combination,
    first_by_price,
    in_viewport,
    link,
    money,
    open_all_folds,
    open_outbound_first,
    outbound_cards,
    outbound_ids_in_order,
    price_parts,
    return_cards,
    run_data,
    stop_label,
    visible_segment_lines,
)
from playwright.sync_api import Page, expect

CARD_PARTS = (".check-box", ".top strong", ".pricebox", ".route", "small")


def choose_in_rome(page: Page) -> None:
    """Chooses the first outbound flight to Rome, which offers four returns."""
    city_group(page, "Rome").locator(".option").first.click()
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


def test_return_cards_are_as_compact_as_the_outbound_cards(page: Page, app_url: str):
    open_outbound_first(page, app_url)
    expect(return_cards(page).first).to_be_visible(timeout=2000)

    outbound = outbound_cards(page).first
    for card in (outbound, *return_cards(page).all()):
        for part in CARD_PARTS:
            expect(card.locator(part).first).to_be_attached()
        expect(card.locator(".segments")).to_have_count(0)
    tallest = max(
        card.bounding_box()["height"]
        for card in outbound_cards(page).all()
        if card.is_visible()
    )
    for card in return_cards(page).all():
        assert card.bounding_box()["height"] <= 1.25 * tallest


def test_cards_of_both_columns_are_toggle_buttons_with_one_pressed_each(
    page: Page, app_url: str
):
    open_outbound_first(page, app_url)
    choose_in_rome(page)
    open_all_folds(page)

    for cards in (outbound_cards(page), return_cards(page)):
        tags = cards.evaluate_all("nodes => nodes.map(node => node.tagName)")
        assert set(tags) == {"BUTTON"}
        states = cards.evaluate_all(
            "nodes => nodes.map(node => node.getAttribute('aria-pressed'))"
        )
        assert states.count("true") == 1, states
        assert set(states) == {"true", "false"}
        boxes = cards.locator(".check-box").evaluate_all(
            "nodes => nodes.map(node => node.getAttribute('aria-hidden'))"
        )
        assert boxes == ["true"] * cards.count()

    second = return_cards(page).nth(1)
    second.focus()
    page.keyboard.press("Space")
    expect(second).to_have_attribute("aria-pressed", "true")
    expect(return_cards(page).first).to_have_attribute("aria-pressed", "false")


def test_a_chosen_return_forms_the_combination_named_by_both_ids(
    page: Page, app_url: str
):
    open_outbound_first(page, app_url)
    choose_in_rome(page)
    second = return_cards(page).nth(1)
    total_text, _ = price_parts(second)
    single = money(re.search(PRICE, second.locator("small").inner_text()).group(1))

    second.click()

    expect(second).to_have_attribute("aria-pressed", "true")
    data = run_data(page)
    outbound_id, return_id = chosen_pair(page)
    assert outbound_id == data["selected"]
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
    heading = panel.locator(".trip-heading").inner_text()
    assert [money(price) for price in re.findall(PRICE, heading)] == [
        entry["keys"]["price"]
    ]
    href = link(panel, "round").get_attribute("href")
    assert href.startswith(f"{data['url']}/booking?")
    response = page.request.get(urljoin(page.url, href), max_redirects=0)
    assert response.status == 302


def test_the_chosen_return_stays_when_the_sort_changes(page: Page, app_url: str):
    open_outbound_first(page, app_url)
    choose_in_rome(page)
    first = return_cards(page).first
    expect(first).to_have_attribute("aria-pressed", "true")
    _, before = chosen_pair(page)
    assert before == first_by_price(
        run_data(page)["returns"][run_data(page)["selected"]]
    )

    page.get_by_role("group", name="Sort results").get_by_role(
        "button", name="Price"
    ).click()  # price descending

    expect(return_cards(page).last).to_have_attribute("aria-pressed", "true")
    expect(return_cards(page).first).to_have_attribute("aria-pressed", "false")
    assert chosen_pair(page)[1] == before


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
    expect(return_cards(page).nth(1)).to_have_attribute("aria-pressed", "true")
    assert chosen_pair(page) == (other, chosen)


def test_without_the_chosen_return_the_first_of_the_sort_is_chosen(
    page: Page, app_url: str
):
    open_outbound_first(page, app_url)
    choose_in_rome(page)
    choose_return(page, 1)
    _, chosen = chosen_pair(page)

    city_group(page, "Lisbon").locator(".option").first.click()

    expect(return_cards(page).first).to_have_attribute("aria-pressed", "true")
    data = run_data(page)
    offered = data["returns"][data["selected"]]
    assert chosen not in [entry["id"] for entry in offered]
    assert chosen_pair(page) == (data["selected"], first_by_price(offered))


def test_the_return_column_stays_in_view_while_scrolling_the_outbounds(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    open_outbound_first(page, app_url)
    choose_in_rome(page)
    column = page.locator("section.returns-col")
    top_before = column.bounding_box()["y"]

    scrolled = scroll_into_the_outbounds(page)

    assert scrolled > top_before
    box = column.bounding_box()
    assert 0 <= box["y"] <= 24, box
    assert box["y"] + box["height"] <= DESKTOP["height"] + 0.5
    panel = combination(page)
    expect(panel).to_be_visible()
    assert in_viewport(panel.bounding_box(), DESKTOP), panel.bounding_box()
    for which in ("outbound", "return", "round"):
        assert in_viewport(link(panel, which).bounding_box(), DESKTOP)
    # The combination follows the list of return flights in the column.
    assert page.evaluate(
        """() => Boolean(document.querySelector('#returns')
            .compareDocumentPosition(document.querySelector('#combination'))
            & Node.DOCUMENT_POSITION_FOLLOWING)"""
    )


def test_on_a_short_window_the_panel_drops_its_segment_lines_and_stays_in_view(
    page: Page, app_url: str
):
    page.set_viewport_size(SHORT_DESKTOP)
    open_outbound_first(page, app_url)
    choose_in_rome(page)
    column = page.locator("section.returns-col")

    scroll_into_the_outbounds(page)

    assert 0 <= column.bounding_box()["y"] <= 24
    panel = combination(page)
    expect(panel).to_be_visible()
    assert visible_segment_lines(panel) == 0
    expect(panel.locator(".metrics")).to_be_visible()
    for which in ("outbound", "return", "round"):
        assert in_viewport(link(panel, which).bounding_box(), SHORT_DESKTOP)

    page.set_viewport_size(DESKTOP)
    expect(panel.locator(".segments li").first).to_be_visible()
    assert visible_segment_lines(panel) == panel.locator(".segments li").count()


def test_the_panel_counts_the_stops_and_a_return_card_shows_only_its_route(
    page: Page, app_url: str
):
    open_outbound_first(page, app_url)
    choose_in_rome(page)
    data = run_data(page)

    for index, card in enumerate(return_cards(page).all()):
        card.click()
        expect(card).to_have_attribute("aria-pressed", "true")
        outbound_id, return_id = chosen_pair(page)
        back = data["options"][return_id]
        route = card.locator(".route").inner_text()
        assert route.startswith(back["legs"][0]["origin"]), route
        assert back["legs"][-1]["destination"] in route, route
        assert not re.search(r"\b\d+ stops?\b", card.inner_text()), index
        stops = data["options"][outbound_id]["stops"] + back["stops"]
        expect(
            combination(page)
            .locator(".trip-heading small")
            .filter(has_text=re.compile(r"\bstops?\b"))
        ).to_have_text(stop_label(stops))
