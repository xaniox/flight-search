"""The browser search end to end: form, both result views, sorting, time fields."""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from urllib.parse import urljoin

import pytest
from outbound_first_page import money, price_parts, run_data, search, watch_states
from playwright.sync_api import Page, expect


def day_and_departure(card) -> tuple[str, str]:
    """Day and departure time of an outbound card, like ``('Wed 24 Mar',
    '10:20')``; the context of the return flights names both."""
    when = card.locator(".top strong").inner_text()
    departure = re.search(r"\d{2}:\d{2}", when)
    assert departure, when
    return when.split(" · ")[0].strip(), departure.group()


MONTHS = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]


def en_gb_date(day: date) -> str:
    """A date as the interface writes it, like ``24 Mar 2027``."""
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def en_gb_span(first: date, last: date) -> str:
    """Two dates as the interface writes them, like ``24–28 Mar 2027``."""
    if first.year != last.year:
        return f"{en_gb_date(first)} – {en_gb_date(last)}"
    if first.month != last.month:
        return f"{first.day} {MONTHS[first.month - 1]} – {en_gb_date(last)}"
    return f"{first.day}–{en_gb_date(last)}"


def group_prices(group) -> list[float]:
    """Prices of every card of a city group, including those folded away; a
    pair card shows its price in a price box."""
    texts = group.locator(".trip .trip-heading .pricebox .total").evaluate_all(
        "nodes => nodes.map(node => node.textContent)"
    )
    assert texts, "no card of the group shows a price box in its heading"
    return [money(text) for text in texts]


MORE_SUMMARY = r"^\d+ more · €[\d,]+(?: – €[\d,]+)?$"
ONE_PER_CITY = pytest.mark.parametrize("app_url", [{"per_city": 1}], indirect=True)
TWO_PER_CITY = pytest.mark.parametrize("app_url", [{"per_city": 2}], indirect=True)


def show_one_card_per_city(page: Page) -> None:
    """Answer the run's snapshots with ``per_city`` 1, so the second date
    pair of each city folds away: the server confirms ``per_city`` date pairs
    per city and shows as many, and since one card holds a whole date pair
    only this gives a fold at the start."""

    def rewrite(route) -> None:
        response = route.fetch()
        body = response.json()
        if body.get("result") and "per_city" in body["result"]:
            body["result"]["per_city"] = 1
        route.fulfill(response=response, json=body)

    page.route(re.compile(r".*/api/searches/[^/]+$"), rewrite)


def date_pairs_and_cities(page: Page) -> tuple[int, int]:
    """The number of date pairs and of cities of the run's confirmed pairs."""
    pairs = run_data(page)["pairs"]
    date_pairs = {
        (pair["city_key"], pair["depart_date"], pair["return_date"]) for pair in pairs
    }
    return len(date_pairs), len({pair["city_key"] for pair in pairs})


def city_group(page: Page, panel: str, city: str):
    return page.locator(f"{panel} .city-group").filter(
        has=page.locator(".city-head strong", has_text=city)
    )


def sort_by(page: Page, label: str) -> None:
    """Clicks a button of the sort bar; the first click on the active one
    turns its direction around."""
    page.get_by_role("group", name="Sort results").get_by_role(
        "button", name=label
    ).click()


def test_the_sort_bar_replaces_the_sort_select(page: Page, app_url: str):
    search(page, app_url)

    bar = page.locator("#results").get_by_role("group", name="Sort results")
    expect(bar).to_be_visible()
    expect(bar.get_by_role("button")).to_have_count(3)
    expect(bar.get_by_role("combobox")).to_have_count(0)
    # No select is left in the results, the price matrix included.
    expect(page.locator("#results select")).to_have_count(0)


