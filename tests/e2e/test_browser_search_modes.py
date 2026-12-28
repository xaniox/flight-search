"""Browser wiring of the independent round-trip and one-way forms and runs."""

import re
from datetime import date, timedelta

import pytest
from page_helpers import bounds, edit_search, filters_summary, open_app, submit_button
from playwright.sync_api import Page, expect
from results_page import COMPLETE_PAIRS, area, flight_cards, search


def test_new_mode_copies_shared_fields_and_saves_its_own_later_edits(
    page: Page, app_url: str
):
    open_app(page, app_url)
    submit = submit_button(page)
    start = page.locator("#search [name=start]")
    initial = date.fromisoformat(start.input_value())
    roundtrip_date = (initial + timedelta(days=1)).isoformat()
    oneway_date = (initial + timedelta(days=2)).isoformat()
    start.fill(roundtrip_date)

    page.get_by_text("One-way", exact=True).click()
    expect(start).to_have_value(roundtrip_date)
    filters_summary(page).click()
    expect(page.locator("[name=min_nights]")).to_have_count(0)
    expect(page.locator("[name=return_days]")).to_have_count(0)
    weekdays = page.locator("[name=depart_days]")
    assert weekdays.count() == 7
    assert page.locator("[name=depart_days]:checked").count() == 7
    start.fill(oneway_date)

    page.get_by_text("Round trip", exact=True).click()
    expect(start).to_have_value(roundtrip_date)
    page.reload()
    expect(submit).to_be_enabled()
    page.get_by_text("One-way", exact=True).click()
    expect(start).to_have_value(oneway_date)


def test_switching_modes_preserves_the_completed_roundtrip_without_searching_again(
    page: Page, app_url: str
):
    search(page, app_url)
    roundtrip = flight_cards(area(page, COMPLETE_PAIRS)).first
    expect(roundtrip).to_be_visible()
    text = roundtrip.inner_text()
    new_starts = []

    def record(request):
        if request.method == "POST" and request.url.endswith("/api/searches"):
            new_starts.append(request.url)

    page.on("request", record)
    edit_search(page)
    page.get_by_text("One-way", exact=True).click()
    expect(roundtrip).to_be_hidden()
    page.get_by_text("Round trip", exact=True).click()
    expect(roundtrip).to_have_text(text, use_inner_text=True)
    assert new_starts == []


@pytest.mark.parametrize("accept", [True, False], ids=["accept", "dismiss"])
def test_submitting_in_the_other_mode_asks_before_stopping_the_active_search(
    page: Page, app_url: str, accept: bool
):
    starts, cancels, dialogs = [], [], []
    finish_roundtrip = False

    def start(route):
        mode = route.request.post_data_json["mode"]
        starts.append(mode)
        route.fulfill(status=202, json={"id": mode})

    def cancel(route):
        cancels.append(route.request.url)
        route.fulfill(status=202, json={"status": "cancelling"})

    def roundtrip_state(route):
        if finish_roundtrip:
            route.fulfill(
                json={
                    "status": "done",
                    "warnings": [],
                    "result": {
                        "pairs": [],
                        "outbound_choices": {"outbound_groups": []},
                    },
                }
            )
        else:
            route.fulfill(
                json={"status": "running", "phase": "Pricing destinations", "total": 1}
            )

    def answer(dialog):
        dialogs.append(dialog.message)
        if accept:
            dialog.accept()
        else:
            dialog.dismiss()

    page.route("**/api/searches", start)
    page.route("**/api/searches/roundtrip", roundtrip_state)
    page.route("**/api/searches/roundtrip/cancel", cancel)
    page.route(
        "**/api/searches/oneway",
        lambda route: route.fulfill(
            json={"status": "done", "warnings": [], "result": {"count": 0}}
        ),
    )
    page.on("dialog", answer)
    open_app(page, app_url)
    submit = submit_button(page)
    title = page.locator("#status-title")
    submit.click()
    expect(title).to_have_text("Pricing destinations")

    page.get_by_text("One-way", exact=True).click()
    submit.click()

    if accept:
        expect(title).to_have_text("No one-way flights found")
        expect(submit).to_be_enabled()
        page.get_by_text("Round trip", exact=True).click()
        expect(title).to_have_text("Search cancelled")
        assert starts == ["roundtrip", "oneway"]
        assert cancels == [f"{app_url}/api/searches/roundtrip/cancel"]
    else:
        page.get_by_text("Round trip", exact=True).click()
        expect(title).to_have_text("Pricing destinations")
        expect(submit).to_be_disabled()
        finish_roundtrip = True
        expect(title).to_have_text("No confirmed pairs found")
        expect(submit).to_be_enabled()
        assert starts == ["roundtrip"]
        assert cancels == []
    assert dialogs == ["Cancel the running search?"]


@pytest.mark.parametrize("oneway", [False, True], ids=["roundtrip", "oneway"])
def test_editing_the_form_after_a_search_marks_the_visible_results(
    page: Page, app_url: str, oneway: bool
):
    """A search with results folds the form away; ``Edit search`` opens it."""
    search(page, app_url, oneway=oneway)
    expect(submit_button(page)).to_be_hidden()
    toggle = page.get_by_role("button", name=re.compile("^(Edit|Hide) search$"))
    summary = page.get_by_text(re.compile("^(Round trip|One-way) · "))
    expect(summary).to_be_visible()
    # The action keeps its place, also on a phone.
    for width in (390, 1280):
        page.set_viewport_size({"width": width, "height": 800})
        folded = bounds(toggle)
        toggle.click()
        expect(summary).to_be_hidden()
        opened = bounds(toggle)
        assert (opened["x"] + opened["width"], opened["y"]) == pytest.approx(
            (folded["x"] + folded["width"], folded["y"]), abs=1
        )
        toggle.click()
    edit_search(page)
    hint = page.get_by_text("Form changed – search again", exact=True)
    expect(hint).to_be_hidden()
    end = page.locator("#search [name=end]")
    old_end = end.input_value()

    end.fill((date.fromisoformat(old_end) + timedelta(days=1)).isoformat())

    expect(hint).to_be_visible()
    expect(page.locator("#results")).to_be_visible()
    end.fill(old_end)
    expect(hint).to_be_hidden()
