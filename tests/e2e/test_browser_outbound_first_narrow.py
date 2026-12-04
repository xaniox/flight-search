"""Outbound first on a phone (design note P3 §6, LOG-DECISION-73, -74, -83).

At most 820 px wide the return flights and the combination stand right below
the chosen outbound flight, as the one instance of the return choice: no
return column, and ``#returns``, ``#combination`` and ``#selected-context``
once each (LOG-DECISION-73). The panel there leaves out its segment lines but
keeps the stops, the metrics and all three links (LOG-DECISION-74). On a
current iPhone Pro (402 px; tested at 390 px) no text runs out of its card
and the page does not scroll sideways (LOG-DECISION-83).
"""

from __future__ import annotations

import re

from outbound_first_page import (
    DESKTOP,
    PHONE,
    choose_return,
    chosen_pair,
    city_group,
    combination,
    link,
    open_outbound_first,
    outbound_cards,
    return_cards,
    run_data,
    stop_label,
    visible_segment_lines,
)
from playwright.sync_api import Locator, Page, expect


def follows(first: Locator, second: Locator) -> bool:
    """Whether ``second`` comes after ``first`` in the document."""
    return first.evaluate(
        """(node, other) => Boolean(node.compareDocumentPosition(other)
            & Node.DOCUMENT_POSITION_FOLLOWING)""",
        second.element_handle(),
    )


def assert_returns_right_after(page: Page, card: Locator) -> None:
    returns = page.locator("#returns")
    expect(returns).to_have_count(1)
    expect(return_cards(page).first).to_be_visible(timeout=2000)
    assert follows(card, returns)
    cards = outbound_cards(page)
    index = next(
        i
        for i in range(cards.count())
        if cards.nth(i).get_attribute("aria-pressed") == "true"
    )
    assert cards.nth(index).evaluate(
        "(node, card) => node === card", card.element_handle()
    )
    for later in range(index + 1, cards.count()):
        assert follows(returns, cards.nth(later))
    for earlier in range(index):
        assert follows(cards.nth(earlier), returns)


def open_on_phone(page: Page, app_url: str) -> None:
    page.set_viewport_size(PHONE)
    open_outbound_first(page, app_url)


def test_on_a_phone_the_returns_follow_the_chosen_outbound(page: Page, app_url: str):
    open_on_phone(page, app_url)
    expect(page.locator("section.returns-col")).to_have_count(0)
    group = page.locator("#outbounds .city-group").first
    second = group.locator(".group-list > .option").nth(1)

    second.click()

    expect(second).to_have_attribute("aria-pressed", "true")
    assert_returns_right_after(page, second)
    for unique in ("#returns", "#combination", "#selected-context"):
        expect(page.locator(unique)).to_have_count(1)


def test_on_a_phone_the_returns_follow_a_chosen_outbound_in_an_open_fold(
    page: Page, app_url: str
):
    open_on_phone(page, app_url)
    more = city_group(page, "Rome").locator("details.more")
    more.locator(":scope > summary").click()
    folded = more.locator(".option:not(#returns *)").first
    expect(folded).to_be_visible()

    folded.click()

    expect(folded).to_have_attribute("aria-pressed", "true")
    assert_returns_right_after(page, folded)


def test_on_a_phone_a_chosen_outbound_below_the_returns_stays_in_place(
    page: Page, app_url: str
):
    open_on_phone(page, app_url)
    # Safari has no scroll anchoring (design note P3 §2), so the page must
    # keep the card in place without the browser's help.
    page.add_style_tag(content="* { overflow-anchor: none !important; }")
    first = outbound_cards(page).first
    first.click()
    assert_returns_right_after(page, first)
    below = outbound_cards(page).nth(1)
    below.evaluate("node => node.scrollIntoView({ block: 'start' })")
    assert follows(page.locator("#returns"), below)
    before = below.bounding_box()["y"]

    below.click()

    expect(below).to_have_attribute("aria-pressed", "true")
    assert_returns_right_after(page, below)
    assert abs(below.bounding_box()["y"] - before) <= 2


def test_on_a_phone_the_panel_keeps_stops_metrics_and_links_but_no_segment_lines(
    page: Page, app_url: str
):
    open_on_phone(page, app_url)
    outbound_cards(page).first.click()
    panel = combination(page)
    expect(panel).to_be_visible(timeout=2000)

    assert visible_segment_lines(panel) == 0
    expect(panel.locator(".metrics")).to_be_visible()
    data = run_data(page)
    outbound_id, return_id = chosen_pair(page)
    stops = data["options"][outbound_id]["stops"] + data["options"][return_id]["stops"]
    expect(
        panel.locator(".trip-heading small").filter(has_text=re.compile(r"\bstops?\b"))
    ).to_have_text(stop_label(stops))
    for which in ("outbound", "return", "round"):
        expect(link(panel, which)).to_be_visible()
        box = link(panel, which).bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"]