def test_search_shows_pairs_with_details(page: Page, app_url: str):
    search(page, app_url)

    trips = page.locator("#pairs .trip")
    expect(trips.first).to_be_visible()
    expect(page.locator("#context")).to_contain_text("flight pair")
    expect(
        trips.first.get_by_role("link", name="Google Flights: Outbound")
    ).to_be_visible()


def test_outbound_first_offers_returns_for_the_chosen_outbound(
    page: Page, app_url: str
):
    search(page, app_url)

    page.get_by_role("tab", name="Outbound first").click()
    outbounds = page.locator("#outbounds .option")
    expect(outbounds.nth(1)).to_be_visible()
    second = outbounds.nth(1)
    day, departure = day_and_departure(second)
    second.click()

    expect(second).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#selected-context")).to_contain_text(day)
    expect(page.locator("#selected-context")).to_contain_text(departure)
    expect(page.locator("#returns > .option").first).to_be_visible()


def test_sorting_orders_cards_inside_groups_and_groups_by_first_card(
    page: Page, app_url: str
):
    search(page, app_url)
    groups = page.locator("#pairs .city-group")
    expect(groups.first).to_be_visible(timeout=2000)

    def snapshot():
        return [group_prices(groups.nth(index)) for index in range(groups.count())]

    ascending = snapshot()
    sort_by(page, "Price")
    descending = snapshot()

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

    groups = page.locator("#pairs .city-group")
    expect(groups.first).to_be_visible(timeout=2000)
    date_pairs, cities = date_pairs_and_cities(page)
    assert (date_pairs, cities) == (8, 4)
    expect(page.locator("#context")).to_have_text(
        f"{date_pairs} flight pairs in {cities} cities"
    )
    names = groups.locator(".city-head strong").all_inner_texts()
    assert sorted(name.split(" · ")[0] for name in names) == [
        "Barcelona",
        "Lisbon",
        "Palma",
        "Rome",
    ]
    for index in range(groups.count()):
        expect(groups.nth(index).locator(".group-list > .trip")).to_have_count(
            1, timeout=2000
        )

    rome = city_group(page, "#pairs", "Rome")
    more = rome.locator("details.more")
    expect(more).to_have_count(1, timeout=2000)
    expect(more.locator(":scope > summary")).to_have_text(re.compile(MORE_SUMMARY))
    expect(more.locator(":scope > summary")).to_contain_text("1 more")
    expect(more.locator(".trip").first).to_be_hidden()
    more.locator(":scope > summary").click()
    expect(more.locator(".trip")).to_have_count(1)
    expect(more.locator(".trip").first).to_be_visible()


@ONE_PER_CITY
def test_outbound_groups_fold_extra_options_and_still_show_returns(
    page: Page, app_url: str
):
    search(page, app_url)

    page.get_by_role("tab", name="Outbound first").click()
    groups = page.locator("#outbounds .city-group")
    expect(groups.first).to_be_visible(timeout=2000)
    for index in range(groups.count()):
        expect(groups.nth(index).locator(".group-list > .option")).to_have_count(
            1, timeout=2000
        )

    rome = city_group(page, "#outbounds", "Rome")
    more = rome.locator("details.more")
    expect(more.locator(":scope > summary")).to_have_text(
        re.compile(MORE_SUMMARY), timeout=2000
    )
    expect(more.locator(":scope > summary")).to_contain_text("3 more")
    more.locator(":scope > summary").click()
    expect(more.locator(".option")).to_have_count(3)
    folded = more.locator(".option").first
    expect(folded).to_be_visible()
    folded.click()

    expect(folded).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#returns > .option").first).to_be_visible()


def open_filters(page: Page, app_url: str) -> None:
    watch_states(page)
    page.goto(app_url)
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    page.locator("summary", has_text="More search filters").click()


def test_empty_time_field_is_sent_as_no_bound(page: Page, app_url: str):
    open_filters(page, app_url)
    page.get_by_label("Outbound after", exact=True).fill("15:00")
    page.get_by_label("Return after", exact=True).fill("")

    with page.expect_request("**/api/searches") as posted:
        page.get_by_role("button", name="Search flights").click()
    fields = posted.value.post_data_json
    assert fields is not None

    assert fields["depart_after"] == "15:00"
    assert fields["return_depart_after"] is None


