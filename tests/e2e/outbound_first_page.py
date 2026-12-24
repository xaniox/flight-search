"""Reading the tab ``Outbound first`` in browser tests.

Both columns show the same selectable card, a button with ``aria-pressed``.
The chosen return flight and the chosen outbound flight form the
combination; its ``Round trip`` link names the pair as
``outbound=<id>&return=<id>``. On a narrow screen the return flights stand
inside ``#outbounds``, right after the chosen outbound flight, so the outbound
cards leave out the cards inside ``#returns``.
"""

from __future__ import annotations

from playwright.sync_api import FloatRect, Locator, Page, ViewportSize, expect
from results_page import combination, last_result, search, shown_pair

PHONE: ViewportSize = {"width": 390, "height": 844}
DESKTOP: ViewportSize = {"width": 1280, "height": 720}
SHORT_DESKTOP: ViewportSize = {"width": 1280, "height": 560}


def open_outbound_first(page: Page, app_url: str) -> None:
    search(page, app_url)
    page.get_by_role("tab", name="Outbound first").click()
    expect(outbound_cards(page).first).to_be_visible(timeout=2000)


def outbound_cards(page: Page) -> Locator:
    return page.locator("#outbounds button[aria-pressed]:not(#returns *)")


def outbound_cards_in(scope: Locator) -> Locator:
    """The outbound cards of a city group or of its fold, also hidden ones."""
    return scope.locator("button[aria-pressed]:not(#returns *)")


def return_cards(page: Page) -> Locator:
    return page.locator("#returns button[aria-pressed]")


def choose_return(page: Page, index: int) -> None:
    card = return_cards(page).nth(index)
    expect(card).to_be_visible(timeout=2000)
    card.click()
    expect(card).to_have_attribute("aria-pressed", "true")


def chosen_pair(page: Page) -> tuple[str, str]:
    """The ``(outbound id, return id)`` of the combination."""
    return shown_pair(combination(page))


def open_all_folds(page: Page) -> None:
    folds = page.locator("#outbounds details:not([open]) > summary")
    while folds.count():
        folds.first.click()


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


def first_by_price(entries: list[dict]) -> str:
    """The id of the first return entry in the default sort, price ascending."""
    return min(entries, key=lambda entry: (entry["keys"]["price"], entry["rank"]))["id"]


def in_viewport(box: FloatRect, viewport: ViewportSize) -> bool:
    return (
        box["y"] >= -0.5
        and box["y"] + box["height"] <= viewport["height"] + 0.5
        and box["x"] >= -0.5
        and box["x"] + box["width"] <= viewport["width"] + 0.5
    )
