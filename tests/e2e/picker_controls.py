"""Operating the picker combobox in browser tests (design note P1, §4.2).

A picker is found by the name of its combobox, the label above the field:
``Home airports``, ``Destinations``, ``Airlines``, ``Departure airport`` and
``Destination city``.
"""

from __future__ import annotations

import re

from playwright.sync_api import Locator, Page, expect


def combobox(page: Page, name: str) -> Locator:
    return page.get_by_role("combobox", name=name, exact=True)


def field(page: Page, name: str) -> Locator:
    """The visible field around the chips and the search text."""
    return page.locator(".combo-field").filter(has=combobox(page, name))


def listbox(page: Page, name: str) -> Locator:
    """The list the combobox controls (``aria-controls``)."""
    controls = combobox(page, name).get_attribute("aria-controls", timeout=5000)
    assert controls, f"the {name} combobox controls no list"
    return page.locator(f'[id="{controls}"]')


def options(page: Page, name: str) -> Locator:
    return listbox(page, name).get_by_role("option")


def option(page: Page, name: str, label: str | re.Pattern) -> Locator:
    """An option whose name starts with ``label`` (a string) or matches it."""
    pattern = (
        label
        if isinstance(label, re.Pattern)
        # Playwright sends the pattern as /…/, so a slash needs its escape.
        else re.compile(rf"^{re.escape(label)}(?![\w])".replace("/", r"\/"))
    )
    return listbox(page, name).get_by_role("option", name=pattern)


def chips(page: Page, name: str) -> Locator:
    return field(page, name).locator(".selected-chip")


def chip_remove(page: Page, name: str, chip: str) -> Locator:
    return field(page, name).get_by_role("button", name=f"Remove {chip}", exact=True)


def toggle(page: Page, name: str, label: str | re.Pattern, query: str = "") -> None:
    """Opens the picker, searches ``query`` and clicks the option."""
    box = combobox(page, name)
    box.click(timeout=5000)
    box.fill(query)
    row = option(page, name, label)
    expect(row).to_be_visible(timeout=2000)
    row.click()


def choose(page: Page, name: str, label: str | re.Pattern, query: str = "") -> None:
    """Selects the option unless it is selected already."""
    box = combobox(page, name)
    box.click(timeout=5000)
    box.fill(query)
    row = option(page, name, label)
    expect(row).to_be_visible(timeout=2000)
    if row.get_attribute("aria-selected") != "true":
        row.click()
    expect(row).to_have_attribute("aria-selected", "true")


def unchoose(page: Page, name: str, label: str | re.Pattern, query: str = "") -> None:
    """Deselects the option unless it is not selected."""
    box = combobox(page, name)
    box.click(timeout=5000)
    box.fill(query)
    row = option(page, name, label)
    expect(row).to_be_visible(timeout=2000)
    if row.get_attribute("aria-selected") == "true":
        row.click()
    expect(row).to_have_attribute("aria-selected", "false")


def pick_single(page: Page, name: str, text: str) -> None:
    """Types ``text`` into a single picker and takes the first match with Enter."""
    box = combobox(page, name)
    box.click(timeout=5000)
    box.fill(text)
    box.press("Enter")
