"""Where an element lies on the page, for the layout checks of browser tests."""

from __future__ import annotations

from playwright.sync_api import FloatRect, Locator


def bounds(locator: Locator) -> FloatRect:
    """The bounding box of the element; fails the test when it is not visible."""
    box = locator.bounding_box()
    assert box is not None, f"{locator} is not visible"
    return box
