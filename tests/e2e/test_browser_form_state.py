"""The search form saves nothing before the catalogs set it up.

The form of a mode is saved under ``flight-search:roundtrip-search-input`` as
the query of the shareable link; ``tests/js/restore-form.test.js`` holds its
format, ``test_browser_input.py`` that edits survive a reload.
"""

from __future__ import annotations

from page_helpers import open_app
from playwright.sync_api import Page

KEY = "flight-search:roundtrip-search-input"


def test_an_edit_before_the_catalogs_are_loaded_keeps_the_saved_entries(
    page: Page, app_url: str
):
    """The form saves only once the catalogs set it up: an
    edit while they fail does not overwrite the saved entries."""
    saved = "mode=roundtrip&origin=FKB,STR&countries=ES"
    open_app(page, app_url)
    page.evaluate(
        "([key, saved]) => localStorage.setItem(key, saved)",
        [KEY, saved],
    )
    page.route(
        "**/api/catalogs",
        lambda route: route.fulfill(
            status=500, content_type="text/html", body="<h1>Error</h1>"
        ),
    )
    with page.expect_response("**/api/catalogs"):
        page.reload()

    page.locator("#search [name=start]").fill("2026-12-10")

    stored = page.evaluate("(key) => localStorage.getItem(key)", KEY)
    assert stored == saved
