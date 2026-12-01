"""The sort bar of the result area as a component (design note §7, level 4).

The test mounts ``/assets/results/sort-bar.js`` alone with
``createApp(SortBar).mount(div)``. The component reads and changes
``store.view.sort`` of the shared store in ``/assets/store.js``.

The bar is a group named ``Ergebnisliste sortieren`` with one button per
criterion, ``Preis``, ``Reisezeit`` and ``Stopps`` (LOG-REQUIREMENT-12,
LOG-REQUIREMENT-15). The active one is ``aria-pressed="true"``. Each button
shows an arrow, ``↑`` for ascending and ``↓`` for descending, hidden from
assistive technology, and says the direction in words, `` aufsteigend`` or
`` absteigend``, as part of its accessible name. A button that is not active
shows ascending, the direction it starts with.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect


@pytest.fixture
def bar(page: Page, app_url: str):
    page.goto(app_url)
    page.evaluate(
        """async () => {
            const { createApp } = await import('/assets/vendor/vue.esm-browser.prod.js');
            const { default: SortBar } = await import('/assets/results/sort-bar.js');
            const host = document.createElement('div');
            host.id = 'sort-bar-fixture';
            document.body.append(host);
            const { createStore, storeKey } = await import('/assets/store.js');
            createApp(SortBar).provide(storeKey, createStore()).mount(host);
        }"""
    )
    return page.locator("#sort-bar-fixture").get_by_role(
        "group", name="Ergebnisliste sortieren"
    )


def sort_state(page: Page) -> dict:
    return page.evaluate(
        """async () => {
            const { storeKey } = await import('/assets/store.js');
            const app = document.querySelector('#sort-bar-fixture').__vue_app__;
            const store = app._context.provides[storeKey];
            return { ...store.view.sort };
        }"""
    )


def button(bar, label: str):
    return bar.get_by_role("button", name=label)


def arrow(bar, label: str):
    return button(bar, label).locator("[aria-hidden='true']")


def test_the_bar_has_one_button_per_criterion_price_ascending_first(bar):
    expect(bar.get_by_role("button")).to_have_count(3)
    for label in ("Preis", "Reisezeit", "Stopps"):
        expect(button(bar, label)).to_have_accessible_name(f"{label} aufsteigend")
        expect(arrow(bar, label)).to_have_text("↑")
    expect(button(bar, "Preis")).to_have_attribute("aria-pressed", "true")
    expect(button(bar, "Reisezeit")).to_have_attribute("aria-pressed", "false")
    expect(button(bar, "Stopps")).to_have_attribute("aria-pressed", "false")


def test_clicking_the_active_button_turns_arrow_and_direction_around(page: Page, bar):
    button(bar, "Preis").click()

    expect(arrow(bar, "Preis")).to_have_text("↓")
    expect(button(bar, "Preis")).to_have_accessible_name("Preis absteigend")
    expect(button(bar, "Preis")).to_have_attribute("aria-pressed", "true")
    assert sort_state(page) == {"key": "price", "ascending": False}

    button(bar, "Preis").click()

    expect(arrow(bar, "Preis")).to_have_text("↑")
    assert sort_state(page) == {"key": "price", "ascending": True}


def test_clicking_another_button_makes_it_active_ascending(page: Page, bar):
    button(bar, "Preis").click()
    button(bar, "Stopps").click()

    expect(button(bar, "Stopps")).to_have_attribute("aria-pressed", "true")
    expect(button(bar, "Preis")).to_have_attribute("aria-pressed", "false")
    expect(arrow(bar, "Stopps")).to_have_text("↑")
    assert sort_state(page) == {"key": "stops", "ascending": True}

    button(bar, "Stopps").click()

    expect(button(bar, "Stopps")).to_have_accessible_name("Stopps absteigend")
    assert sort_state(page) == {"key": "stops", "ascending": False}


def test_the_direction_turns_around_by_keyboard(page: Page, bar):
    """Plan acceptance 6: the sort direction can be switched by keyboard."""
    button(bar, "Reisezeit").focus()
    page.keyboard.press("Enter")
    expect(button(bar, "Reisezeit")).to_have_attribute("aria-pressed", "true")
    page.keyboard.press("Space")

    expect(arrow(bar, "Reisezeit")).to_have_text("↓")
    assert sort_state(page) == {"key": "travel", "ascending": False}