def test_empty_time_field_shows_any_time(page: Page, app_url: str):
    open_filters(page, app_url)
    field = page.locator("label", has=page.locator("input[name=return_arrive_before]"))
    time_input = page.locator("input[name=return_arrive_before]")
    clear = page.get_by_role("button", name="Clear arrive home before")
    time_input.fill("")
    time_input.blur()

    expect(field.get_by_text("any")).to_be_visible(timeout=2000)
    expect(clear).to_be_hidden(timeout=2000)

    time_input.fill("20:30")

    expect(field.get_by_text("any")).to_be_hidden(timeout=2000)
    expect(clear).to_be_visible(timeout=2000)


def deep_button(group):
    return group.get_by_role("button", name=re.compile("Deep search"))


def confirm_next(page: Page, group) -> None:
    button = deep_button(group)
    expect(button).to_be_visible(timeout=2000)
    button.click()
    dialog = page.get_by_role("dialog")
    confirm = dialog.get_by_role("button", name=re.compile(r"Confirm next.*pairs"))
    expect(confirm).to_be_visible(timeout=2000)
    confirm.click()


@ONE_PER_CITY
def test_deep_search_confirms_more_pairs_of_that_city(page: Page, app_url: str):
    search(page, app_url)
    rome = city_group(page, "#pairs", "Rome")
    expect(rome).to_have_count(1, timeout=2000)
    trips = rome.locator(".trip")
    before = trips.count()
    group_count = page.locator("#pairs .city-group").count()

    with page.expect_request(
        lambda request: (
            re.search(r"/api/searches/[^/]+/cities/[^/]+/deep-search$", request.url)
            is not None
            and request.method == "POST"
        )
    ):
        confirm_next(page, rome)

    expect(trips).not_to_have_count(before, timeout=15_000)
    assert trips.count() > before
    expect(rome.locator("details.more")).to_have_attribute("open", "", timeout=2000)
    expect(rome.locator(".trip").last).to_be_visible(timeout=2000)
    assert page.locator("#pairs .city-group").count() == group_count
    expect(deep_button(rome)).to_be_visible()


@ONE_PER_CITY
def test_deep_search_in_outbound_first_loads_more_options(page: Page, app_url: str):
    search(page, app_url)
    page.get_by_role("tab", name="Outbound first").click()
    rome = city_group(page, "#outbounds", "Rome")
    before = rome.locator(".option").count()

    confirm_next(page, rome)

    expect(rome.locator(".option")).not_to_have_count(before, timeout=15_000)
    assert rome.locator(".option").count() > before
    expect(page.get_by_role("tab", name="Outbound first")).to_have_attribute(
        "aria-selected", "true"
    )


@ONE_PER_CITY
def test_booking_link_of_a_newly_loaded_flight_resolves(page: Page, app_url: str):
    search(page, app_url)
    page.get_by_role("tab", name="Outbound first").click()
    rome = city_group(page, "#outbounds", "Rome")
    before = rome.locator(".option").count()
    confirm_next(page, rome)
    expect(rome.locator(".option")).not_to_have_count(before, timeout=15_000)

    rome.locator(".option").last.click()

    combination = page.locator("#combination")
    link = combination.get_by_role("link", name="Google Flights: Round trip")
    expect(link).to_be_visible(timeout=2000)
    href = link.evaluate("node => node.getAttribute('href')")
    assert "/booking?" in href
    response = page.request.get(urljoin(page.url, href), max_redirects=0)
    assert response.status == 302


def open_outbound_tab(page: Page, app_url: str) -> None:
    search(page, app_url)
    page.get_by_role("tab", name="Outbound first").click()
    expect(page.locator("#outbounds .option").first).to_be_visible(timeout=2000)


