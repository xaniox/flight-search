"""The End date starts at the chosen Start date.

End gets the Start date as ``min``, so its calendar opens
there and the days before Start are closed. Without a Start, or with a Start
before the earliest day, End keeps its former ``min``. An End before Start
shows the sentence of the core at the End field. Playwright cannot open the
native calendar, so the tests check ``min``.
"""

from datetime import date, timedelta

from page_helpers import attribute, open_form, submit_button, watch_search_requests
from playwright.sync_api import Page, expect

END_BEFORE_START = "End date is before the start date."


def shifted(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def test_end_starts_at_the_chosen_start_date(page: Page, app_url: str):
    open_form(page, app_url)
    start = page.get_by_label("Start", exact=True)
    end = page.get_by_label("End", exact=True)
    earliest = attribute(start, "min")
    assert end.get_attribute("min") == earliest

    later = shifted(earliest, 5)
    start.fill(later)
    expect(end).to_have_attribute("min", later)

    # A Start before the earliest day of Start leaves End at that
    # earliest day, as an empty Start does.
    start.fill(shifted(earliest, -1))
    expect(end).to_have_attribute("min", earliest)
    start.fill("")
    expect(end).to_have_attribute("min", earliest)


def test_end_before_start_shows_the_sentence_of_the_core_at_the_end_field(
    page: Page, app_url: str
):
    searches = watch_search_requests(page)
    open_form(page, app_url)
    # No estimate of an edit answers, so the message comes from the form
    # itself, not from the 400 of the server.
    page.route("**/api/estimate", lambda route: None)
    start = page.get_by_label("Start", exact=True)
    end = page.get_by_label("End", exact=True)
    earliest = attribute(start, "min")

    start.fill(shifted(earliest, 5))
    end.fill(shifted(earliest, 2))

    error = page.locator("#error-end")
    expect(error).to_have_text(END_BEFORE_START)
    expect(end).to_have_attribute("aria-invalid", "true")
    assert end.evaluate("input => input.validity.rangeUnderflow")
    expect(page.locator("#error-start")).to_have_count(0)
    submit_button(page).click()
    expect(end).to_be_focused()
    assert not searches