def text_outside_its_card(scope: Locator) -> list[str]:
    """Texts inside the cards of ``scope`` whose box leaves their card."""
    return scope.evaluate_all(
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


def test_on_a_phone_no_text_runs_out_of_its_card(page: Page, app_url: str):
    open_on_phone(page, app_url)
    city_group(page, "Rome").locator(".option:not(#returns *)").first.click()
    expect(return_cards(page)).to_have_count(4, timeout=2000)
    city_group(page, "Rome").locator("details.more > summary").click()

    assert text_outside_its_card(page.locator("#outbounds .option:visible")) == []
    assert text_outside_its_card(return_cards(page)) == []
    assert text_outside_its_card(combination(page)) == []
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (
        "the page must not scroll sideways"
    )
    for card in (*return_cards(page).all(), combination(page)):
        box = card.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"]


def test_the_chosen_return_survives_crossing_the_breakpoint(page: Page, app_url: str):
    page.set_viewport_size(DESKTOP)
    open_outbound_first(page, app_url)
    city_group(page, "Rome").locator(".option").first.click()
    choose_return(page, 1)
    pair = chosen_pair(page)

    page.set_viewport_size(PHONE)

    expect(page.locator("section.returns-col")).to_have_count(0)
    expect(return_cards(page).nth(1)).to_have_attribute("aria-pressed", "true")
    assert chosen_pair(page) == pair
    pressed = page.locator("#outbounds .option[aria-pressed='true']:not(#returns *)")
    expect(pressed).to_have_count(1)
    assert_returns_right_after(page, pressed)

    page.set_viewport_size(DESKTOP)

    expect(page.locator("section.returns-col")).to_have_count(1)
    expect(page.locator("section.returns-col #returns")).to_have_count(1)
    expect(return_cards(page).nth(1)).to_have_attribute("aria-pressed", "true")
    assert chosen_pair(page) == pair


def test_one_live_region_announces_the_combination_across_outbound_changes(
    page: Page, app_url: str
):
    open_on_phone(page, app_url)
    outbound_cards(page).first.click()
    expect(return_cards(page).first).to_be_visible(timeout=2000)
    # The panel of `Outbound first` has one live region; the pair cards of the
    # hidden panel `Complete pairs` keep their own (design note P4 §7).
    region = page.locator("#picker .sr-only[aria-live='polite']")
    expect(region).to_have_count(1)
    expect(page.locator("#selected-context")).not_to_have_attribute(
        "aria-live", "polite"
    )
    region.evaluate("node => { node.dataset.probe = 'kept'; }")
    first_text = region.inner_text()

    choose_return(page, 1)
    expect(region).not_to_have_text(first_text)
    second_text = region.inner_text()

    other_city = page.locator("#outbounds .city-group").nth(1)
    other = other_city.locator(".group-list > .option").first
    other.click()
    assert_returns_right_after(page, other)
    expect(region).to_have_attribute("data-probe", "kept")
    expect(region).not_to_have_text(second_text)


# LOG-DECISION-86: on a phone the fold `n more` that holds the chosen outbound
# flight opens on a choice, a change of the sort and a crossing of the
# breakpoint, so that its return flights and the combination stay in sight.


def sort_by(page: Page, label: str) -> None:
    page.get_by_role("group", name="Sort results").get_by_role(
        "button", name=label
    ).click()


def pressed_outbound(page: Page) -> Locator:
    return page.locator("#outbounds .option[aria-pressed='true']:not(#returns *)")


def assert_choice_in_sight(page: Page) -> None:
    """The chosen outbound flight, its return flights right below it and the
    combination with its round-trip link can be seen."""
    chosen = pressed_outbound(page)
    expect(chosen).to_have_count(1)
    expect(chosen).to_be_visible(timeout=2000)
    assert_returns_right_after(page, chosen)
    expect(combination(page)).to_be_visible()
    expect(link(combination(page), "round")).to_be_visible()


def test_on_a_phone_a_sort_that_moves_the_chosen_outbound_into_a_fold_opens_it(
    page: Page, app_url: str
):
    open_on_phone(page, app_url)
    rome = city_group(page, "Rome")
    cheapest = rome.locator(".group-list > .option").first
    cheapest.click()
    assert_returns_right_after(page, cheapest)
    chosen_id = run_data(page)["selected"]

    sort_by(page, "Price")  # descending: the cheapest moves to the end

    rome = city_group(page, "Rome")
    assert run_data(page)["selected"] == chosen_id
    assert rome.locator("details.more").evaluate(
        "fold => fold.contains(document.querySelector("
        "\"#outbounds .option[aria-pressed='true']\"))"
    ), "the chosen outbound flight must have moved into the fold"
    assert_choice_in_sight(page)


def test_on_a_phone_a_sort_reopens_the_fold_of_the_chosen_outbound(
    page: Page, app_url: str
):
    open_on_phone(page, app_url)
    rome = city_group(page, "Rome")
    summary = rome.locator("details.more > summary")
    summary.click()
    folded = rome.locator("details.more .option:not(#returns *)").last
    folded.click()
    assert_returns_right_after(page, folded)
    summary.click()  # the user closes the fold again
    expect(folded).to_be_hidden()

    # All flights of the fixture are direct, so the stops sort keeps the order
    # of the prices and the chosen flight stays in the fold.
    sort_by(page, "Stops")

    assert rome.locator("details.more").evaluate(
        "fold => fold.contains(document.querySelector("
        "\"#outbounds .option[aria-pressed='true']\"))"
    )
    assert_choice_in_sight(page)


def test_on_a_phone_crossing_the_breakpoint_opens_the_fold_of_the_chosen_outbound(
    page: Page, app_url: str
):
    page.set_viewport_size(DESKTOP)
    open_outbound_first(page, app_url)
    city_group(page, "Rome").locator(".group-list > .option").first.click()
    sort_by(page, "Price")  # descending: the chosen flight moves into the fold
    rome = city_group(page, "Rome")
    assert rome.locator("details.more").evaluate(
        "fold => !fold.open && fold.contains(document.querySelector("
        "\"#outbounds .option[aria-pressed='true']\"))"
    ), "on a wide screen the fold stays as it was"

    page.set_viewport_size(PHONE)

    assert_choice_in_sight(page)
