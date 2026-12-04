"""Browser wiring of the independent round-trip and one-way forms and runs."""

from datetime import date, timedelta

import pytest
from picker_controls import chips
from playwright.sync_api import Page, expect
from test_browser_search import search


def test_new_mode_copies_shared_fields_and_saves_its_own_later_edits(
    page: Page, app_url: str
):
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    start = page.locator("#search [name=start]")
    initial = date.fromisoformat(start.input_value())
    roundtrip_date = (initial + timedelta(days=1)).isoformat()
    oneway_date = (initial + timedelta(days=2)).isoformat()
    start.fill(roundtrip_date)

    page.get_by_text("One-way", exact=True).click()
    expect(start).to_have_value(roundtrip_date)
    page.locator("summary", has_text="More search filters").click()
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
    roundtrip = page.locator("#pairs .trip").first
    expect(roundtrip).to_be_visible()
    text = roundtrip.inner_text()
    new_starts = []

    def record(request):
        if request.method == "POST" and request.url.endswith("/api/searches"):
            new_starts.append(request.url)

    page.on("request", record)
    page.get_by_text("One-way", exact=True).click()
    expect(roundtrip).to_be_hidden()
    page.get_by_text("Round trip", exact=True).click()
    expect(roundtrip).to_have_text(text, use_inner_text=True)
    assert new_starts == []


def test_reload_copies_origins_and_period_from_the_only_saved_oneway_form(
    page: Page, app_url: str
):
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
    expect(submit).to_be_enabled()
    catalogs = page.request.get(f"{app_url}/api/catalogs").json()
    day = date.fromisoformat(catalogs["defaults"]["start"]) + timedelta(days=1)
    start, end = day.isoformat(), (day + timedelta(days=5)).isoformat()
    page.evaluate(
        """async (saved) => {
            const { formKeys } = await import('/assets/store.js');
            localStorage.setItem(formKeys.oneway, saved);
        }""",
        # The saved query of the form (LOG-DECISION-64, -65).
        f"mode=oneway&from=BCN&start={start}&end={end}",
    )

    page.reload()

    expect(page.get_by_text("Round trip", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(page.locator("#search [name=start]")).to_have_value(start)
    expect(page.locator("#search [name=end]")).to_have_value(end)
    expect(chips(page, "Home airports")).to_have_text(["BCN"])


@pytest.mark.parametrize("accept", [True, False], ids=["accept", "dismiss"])
def test_submitting_in_the_other_mode_asks_before_stopping_the_active_search(
    page: Page, app_url: str, accept: bool
):
    starts, cancels, dialogs = [], [], []
    finish_roundtrip = False

    def start(route):
        mode = route.request.post_data_json["type"]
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
    page.goto(app_url)
    submit = page.get_by_role("button", name="Search flights")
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


def test_editing_the_form_after_a_search_marks_the_visible_results(
    page: Page, app_url: str
):
    search(page, app_url)
    hint = page.get_by_text("Form changed – search again", exact=True)
    expect(hint).to_be_hidden()
    end = page.locator("#search [name=end]")
    old_end = end.input_value()

    end.fill((date.fromisoformat(old_end) + timedelta(days=1)).isoformat())

    expect(hint).to_be_visible()
    expect(page.locator("#results")).to_be_visible()
    end.fill(old_end)
    expect(hint).to_be_hidden()
