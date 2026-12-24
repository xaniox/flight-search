"""The results of a round-trip search: groups by city, sorting, prices and the
pairs a deep search adds."""

from __future__ import annotations

import re
from urllib.parse import urljoin

import pytest
from outbound_first_page import (
    open_all_folds,
    open_outbound_first,
    outbound_cards,
    return_cards,
)
from page_helpers import attribute
from playwright.sync_api import Locator, Page, expect
from results_page import (
    COMPLETE_PAIRS,
    ONE_PER_CITY,
    OUTBOUND_FLIGHTS,
    TWO_PER_CITY,
    city_group,
    city_groups,
    combination,
    confirm_next,
    deep_button,
    flight_cards,
    fold,
    last_result,
    link,
    money,
    price_parts,
    run_data,
    search,
    show_one_card_per_city,
    sort_by,
)

MORE_SUMMARY = re.compile(r"^1 more · €[\d,]+(?: – €[\d,]+)?$")
AMOUNT = r"€[\d,]+(?:\.\d{2})?"


def group_prices(group: Locator) -> list[float]:
    """The price of every card of a city, those in its closed fold included."""
    # The heading comes first; prices of the other combinations follow it.
    texts = [
        card.get_by_test_id("price").first.text_content() or ""
        for card in group.locator("article").all()
    ]
    assert texts, "the city shows no card"
    return [money(text) for text in texts]


def date_pairs_and_cities(page: Page) -> tuple[int, int]:
    """The number of date pairs and of cities of the run's confirmed pairs."""
    pairs = run_data(page)["pairs"]
    date_pairs = {
        (pair["city_key"], pair["depart_date"], pair["return_date"]) for pair in pairs
    }
    return len(date_pairs), len({pair["city_key"] for pair in pairs})


def test_sorting_orders_cards_inside_groups_and_groups_by_first_card(
    page: Page, app_url: str
):
    """The sort bar shows the active criterion and its direction; a second
    click on it turns the order of cards and cities around."""
    search(page, app_url)
    groups = city_groups(page, COMPLETE_PAIRS)
    bar = page.get_by_role("group", name="Sort results")

    def expect_active(label: str, arrow: str) -> None:
        pressed = bar.get_by_role("button", pressed=True)
        expect(pressed).to_have_count(1)
        expect(pressed).to_have_accessible_name(label)
        expect(pressed).to_contain_text(arrow)

    def snapshot() -> list[list[float]]:
        return [group_prices(group) for group in groups.all()]

    expect_active("Price ascending", "↑")
    ascending = snapshot()
    sort_by(page, "Price")
    expect_active("Price descending", "↓")
    descending = snapshot()
    sort_by(page, "Stops")
    expect_active("Stops ascending", "↑")

    assert len(ascending) > 1
    for group in ascending:
        assert group == sorted(group)
    firsts = [group[0] for group in ascending]
    assert firsts == sorted(firsts)
    for group in descending:
        assert group == sorted(group, reverse=True)
    firsts = [group[0] for group in descending]
    assert firsts == sorted(firsts, reverse=True)


@TWO_PER_CITY
def test_pairs_are_grouped_by_city_with_the_rest_folded_away(page: Page, app_url: str):
    # One card per date pair: two date pairs per city and
    # one card shown per city leave one card in each city's fold.
    show_one_card_per_city(page)
    search(page, app_url)

    date_pairs, cities = date_pairs_and_cities(page)
    assert (date_pairs, cities) == (8, 4)
    expect(
        page.get_by_text(f"{date_pairs} flight pairs in {cities} cities", exact=True)
    ).to_be_visible()
    groups = city_groups(page, COMPLETE_PAIRS)
    names = [attribute(group, "aria-label") for group in groups.all()]
    assert sorted(names) == ["Barcelona", "Lisbon", "Palma", "Rome"]
    for name in names:
        expect(flight_cards(city_group(page, COMPLETE_PAIRS, name))).to_have_count(1)

    rome = city_group(page, COMPLETE_PAIRS, "Rome")
    summary = fold(rome).locator("summary").first
    expect(summary).to_have_text(MORE_SUMMARY)
    summary.click()
    expect(flight_cards(rome)).to_have_count(2)


@ONE_PER_CITY
def test_booking_link_of_a_newly_loaded_flight_resolves(page: Page, app_url: str):
    open_outbound_first(page, app_url)
    rome = city_group(page, OUTBOUND_FLIGHTS, "Rome")
    options = rome.locator("button[aria-pressed]")
    before = options.count()
    confirm_next(page, rome)
    expect(options).not_to_have_count(before, timeout=15_000)
    # The new flights show in the tab the user searched from.
    expect(page.get_by_role("tab", name="Outbound first")).to_have_attribute(
        "aria-selected", "true"
    )

    options.last.click()

    href = attribute(link(combination(page), "round"), "href")
    assert "/booking?" in href
    response = page.request.get(urljoin(page.url, href), max_redirects=0)
    assert response.status == 302


