"""Error answers of the local API that are not JSON."""

from playwright.sync_api import Page, expect

FALLBACK = "Die lokale Suche konnte nicht geladen werden."


def test_html_error_page_from_search_shows_german_fallback(page: Page, app_url: str):
    page.goto(app_url)
    submit = page.get_by_role("button", name="Flüge suchen")
    expect(submit).to_be_enabled()
    page.route(
        "**/api/searches",
        lambda route: route.fulfill(
            status=500,
            content_type="text/html",
            body="<!doctype html><html><body><h1>Internal Server Error</h1>"
            "</body></html>",
        ),
    )

    submit.click()

    status = page.get_by_role("status")
    expect(status.locator("#status-title")).to_have_text("Suche fehlgeschlagen")
    expect(status).to_contain_text(FALLBACK)
    expect(status).not_to_contain_text("Unexpected")


def _submit_with_answer(page: Page, app_url: str, **answer):
    page.goto(app_url)
    submit = page.get_by_role("button", name="Flüge suchen")
    expect(submit).to_be_enabled()
    page.route("**/api/searches", lambda route: route.fulfill(**answer))
    submit.click()
    status = page.get_by_role("status")
    expect(status.locator("#status-title")).to_have_text("Suche fehlgeschlagen")
    return status


def test_null_json_error_body_shows_german_fallback(page: Page, app_url: str):
    status = _submit_with_answer(
        page, app_url, status=500, content_type="application/json", body="null"
    )

    expect(status).to_contain_text(FALLBACK)
    expect(status).not_to_contain_text("null")


def test_invalid_json_in_success_answer_shows_german_fallback(page: Page, app_url: str):
    status = _submit_with_answer(
        page, app_url, status=200, content_type="text/html", body="<html></html>"
    )

    expect(status).to_contain_text(FALLBACK)
    expect(status).not_to_contain_text("Unexpected")


def test_network_error_shows_german_fallback(page: Page, app_url: str):
    """LOG-DECISION-106: a fetch that fails, for example because the local
    server is gone, shows the German message instead of "Failed to fetch"."""
    page.goto(app_url)
    submit = page.get_by_role("button", name="Flüge suchen")
    expect(submit).to_be_enabled()
    page.route("**/api/searches", lambda route: route.abort("connectionrefused"))

    submit.click()

    status = page.get_by_role("status")
    expect(status.locator("#status-title")).to_have_text("Suche fehlgeschlagen")
    expect(status).to_contain_text(FALLBACK)
    expect(status).not_to_contain_text("Failed to fetch")
