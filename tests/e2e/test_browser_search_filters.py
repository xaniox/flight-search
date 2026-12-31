"""Travel controls fit the search form and reach the provider in both modes."""

import pytest
from fake_flights import fake_detail_results, use_provider
from page_helpers import bounds, filters_summary, open_app, submit_button
from picker_controls import combobox, field, listbox
from playwright.sync_api import Page, expect

from flight_search.config import SearchSettings


@pytest.mark.parametrize(
    "mode,width",
    [("Round trip", 390), ("One-way", 402)],
)
@pytest.mark.parametrize(
    "app_url",
    [{"settings": SearchSettings(adults=2, max_stops="1", cabin="PREMIUM_ECONOMY")}],
    indirect=True,
)
def test_travel_settings_follow_the_form_and_its_link(
    page: Page, app_url: str, monkeypatch: pytest.MonkeyPatch, mode: str, width: int
):
    requested: list[SearchSettings] = []

    def flights(origins, destinations, day, restrictions, settings, **kwargs):
        requested.append(settings)
        return fake_detail_results(
            origins, destinations, day, restrictions, settings, **kwargs
        )

    use_provider(monkeypatch, flights)
    page.set_viewport_size({"width": width, "height": 800})
    open_app(page, app_url)
    page.get_by_role("button", name=mode, exact=True).click()
    cabin = combobox(page, "Cabin")
    cabin.click()
    cabin_choices = listbox(page, "Cabin")
    expect(cabin_choices).to_be_visible(timeout=2000)
    expect(cabin).to_have_js_property("tagName", "BUTTON")
    expect(
        cabin_choices.get_by_role("option", name="Premium Economy", exact=True)
    ).to_have_attribute("aria-selected", "true")
    cabin.press("Escape")
    summary = filters_summary(page)
    expect(summary).to_contain_text("2 adults", timeout=2000)
    expect(summary).to_contain_text("Up to 1 stop", timeout=2000)
    summary.click()
    adults = page.get_by_role("spinbutton", name="Adults", exact=True)
    stops = page.get_by_role("group", name="Max. stops", exact=True)
    expect(adults).to_have_value("2")
    expect(stops.get_by_role("radio", name="Up to 1", exact=True)).to_be_checked()

    for layout_width in (width, 1280) if mode == "Round trip" else (width,):
        page.set_viewport_size({"width": layout_width, "height": 800})
        input_height = bounds(page.get_by_label("Start", exact=True))["height"]
        for control in (field(page, "Cabin"), adults):
            assert bounds(control)["height"] >= input_height
        if layout_width == 1280:
            adults_box = bounds(adults)
            stops_box = bounds(stops)
            assert adults_box["x"] + adults_box["width"] <= stops_box["x"]
            assert (
                stops_box["y"] <= adults_box["y"] < stops_box["y"] + stops_box["height"]
            )
        assert page.evaluate("document.documentElement.scrollWidth") == layout_width
    page.set_viewport_size({"width": width, "height": 800})

    cabin.click()
    business = cabin_choices.get_by_role("option", name="Business", exact=True)
    business.click()
    expect(cabin_choices).to_be_hidden()
    adults.fill("3")
    stops.get_by_text("Non-stop", exact=True).click()
    expect(stops.get_by_role("radio", name="Non-stop", exact=True)).to_be_checked()
    link = page.url
    # As in another browser: no saved form, and no reload of this page, which
    # would read that form instead of the link.
    page.evaluate("localStorage.clear()")
    page.goto("about:blank")
    open_app(page, link)
    cabin.click()
    expect(business).to_have_attribute("aria-selected", "true")
    cabin.press("Escape")
    expect(summary).to_contain_text("3 adults", timeout=2000)
    expect(summary).to_contain_text("Non-stop", timeout=2000)
    submit_button(page).click()
    expect(page.locator("#results")).to_be_visible(timeout=15_000)
    assert requested
    assert {(s.adults, s.max_stops, s.cabin) for s in requested} == {
        (3, "0", "BUSINESS")
    }