def open_folded(group) -> None:
    more = group.locator("details.more")
    if more.count() and more.get_attribute("open") is None:
        more.locator(":scope > summary").click()


def option_deltas(group) -> list[str]:
    return normalised(group.locator(".option .delta").all_inner_texts())


def price_lines(cards) -> list[tuple[str, str]]:
    """The total and the line below it of each card's price box."""
    return [price_parts(card) for card in cards.all()]


DELTA = r"^\+€[\d,]+(?:\.\d{2})?$"


def assert_surcharges(markers: list[str], prices: list[float]) -> None:
    """The cheapest price is marked ``cheapest``, every other one carries its
    surcharge over the cheapest as ``+€…``."""
    assert len(markers) == len(prices) > 1
    for marker, price in zip(markers, prices, strict=True):
        if price == min(prices):
            assert marker == "cheapest", (marker, price)
        else:
            assert re.match(DELTA, marker), marker
            assert money(marker) == pytest.approx(price - min(prices))


def test_outbound_deltas_are_surcharges_against_the_cheapest_total(
    page: Page, app_url: str
):
    open_outbound_tab(page, app_url)
    groups = page.locator("#outbounds .city-group")

    assert groups.count() > 1
    for index in range(groups.count()):
        group = groups.nth(index)
        open_folded(group)
        options = group.locator(".option")
        expect(options.first.locator(".pricebox")).to_be_visible(timeout=2000)
        lines = price_lines(options)
        for total, _ in lines:
            assert re.match(r"^from €[\d,]+(?:\.\d{2})?$", total), total
        assert_surcharges(
            [marker for _, marker in lines], [money(total) for total, _ in lines]
        )


def single_price(text: str, direction: str) -> float:
    """The price of one direction a card names, like ``€80 outbound``."""
    found = re.search(rf"€([\d,]+(?:\.\d{{2}})?) {direction}", text)
    assert found, text
    return money(found.group(1))


def test_return_deltas_are_surcharges_against_the_cheapest_return(
    page: Page, app_url: str
):
    open_outbound_tab(page, app_url)
    outbound = page.locator("#outbounds .option").first
    outbound_price = single_price(outbound.inner_text(), "outbound")
    outbound.click()
    cards = page.locator("#returns > .option")
    expect(cards.first.locator(".pricebox")).to_be_visible(timeout=2000)

    lines = price_lines(cards)
    parts = [money(total) - outbound_price for total, _ in lines]
    singles = [
        single_price(text, "return")
        for text in cards.locator("small").all_inner_texts()
    ]
    assert parts == pytest.approx(singles)
    assert_surcharges([marker for _, marker in lines], parts)


def test_outbound_deltas_do_not_depend_on_the_sort_order(page: Page, app_url: str):
    open_outbound_tab(page, app_url)
    rome = city_group(page, "#outbounds", "Rome")
    open_folded(rome)
    expect(rome.locator(".option .delta").first).to_be_visible(timeout=2000)
    ascending = sorted(option_deltas(rome))

    sort_by(page, "Price")
    rome = city_group(page, "#outbounds", "Rome")
    open_folded(rome)
    expect(rome.locator(".option .delta").first).to_be_visible(timeout=2000)

    assert len(ascending) > 1
    assert sorted(option_deltas(rome)) == ascending


def test_return_panel_says_prices_are_sums_of_one_way_tickets(page: Page, app_url: str):
    open_outbound_tab(page, app_url)

    note = page.locator("#selected-context, .col-note, #returns").filter(
        has_text="one-way tickets"
    )
    expect(note.first).to_be_visible(timeout=2000)


def normalised(texts: list[str]) -> list[str]:
    """Texts with the no-break space of the currency format turned into a blank."""
    return [text.replace("\xa0", " ").strip() for text in texts]


