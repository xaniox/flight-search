"""Reading the tab ``Outbound first`` in browser tests.

Both columns show the same selectable card, a ``button.option`` with
``aria-pressed``. The chosen return flight and the chosen
outbound flight form the combination ``#combination``; its ``Round trip`` link
names the pair as ``outbound=<id>&return=<id>``. On a narrow
screen the return flights stand inside ``#outbounds``, right after the chosen
outbound flight, so the outbound cards leave out the cards
inside ``#returns``.
"""

from __future__ import annotations

import re
import weakref
from urllib.parse import parse_qs, urlparse

from attributes import attribute
from playwright.sync_api import (
    FloatRect,
    Locator,
    Page,
    Response,
    ViewportSize,
    expect,
)

PHONE: ViewportSize = {"width": 390, "height": 844}
DESKTOP: ViewportSize = {"width": 1280, "height": 720}
SHORT_DESKTOP: ViewportSize = {"width": 1280, "height": 560}
ROUND_TRIP = "Google Flights: Round trip"
BUTTONS = {
    "outbound": "Google Flights: Outbound",
    "return": "Google Flights: Return",
    "round": ROUND_TRIP,
}
PRICE = r"€([\d,]+(?:\.\d{2})?)"
# The search states each page polled, oldest first.
STATES: weakref.WeakKeyDictionary[Page, list[Response]] = weakref.WeakKeyDictionary()


def watch_states(page: Page) -> list[Response]:
    """The answers to the page's polls of ``/api/searches/<id>``, kept from
    the first call on."""
    if page in STATES:
        return STATES[page]
    responses: list[Response] = []
    page.on(
        "response",
        lambda r: (
            responses.append(r)
            if r.request.method == "GET"
            and re.search(r"/api/searches/[0-9a-f]+$", r.url)
            else None
        ),
    )
    STATES[page] = responses
    return responses


def search(page: Page, app_url: str) -> None:
    watch_states(page)
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    submit.click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)


def open_outbound_first(page: Page, app_url: str) -> None:
    search(page, app_url)
    page.get_by_role("tab", name="Outbound first").click()
    expect(outbound_cards(page).first).to_be_visible(timeout=2000)


def outbound_cards(page: Page) -> Locator:
    return page.locator("#outbounds .option:not(#returns *)")


def return_cards(page: Page) -> Locator:
    return page.locator("#returns .option")


def choose_return(page: Page, index: int) -> None:
    card = return_cards(page).nth(index)
    expect(card).to_be_visible(timeout=2000)
    card.click()
    expect(card).to_have_attribute("aria-pressed", "true")


def combination(page: Page) -> Locator:
    return page.locator("#combination")


def city_group(page: Page, city: str) -> Locator:
    return page.locator("#outbounds .city-group").filter(
        has=page.locator(".city-head strong", has_text=city)
    )


def open_all_folds(page: Page) -> None:
    folds = page.locator("#outbounds details.more:not([open]) > summary")
    while folds.count():
        folds.first.click()


def money(text: str) -> float:
    return float(re.sub(r"[^\d.]", "", text))


def price_parts(card: Locator) -> tuple[str, str]:
    """The total of a card's price box and the line below it, like
    ``('from €297', '+€4')`` or ``('€293', 'cheapest')``."""
    total, rest = card.locator(".pricebox").evaluate(
        """box => {
            const total = box.querySelector('.total').textContent;
            return [total, box.textContent.replace(total, '')];
        }"""
    )
    return clean(total), clean(rest)


def clean(text: str) -> str:
    """A text with the no-break space of the currency format and any run of
    blanks turned into one blank."""
    return " ".join(text.replace("\xa0", " ").split())


def last_result(page: Page) -> tuple[str, dict]:
    """The path and the result of the newest round-trip state the page polled
    since ``search``."""
    for response in reversed(STATES[page]):
        if response.ok:
            result = response.json().get("result") or {}
            if "outbound_choices" in result:
                return urlparse(response.url).path, result
    raise AssertionError("the page polled no round-trip result")


def run_data(page: Page) -> dict:
    """The run the page shows, as the server sent it, and the outbound flight
    of the combination in ``Outbound first`` (``None`` without one)."""
    url, result = last_result(page)
    choices = result["outbound_choices"]
    chosen = link(combination(page), "round")
    return {
        "url": url,
        "pairs": result["pairs"],
        "options": choices["options"],
        "groups": choices["outbound_groups"],
        "returns": choices["returns_by_outbound"],
        "selected": chosen_pair(page)[0] if chosen.count() else None,
    }


def outbound_ids_in_order(page: Page) -> list[str]:
    """The ids of the outbound cards in the order of the page in the default
    sort, price ascending: the city groups, each with its folded cards last."""
    return page.evaluate(
        """async (choices) => {
            const { cityGroups, outboundRows } = await import('/assets/view-model.js');
            const sort = { key: 'price', ascending: true };
            return cityGroups(outboundRows(choices), sort)
                .flatMap((group) => group.rows.map((row) => row.id));
        }""",
        last_result(page)[1]["outbound_choices"],
    )


def link(scope: Locator, which: str) -> Locator:
    return scope.get_by_role("link", name=BUTTONS[which], exact=True)


def chosen_pair(page: Page) -> tuple[str, str]:
    """The ``(outbound id, return id)`` of the combination's round-trip link."""
    href = attribute(link(combination(page), "round"), "href")
    query = parse_qs(urlparse(href).query)
    (outbound,) = query["outbound"]
    (back,) = query["return"]
    return outbound, back


def first_by_price(entries: list[dict]) -> str:
    """The id of the first return entry in the default sort, price ascending."""
    return min(entries, key=lambda entry: (entry["keys"]["price"], entry["rank"]))["id"]


def stop_label(stops: int) -> str:
    return f"{stops} {'stop' if stops == 1 else 'stops'}"


def visible_segment_lines(scope: Locator) -> int:
    return scope.locator(".segments li").evaluate_all(
        "nodes => nodes.filter(node => node.checkVisibility()).length"
    )


def in_viewport(box: FloatRect, viewport: ViewportSize) -> bool:
    return (
        box["y"] >= -0.5
        and box["y"] + box["height"] <= viewport["height"] + 0.5
        and box["x"] >= -0.5
        and box["x"] + box["width"] <= viewport["width"] + 0.5
    )
