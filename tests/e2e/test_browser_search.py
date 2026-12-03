"""The browser search end to end: form, both result views, sorting, time fields."""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from urllib.parse import urljoin

import pytest
from playwright.sync_api import Page, expect


def search(page: Page, app_url: str) -> None:
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    submit.click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)


def money(text: str) -> float:
    return float(re.sub(r"[^\d.]", "", text))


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
    """A date as the interface writes it, like ``24 Mar 2027`` (LOG-DECISION-24)."""
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def en_gb_span(first: date, last: date) -> str:
    """Two dates as the interface writes them, like ``24–28 Mar 2027``."""
    if first.year != last.year:
        return f"{en_gb_date(first)} – {en_gb_date(last)}"
    if first.month != last.month:
        return f"{first.day} {MONTHS[first.month - 1]} – {en_gb_date(last)}"
    return f"{first.day}–{en_gb_date(last)}"


def group_prices(group) -> list[float]:
    """Prices of every card of a city group, including those folded away."""
    texts = group.locator(".trip .trip-heading .price").evaluate_all(
        "nodes => nodes.map(node => node.textContent)"
    )
    return [money(text) for text in texts]


MORE_SUMMARY = r"^\d+ more · €[\d,]+(?: – €[\d,]+)?$"
ONE_PER_CITY = pytest.mark.parametrize("app_url", [{"per_city": 1}], indirect=True)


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
    # Only the price matrix keeps a select, for its departure airport.
    expect(page.locator("#results select:not(.price-matrix select)")).to_have_count(0)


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
    route = second.locator(".route").inner_text()
    second.click()

    expect(second).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#selected-context")).to_contain_text(route)
    expect(page.locator("#returns > .trip").first).to_be_visible()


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


@ONE_PER_CITY
def test_pairs_are_grouped_by_city_with_the_rest_folded_away(page: Page, app_url: str):
    search(page, app_url)

    groups = page.locator("#pairs .city-group")
    expect(groups.first).to_be_visible(timeout=2000)
    expect(page.locator("#context")).to_have_text("7 flight pairs in 4 cities")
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
    expect(more.locator(":scope > summary")).to_contain_text("3 more")
    expect(more.locator(".trip").first).to_be_hidden()
    more.locator(":scope > summary").click()
    expect(more.locator(".trip")).to_have_count(3)
    expect(more.locator(".trip").first).to_be_visible()
    expect(city_group(page, "#pairs", "Lisbon").locator("details.more")).to_have_count(
        0
    )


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
    expect(page.locator("#returns > .trip").first).to_be_visible()


def open_filters(page: Page, app_url: str) -> None:
    page.goto(app_url)
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    page.locator("summary", has_text="More search filters").click()


def test_empty_time_field_is_sent_as_no_bound(page: Page, app_url: str):
    open_filters(page, app_url)
    page.get_by_label("Outbound after", exact=True).fill("15:00")
    page.get_by_label("Return after", exact=True).fill("")

    with page.expect_request("**/api/searches") as posted:
        page.get_by_role("button", name="Search flights").click()
    fields = json.loads(posted.value.post_data)

    assert fields["depart_after"] == "15:00"
    assert fields["return_depart_after"] is None


def test_clear_button_empties_a_time_field_and_sends_no_bound(page: Page, app_url: str):
    open_filters(page, app_url)
    field = page.locator("label", has=page.locator("input[name=depart_after]"))
    time_input = page.locator("input[name=depart_after]")
    clear = page.get_by_role("button", name="Clear outbound after")
    time_input.fill("15:00")
    expect(clear).to_be_visible(timeout=2000)

    clear.click()

    expect(time_input).to_have_value("")
    expect(field.get_by_text("any")).to_be_visible(timeout=2000)
    expect(clear).to_be_hidden(timeout=2000)
    with page.expect_request("**/api/searches") as posted:
        page.get_by_role("button", name="Search flights").click()
    assert json.loads(posted.value.post_data)["depart_after"] is None