def price_lines(cards: Locator) -> list[tuple[str, str]]:
    """The total and the mark below it of each card."""
    return [price_parts(card) for card in cards.all()]


def assert_surcharges(markers: list[str], prices: list[float]) -> None:
    """The cheapest price is marked ``cheapest``, every other one carries its
    surcharge over the cheapest as ``+€…``."""
    assert len(markers) == len(prices) > 1
    for marker, price in zip(markers, prices, strict=True):
        if price == min(prices):
            assert marker == "cheapest", (marker, price)
        else:
            assert re.fullmatch(rf"\+{AMOUNT}", marker), marker
            assert money(marker) == pytest.approx(price - min(prices))


def single_price(card: Locator, direction: str) -> float:
    """The price of one direction a card names, like ``€80 outbound``."""
    found = re.search(rf"({AMOUNT}) {direction}", card.inner_text())
    assert found, card.inner_text()
    return money(found.group(1))


def test_outbound_first_prices_are_round_trips_with_the_surcharge_over_the_cheapest(
    page: Page, app_url: str
):
    """An outbound flight costs ``from`` its cheapest round trip, compared with
    the cheapest of its city in any sort; a return flight costs the exact
    round trip, compared with the cheapest return flight."""
    open_outbound_first(page, app_url)

    def lines_by_city() -> dict[str, list[tuple[str, str]]]:
        open_all_folds(page)
        return {
            attribute(group, "aria-label"): price_lines(
                group.locator("button[aria-pressed]")
            )
            for group in city_groups(page, OUTBOUND_FLIGHTS).all()
        }

    ascending = lines_by_city()
    assert len(ascending) > 1
    for lines in ascending.values():
        for total, _ in lines:
            assert re.fullmatch(f"from {AMOUNT}", total), total
        assert_surcharges(
            [marker for _, marker in lines], [money(total) for total, _ in lines]
        )

    sort_by(page, "Price")
    descending = lines_by_city()
    assert descending != ascending
    assert {city: sorted(lines) for city, lines in descending.items()} == {
        city: sorted(lines) for city, lines in ascending.items()
    }

    outbound = outbound_cards(page).first
    outbound.click()
    expect(outbound).to_have_attribute("aria-pressed", "true")
    returns = return_cards(page)
    lines = price_lines(returns)
    for total, _ in lines:
        assert re.fullmatch(AMOUNT, total), total
    singles = [single_price(card, "return") for card in returns.all()]
    outbound_price = single_price(outbound, "outbound")
    assert [money(total) - outbound_price for total, _ in lines] == pytest.approx(
        singles
    )
    assert_surcharges([marker for _, marker in lines], singles)


@pytest.mark.parametrize(
    "app_url", [{"per_city": 1, "max_candidates": 2}], indirect=True
)
def test_cities_without_a_confirmed_pair_offer_to_load_theirs(page: Page, app_url: str):
    search(page, app_url)

    pending = last_result(page)[1]["pending"]
    groups = city_groups(page, COMPLETE_PAIRS)
    expect(groups).to_have_count(len(pending), timeout=2000)
    for group in groups.all():
        expect(deep_button(group)).to_be_visible()
    empty = groups.filter(has_not=page.locator("article")).first
    city = city_group(page, COMPLETE_PAIRS, attribute(empty, "aria-label"))
    expect(flight_cards(city)).to_have_count(0)

    confirm_next(page, city)

    expect(flight_cards(city).first).to_be_visible(timeout=15_000)


@ONE_PER_CITY
def test_failed_deep_search_can_be_reopened_in_outbound_first(page: Page, app_url: str):
    page.route(
        "**/cities/**/deep-search",
        lambda route: (
            route.fulfill(status=500, json={"error": "broken"})
            if route.request.method == "POST"
            else route.continue_()
        ),
    )
    open_outbound_first(page, app_url)
    group = city_group(page, OUTBOUND_FLIGHTS, "Rome")

    confirm_next(page, group)

    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("alert")).to_contain_text("broken", timeout=5000)
    dialog.get_by_role("button", name="Close", exact=True).click()
    expect(dialog).to_be_hidden(timeout=2000)
    deep_button(group).click()
    expect(
        dialog.get_by_role("button", name=re.compile(r"Confirm next.*pairs"))
    ).to_be_enabled(timeout=2000)
