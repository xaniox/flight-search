"""A local server that cannot be reached; ``tests/js/api.test.js`` holds the
other broken answers."""

from page_helpers import open_app, submit_button
from playwright.sync_api import Page, expect

FALLBACK = "The local search could not be loaded."


def test_network_error_shows_english_fallback(page: Page, app_url: str):
    """A fetch that fails, for example because the local
    server is gone, shows the English message instead of "Failed to fetch"."""
    open_app(page, app_url)
    submit = submit_button(page)
    page.route("**/api/searches", lambda route: route.abort("connectionrefused"))

    submit.click()

    status = page.get_by_role("status")
    expect(status.locator("#status-title")).to_have_text("Search failed")
    expect(status).to_contain_text(FALLBACK)
    expect(status).not_to_contain_text("Failed to fetch")
    expect(submit).to_be_visible()