def test_clear_button_resets_partially_deleted_native_time_field(
    page: Page, app_url: str
):
    open_filters(page, app_url)
    field = page.get_by_label("Return after", exact=True)
    clear = page.get_by_role("button", name="Clear return after")
    field.fill("16:32")
    field.click(position={"x": 16, "y": 21})
    page.keyboard.press("Backspace")

    expect(field).to_have_value("")
    assert field.evaluate("input => input.validity.badInput")

    clear.click()

    expect(field).to_have_value("")
    assert not field.evaluate("input => input.validity.badInput")
    with page.expect_request("**/api/searches") as posted:
        page.get_by_role("button", name="Search flights").click()
    assert json.loads(posted.value.post_data)["return_depart_after"] is None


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

    first_return = page.locator("#returns > .trip").first
    link = first_return.get_by_role("link", name="Google Flights: Round trip")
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


def option_totals(group) -> list[float]:
    texts = group.locator(".option").all_inner_texts()
    return [
        money(re.search(r"€([\d,]+(?:\.\d{2})?) total", text).group(1))
        for text in texts
    ]


def option_deltas(group) -> list[str]:
    return normalised(group.locator(".option .delta").all_inner_texts())


DELTA = r"^\+€[\d,]+(?:\.\d{2})?$"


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
        expect(options.first.locator(".delta")).to_be_visible(timeout=2000)
        for text in options.all_inner_texts():
            assert re.search(r"€[\d,]+(?:\.\d{2})?\s*total", text), text
            assert re.search(r"\bfrom €[\d,]+(?:\.\d{2})?\s*total", text), text
        totals = option_totals(group)
        deltas = option_deltas(group)
        assert len(deltas) == len(totals)
        for delta in deltas:
            assert re.match(DELTA, delta), delta
        assert [money(delta) for delta in deltas] == pytest.approx(
            [total - min(totals) for total in totals]
        )
        assert deltas.count("+€0") >= 1


def test_return_deltas_are_surcharges_against_the_cheapest_return(
    page: Page, app_url: str
):
    open_outbound_tab(page, app_url)
    outbound = page.locator("#outbounds .option").first
    outbound_price = money(
        re.search(r"€([\d,]+(?:\.\d{2})?) outbound", outbound.inner_text()).group(1)
    )
    outbound.click()
    cards = page.locator("#returns > .trip")
    expect(cards.first.locator(".delta")).to_be_visible(timeout=2000)

    deltas = normalised(cards.locator(".delta").all_inner_texts())
    texts = cards.locator(".trip-heading").all_inner_texts()
    totals = [
        money(re.search(r"€([\d,]+(?:\.\d{2})?) total", text).group(1))
        for text in texts
    ]
    assert len(deltas) == len(totals) > 1
    for delta in deltas:
        assert re.match(DELTA, delta), delta
    parts = [total - outbound_price for total in totals]
    assert [money(delta) for delta in deltas] == pytest.approx(
        [part - min(parts) for part in parts]
    )
    assert "+€0" in deltas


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

    note = page.locator("#selected-context, #returns").filter(
        has_text="one-way tickets"
    )
    expect(note.first).to_be_visible(timeout=2000)


def normalised(texts: list[str]) -> list[str]:
    """Texts with the no-break space of the currency format turned into a blank."""
    return [text.replace("\xa0", " ").strip() for text in texts]


def last_state(responses: list) -> dict:
    """The newest finished search state the page polled."""
    return [r.json() for r in responses if r.ok][-1]


def watch_states(page: Page) -> list:
    responses: list = []
    page.on(
        "response",
        lambda r: (
            responses.append(r)
            if r.request.method == "GET"
            and re.search(r"/api/searches/[0-9a-f]+$", r.url)
            else None
        ),
    )
    return responses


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

    texts = page.locator("#outbounds .option").all_text_contents()
    assert len(texts) > 1
    for text in texts:
        assert re.search(r"from €[\d,]+(?:\.\d{2})? total", text), text
    page.locator("#outbounds .option").first.click()
    totals = normalised(
        page.locator("#returns > .trip .pricebox small").all_inner_texts()
    )
    assert totals
    for total in totals:
        assert re.match(r"^€[\d,]+(?:\.\d{2})? total$", total), total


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
    route = chosen.locator(".route").inner_text()
    chosen.click()
    expect(page.locator("#selected-context")).to_contain_text(route)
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
    expect(page.locator("#selected-context")).to_contain_text(route)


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
    expect(deep_button(city_group(page, "#pairs", "Lisbon"))).to_be_enabled()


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
