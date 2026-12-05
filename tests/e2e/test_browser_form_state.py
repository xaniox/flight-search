"""An edit of the search form saves what the form would submit.

The form of a mode is saved under ``flight-search:roundtrip-search-input`` as
the query of the shareable link (LOG-DECISION-64, -65): CLI names, lists with
commas, empty fields left out (LOG-DECISION-62). The form saves only once the
catalogs set it up.
"""

from __future__ import annotations

from urllib.parse import parse_qsl

from picker_controls import choose
from playwright.sync_api import Page, expect

KEY = "flight-search:roundtrip-search-input"


def test_an_edit_saves_what_the_form_would_submit(page: Page, app_url: str):
    page.goto(app_url)
    expect(page.get_by_role("button", name="Search flights")).to_be_enabled()
    page.locator("summary", has_text="More search filters").click()
    page.locator("[name=depart_days][value=mon]").check()
    choose(page, "Airlines", "LH", "LH")
    page.get_by_label("Max. nights").fill("5")

    saved, submitted = page.locator("#search").evaluate(
        "(form, key) => [localStorage.getItem(key), [...new FormData(form)]]",
        KEY,
    )
    saved = [list(entry) for entry in parse_qsl(saved) if entry[0] != "mode"]
    # The controls in the format of the saved query: a list joined with
    # commas, empty fields left out (LOG-DECISION-65).
    controls = {}
    for name, value in submitted:
        controls.setdefault(name, []).append(value)
    expected = [
        [name, ",".join(values)] for name, values in controls.items() if any(values)
    ]
    # The pickers are no form controls (design note
    # §4.2), so their values are compared with the chosen options instead.
    pickers = ("from", "region", "countries", "dest", "airlines")
    assert [entry for entry in saved if entry[0] not in pickers] == expected
    assert [entry for entry in saved if entry[0] in pickers] == [
        ["from", "FRA"],
        ["region", "europe"],
        ["airlines", "LH"],
    ]


def test_an_edit_before_the_catalogs_are_loaded_keeps_the_saved_entries(
    page: Page, app_url: str
):
    """The form saves only once the catalogs set it up, like app.js did: an
    edit while they fail does not overwrite the saved entries."""
    saved = "mode=roundtrip&from=FKB,STR&countries=ES"
    page.goto(app_url)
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
