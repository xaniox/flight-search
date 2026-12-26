"""Outbound first on a phone.

At most 820 px wide the return flights and the combination stand right below
the chosen outbound flight, as the one instance of the return choice: no
return column, and ``#returns``, ``#combination`` and ``#selected-context``
once each. The panel there leaves out its segment lines but
keeps the stops, the metrics and all three links. On a
current iPhone Pro (402 px; tested at 390 px) no text runs out of its card
and the page does not scroll sideways.
"""

from __future__ import annotations

from outbound_first_page import (
    DESKTOP,
    PHONE,
    choose_return,
    chosen_pair,
    open_outbound_first,
    outbound_cards,
    outbound_cards_in,
    return_cards,
)
from page_helpers import bounds, text_outside_its_card
from playwright.sync_api import Locator, Page, expect
from results_page import (
    OUTBOUND_FLIGHTS,
    RETURN_FLIGHTS,
    city_group,
    city_groups,
    combination,
    fold,
    link,
    sort_by,
    visible_segment_lines,
)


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


def return_column(page: Page) -> Locator:
    """The column beside the outbound flights, only on a wide window."""
    return page.get_by_role("region", name=RETURN_FLIGHTS, exact=True)


def chosen_in(scope: Locator) -> Locator:
    """The chosen outbound flight, if it stands in ``scope``."""
    return scope.locator("button[aria-pressed=true]:not(#returns *)")


def assert_choice_in_sight(page: Page) -> None:
    """The chosen outbound flight, its return flights right below it and the
    combination with its round-trip link can be seen."""
    chosen = chosen_in(page.locator("#outbounds"))
    expect(chosen).to_have_count(1)
    expect(chosen).to_be_visible(timeout=2000)
    assert_returns_right_after(page, chosen)
    expect(combination(page)).to_be_visible()
    expect(link(combination(page), "round")).to_be_visible()


def open_on_phone(page: Page, app_url: str) -> None:
    page.set_viewport_size(PHONE)
    open_outbound_first(page, app_url)


def test_on_a_phone_the_returns_follow_the_chosen_outbound(page: Page, app_url: str):
    """Once each, also when the chosen flight stands in an open fold."""
    open_on_phone(page, app_url)
    expect(return_column(page)).to_have_count(0)
    rome = city_group(page, OUTBOUND_FLIGHTS, "Rome")
    second = outbound_cards_in(rome).nth(1)

    second.click()

    expect(second).to_have_attribute("aria-pressed", "true")
    assert_returns_right_after(page, second)

    fold(rome).locator(":scope > summary").click()
    folded = outbound_cards_in(fold(rome)).first
    folded.click()

    expect(folded).to_have_attribute("aria-pressed", "true")
    assert_returns_right_after(page, folded)
    for unique in ("#returns", "#combination", "#selected-context"):
        expect(page.locator(unique)).to_have_count(1)


def test_on_a_phone_a_chosen_outbound_below_the_returns_stays_in_place(
    page: Page, app_url: str
):
    open_on_phone(page, app_url)
    # Safari has no scroll anchoring, so the page must
    # keep the card in place without the browser's help.
    page.add_style_tag(content="* { overflow-anchor: none !important; }")
    first = outbound_cards(page).first
    first.click()
    assert_returns_right_after(page, first)
    below = outbound_cards(page).nth(1)
    below.evaluate("node => node.scrollIntoView({ block: 'start' })")
    assert follows(page.locator("#returns"), below)
    before = bounds(below)["y"]

    below.click()

    expect(below).to_have_attribute("aria-pressed", "true")
    assert_returns_right_after(page, below)
    assert abs(bounds(below)["y"] - before) <= 2


def test_on_a_phone_every_flight_and_link_fits_its_card(page: Page, app_url: str):
    """No text runs out of its card and the page does not scroll sideways.
    The combination shows its metrics and all three links but leaves out the
    segment lines, which the chosen cards right above show."""
    open_on_phone(page, app_url)
    rome = city_group(page, OUTBOUND_FLIGHTS, "Rome")
    outbound_cards_in(rome).first.click()
    expect(return_cards(page)).to_have_count(4, timeout=2000)
    fold(rome).locator(":scope > summary").click()
    panel = combination(page)

    shown = page.locator("#outbounds button[aria-pressed]:visible")
    assert text_outside_its_card(shown) == []
    assert text_outside_its_card(return_cards(page)) == []
    assert text_outside_its_card(panel) == []
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (
        "the page must not scroll sideways"
    )
    links = [link(panel, which) for which in ("outbound", "return", "round")]
    for element in (*return_cards(page).all(), panel, *links):
        box = bounds(element)
        assert box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"]
    expect(panel.get_by_text("total travel time")).to_be_visible()
    assert visible_segment_lines(panel) == 0


def test_the_choice_survives_crossing_the_breakpoint(page: Page, app_url: str):
    """From a wide window to a phone and back the chosen pair stays; on the
    phone the closed fold with the chosen outbound flight opens."""
    page.set_viewport_size(DESKTOP)
    open_outbound_first(page, app_url)
    rome = city_group(page, OUTBOUND_FLIGHTS, "Rome")
    outbound_cards_in(rome).first.click()
    choose_return(page, 1)
    pair = chosen_pair(page)
    sort_by(page, "Price")  # descending: the chosen flight moves into the fold
    expect(chosen_in(fold(rome))).to_have_count(1)
    # On a wide window the fold stays as it was.
    expect(fold(rome)).not_to_have_attribute("open", "")

    page.set_viewport_size(PHONE)

    expect(return_column(page)).to_have_count(0)
    assert_choice_in_sight(page)
    assert chosen_pair(page) == pair

    page.set_viewport_size(DESKTOP)

    expect(return_column(page).locator("#returns")).to_have_count(1)
    assert chosen_pair(page) == pair


def test_one_live_region_announces_the_combination_across_outbound_changes(
    page: Page, app_url: str
):
    open_on_phone(page, app_url)
    outbound_cards(page).first.click()
    expect(return_cards(page).first).to_be_visible(timeout=2000)
    # The panel of `Outbound first` has one live region; the pair cards of the
    # hidden panel `Complete pairs` keep their own.
    region = page.locator("#picker [aria-live=polite]")
    expect(region).to_have_count(1)
    expect(page.locator("#selected-context")).not_to_have_attribute(
        "aria-live", "polite"
    )
    region.evaluate("node => { node.dataset.probe = 'kept'; }")
    first_text = region.inner_text()

    choose_return(page, 1)
    expect(region).not_to_have_text(first_text)
    second_text = region.inner_text()

    other = outbound_cards_in(city_groups(page, OUTBOUND_FLIGHTS).nth(1)).first
    other.click()
    assert_returns_right_after(page, other)
    expect(region).to_have_attribute("data-probe", "kept")
    expect(region).not_to_have_text(second_text)


def test_on_a_phone_a_sort_that_moves_the_chosen_outbound_into_a_fold_opens_it(
    page: Page, app_url: str
):
    open_on_phone(page, app_url)
    rome = city_group(page, OUTBOUND_FLIGHTS, "Rome")
    cheapest = outbound_cards_in(rome).first
    cheapest.click()
    assert_returns_right_after(page, cheapest)
    pair = chosen_pair(page)

    sort_by(page, "Price")  # descending: the cheapest moves to the end

    expect(chosen_in(fold(rome))).to_have_count(1)
    assert_choice_in_sight(page)
    assert chosen_pair(page) == pair