def last_state(responses: list) -> dict:
    """The newest finished search state the page polled."""
    return [r.json() for r in responses if r.ok][-1]


@pytest.mark.parametrize(
    "app_url", [{"per_city": 1, "max_candidates": 2}], indirect=True
)
def test_cities_without_a_confirmed_pair_offer_to_load_theirs(page: Page, app_url: str):
    responses = watch_states(page)
    search(page, app_url)

    pending = last_state(responses)["result"]["pending"]
    groups = page.locator("#pairs .city-group")
    expect(groups.first).to_be_visible(timeout=2000)
    expect(groups).to_have_count(len(pending), timeout=2000)
    for index in range(groups.count()):
        expect(deep_button(groups.nth(index))).to_be_visible(timeout=2000)
    empty = groups.filter(has_not=page.locator(".trip"))
    assert empty.count() > 0
    name = empty.first.locator(".city-head strong").inner_text()
    confirm_next(page, empty.first)

    loaded = city_group(page, "#pairs", name)
    expect(loaded.locator(".trip").first).to_be_attached(timeout=15_000)


@pytest.mark.parametrize("app_url", [{"max_candidates": 0}], indirect=True)
def test_nothing_confirmed_but_pending_still_shows_the_results(
    page: Page, app_url: str
):
    search(page, app_url)

    expect(page.locator("#pairs .city-group").first).to_be_visible(timeout=2000)
    expect(deep_button(page.locator("#pairs")).first).to_be_visible()


@ONE_PER_CITY
def test_every_outbound_row_says_from_and_returns_do_not(page: Page, app_url: str):
    open_outbound_tab(page, app_url)

    outbound_totals = [
        total for total, _ in price_lines(page.locator("#outbounds .option"))
    ]
    assert len(outbound_totals) > 1
    for total in outbound_totals:
        assert re.match(r"^from €[\d,]+(?:\.\d{2})?$", total), total
    page.locator("#outbounds .option").first.click()
    expect(page.locator("#returns > .option").first).to_be_visible(timeout=2000)
    totals = [total for total, _ in price_lines(page.locator("#returns > .option"))]
    assert totals
    for total in totals:
        assert re.match(r"^€[\d,]+(?:\.\d{2})?$", total), total


@ONE_PER_CITY
def test_selected_outbound_survives_loading_more_of_another_city(
    page: Page, app_url: str
):
    open_outbound_tab(page, app_url)
    groups = page.locator("#outbounds .city-group")
    names = [
        name.split(" · ")[0]
        for name in groups.locator(".city-head strong").all_inner_texts()
    ]
    index = next(i for i, name in enumerate(names) if i > 0 and name != "Rome")
    chosen_city = names[index]
    chosen = groups.nth(index).locator(".option").first
    label = chosen.locator(".top strong").inner_text()
    day, departure = day_and_departure(chosen)
    chosen.click()
    expect(page.locator("#selected-context")).to_contain_text(day)
    expect(page.locator("#selected-context")).to_contain_text(departure)
    rome = city_group(page, "#outbounds", "Rome")
    before = rome.locator(".option").count()

    confirm_next(page, rome)
    expect(rome.locator(".option")).not_to_have_count(before, timeout=15_000)

    same = (
        city_group(page, "#outbounds", chosen_city)
        .locator(".option")
        .filter(has=page.locator(".top strong", has_text=label))
    )
    expect(same.first).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#selected-context")).to_contain_text(day)
    expect(page.locator("#selected-context")).to_contain_text(departure)


