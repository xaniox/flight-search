"""Attributes the browser tests read from an element that must carry them."""

from __future__ import annotations

from playwright.sync_api import Locator


def attribute(element: Locator, name: str) -> str:
    """The attribute's value; fails the test when the element lacks it."""
    value = element.get_attribute(name)
    assert value is not None, f"{element} has no {name}"
    return value