@ONE_PER_CITY
def test_a_new_search_keeps_its_results_when_an_old_deep_search_finishes(
    page: Page, app_url: str, flight_gates
):
    responses = watch_states(page)
    search(page, app_url)
    old = responses[-1].url
    pending = flight_gates.block_next("LIS")
    held = []

    def hold_poll(route):
        held.append(route)

    page.route(old, hold_poll)
    with page.expect_request(
        lambda request: request.method == "GET" and request.url == old
    ) as watched:
        confirm_next(page, city_group(page, "#pairs", "Lisbon"))
    expect(page.get_by_role("button", name="Cancel", exact=True)).to_be_visible(
        timeout=2000
    )
    assert pending.entered.wait(5), "the old job did not reach its flight fetch"
    start = page.locator("#search [name=start]")
    replacement = date.fromisoformat(start.input_value()) + timedelta(days=28)
    page.locator("#search [name=end]").fill(
        (replacement + timedelta(days=2)).isoformat()
    )
    start.fill(replacement.isoformat())

    with (
        page.expect_event(
            "requestfailed", predicate=lambda request: request == watched.value
        ) as failed_poll,
        page.expect_response(
            lambda response: (
                response.request.method == "POST"
                and response.url.startswith(f"{old}/cities/")
                and response.url.endswith("/deep-search/cancel")
            )
        ) as cancelled,
    ):
        page.get_by_role("button", name="Search flights").click()
    assert cancelled.value.status == 202
    assert failed_poll.value.failure == "net::ERR_ABORTED"
    assert held, "the old watch must have sent a poll"
    page.unroute(old, hold_poll)
    headings = page.locator("#pairs .trip-heading")
    # The only date pair of the new range: Friday out, Sunday back (2 nights).
    expected_dates = en_gb_span(replacement, replacement + timedelta(days=2))
    expect(headings.first).to_contain_text(expected_dates, timeout=15_000)
    replacement_headings = headings.all_inner_texts()

    pending.release.set()
    page.wait_for_function(
        """async url => {
            const state = await fetch(url, {cache: 'no-store'}).then(r => r.json());
            const action = Object.values(state.result.actions || {})[0];
            return action && ['done', 'cancelled'].includes(action.status);
        }""",
        arg=old,
        timeout=10_000,
    )
    expect(headings).to_have_text(replacement_headings, use_inner_text=True)
    expect(
        city_group(page, "#pairs", "Lisbon").get_by_role(
            "button", name="Fully searched"
        )
    ).to_be_visible()


@ONE_PER_CITY
def test_failed_deep_search_can_be_reopened_in_outbound_first(page: Page, app_url: str):
    page.route(
        "**/cities/**/deep-search",
        lambda route: (
            route.fulfill(
                status=500,
                content_type="application/json",
                body=json.dumps({"error": "broken"}),
            )
            if route.request.method == "POST"
            else route.continue_()
        ),
    )
    open_outbound_tab(page, app_url)
    group = city_group(page, "#outbounds", "Rome")

    confirm_next(page, group)

    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("alert")).to_contain_text("broken", timeout=5000)
    dialog.get_by_role("button", name="Close", exact=True).click()
    expect(dialog).to_be_hidden(timeout=2000)
    deep_button(group).click()
    expect(
        dialog.get_by_role("button", name=re.compile(r"Confirm next.*pairs"))
    ).to_be_enabled(timeout=2000)


@ONE_PER_CITY
def test_running_deep_search_disables_the_same_city_in_both_tabs(
    page: Page, app_url: str, flight_gates
):
    posts: list = []
    page.on(
        "request",
        lambda r: (
            posts.append(r.url)
            if r.method == "POST" and r.url.endswith("/deep-search")
            else None
        ),
    )
    search(page, app_url)
    pending = flight_gates.block_next("LIS")
    confirm_next(page, city_group(page, "#pairs", "Lisbon"))
    expect(page.get_by_role("button", name="Cancel", exact=True)).to_be_visible(
        timeout=2000
    )

    page.get_by_role("tab", name="Outbound first").click()
    twin = deep_button(city_group(page, "#outbounds", "Lisbon"))
    expect(twin).to_be_disabled(timeout=1000)
    twin.click(force=True)
    assert len(posts) == 1, posts
    pending.release.set()
