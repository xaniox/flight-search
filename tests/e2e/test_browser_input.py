"""Search form persistence through reloads and server restarts."""

import re
from datetime import date, timedelta

import pytest
from picker_controls import chips, choose, combobox, unchoose
from playwright.sync_api import Browser, Page, expect


def submit_button(page: Page):
    return page.get_by_role("button", name="Search flights")


def open_form(page: Page, url: str) -> None:
    page.goto(url)
    expect(submit_button(page)).to_be_enabled()


def advanced_filters(page: Page) -> None:
    page.locator("summary", has_text="More search filters").click()


def form_values(page: Page, name: str) -> list[str]:
    return page.locator("#search").evaluate(
        "(form, name) => new FormData(form).getAll(name)", name
    )


def watch_search_requests(page: Page) -> list:
    requests = []
    page.on(
        "request",
        lambda request: (
            requests.append(request) if "/api/searches" in request.url else None
        ),
    )
    return requests


@pytest.mark.parametrize(
    "app_url", [{"depart_after": "09:00", "allow_codeshare": True}], indirect=True
)
def test_unsent_edits_and_empty_selections_survive_reload(page: Page, app_url: str):
    searches = watch_search_requests(page)
    open_form(page, app_url)
    advanced_filters(page)
    page.get_by_label("Clear outbound after").click()
    page.get_by_label("Return after", exact=True).fill("15:35")
    page.get_by_label("Allow codeshares").uncheck()
    page.locator("[name=depart_days][value=fri]").uncheck()
    page.locator("[name=return_days][value=sat]").check()
    page.locator("[name=return_days][value=sun]").uncheck()
    page.get_by_label("Min. nights").fill("1")
    page.get_by_label("Max. nights").fill("4")

    unchoose(page, "Home airports", "FRA")
    unchoose(page, "Destinations", "Europe and neighbouring countries")

    page.reload()
    expect(submit_button(page)).to_be_enabled()

    expect(combobox(page, "Home airports")).to_have_attribute(
        "placeholder", "Choose home airports"
    )
    expect(combobox(page, "Destinations")).to_have_attribute(
        "placeholder", "Choose region or country"
    )
    expect(chips(page, "Home airports")).to_have_count(0)
    expect(chips(page, "Destinations")).to_have_count(0)
    assert form_values(page, "depart_days") == []
    assert form_values(page, "return_days") == ["sat"]
    expect(page.get_by_label("Outbound after", exact=True)).to_have_value("")
    expect(page.get_by_label("Return after", exact=True)).to_have_value("15:35")
    expect(page.get_by_label("Allow codeshares")).not_to_be_checked()
    expect(page.get_by_label("Min. nights")).to_have_value("1")
    expect(page.get_by_label("Max. nights")).to_have_value("4")
    assert not searches


def test_restored_picker_choices_are_sent_without_restoring_transient_ui(
    page: Page, app_url: str
):
    searches = watch_search_requests(page)
    open_form(page, app_url)
    unchoose(page, "Home airports", "FRA")
    choose(page, "Home airports", "BCN")
    unchoose(page, "Destinations", "Europe and neighbouring countries")
    choose(page, "Destinations", re.compile(r"^Italy"), "Italy")
    choose(page, "Airlines", "LH", "LH")
    combobox(page, "Airlines").fill("LH")
    # Leaving the field closes the list and keeps the typed text unsent.
    combobox(page, "Airlines").press("Tab")

    page.route(
        "**/api/searches",
        lambda route: route.fulfill(status=400, json={"error": "Test answer"}),
    )
    submit_button(page).click()
    # A 400 without a field stands below the form.
    expect(page.locator(".form-error")).to_have_text("Test answer")
    assert len(searches) == 1

    page.reload()
    expect(submit_button(page)).to_be_enabled()

    expect(chips(page, "Home airports")).to_have_text(["BCN"])
    expect(chips(page, "Destinations")).to_have_text(["Italy"])
    expect(chips(page, "Airlines")).to_have_text(["LH"])
    expect(page.locator("#status")).to_be_hidden()
    expect(page.locator("#results")).to_be_hidden()
    expect(combobox(page, "Airlines")).to_have_value("")
    assert len(searches) == 1

    submit_button(page).click()
    expect(page.locator(".form-error")).to_have_text("Test answer")
    assert len(searches) == 2
    assert searches[-1].post_data_json["from"] == ["BCN"]
    assert searches[-1].post_data_json["airlines"] == ["LH"]
    assert searches[-1].post_data_json["region"] == []
    assert searches[-1].post_data_json["countries"] == ["IT"]


def test_restarted_server_restores_dates_and_uses_its_current_date_constraints(
    page: Page, browser: Browser, restartable_server
):
    url, restart = restartable_server
    searches = watch_search_requests(page)
    open_form(page, url)
    start = page.get_by_label("Start", exact=True)
    end = page.get_by_label("End", exact=True)
    initial_start = date.fromisoformat(start.input_value())
    saved_start = (initial_start + timedelta(days=1)).isoformat()
    saved_end = (initial_start + timedelta(days=8)).isoformat()
    start.fill(saved_start)
    end.fill(saved_end)
    new_min = (initial_start + timedelta(days=3)).isoformat()
    new_end = (initial_start + timedelta(days=18)).isoformat()
    restart(start=new_min, end=new_end)

    page.reload()
    expect(submit_button(page)).to_be_enabled()

    expect(start).to_have_value(saved_start)
    expect(end).to_have_value(saved_end)
    expect(start).to_have_attribute("min", new_min)
    expect(end).to_have_attribute("min", new_min)
    assert start.evaluate("field => field.validity.rangeUnderflow")
    submit_button(page).click()
    assert not searches

    fresh_context = browser.new_context()
    try:
        fresh_page = fresh_context.new_page()
        open_form(fresh_page, url)
        expect(fresh_page.get_by_label("Start", exact=True)).to_have_value(new_min)
        expect(fresh_page.get_by_label("End", exact=True)).to_have_value(new_end)
    finally:
        fresh_context.close()


def test_unavailable_storage_still_allows_using_the_form(page: Page, app_url: str):
    page.add_init_script(
        """
        window.storageAttempts = 0;
        Object.defineProperty(window, "localStorage", {
            get: () => {
                window.storageAttempts++;
                throw new DOMException("Storage is blocked", "SecurityError");
            }
        });
        """
    )
    open_form(page, app_url)
    advanced_filters(page)
    page.get_by_label("Max. nights").fill("4")
    page.route(
        "**/api/searches",
        lambda route: route.fulfill(status=400, json={"error": "Test answer"}),
    )
    with page.expect_request("**/api/searches") as request:
        submit_button(page).click()

    body = request.value.post_data_json
    assert body is not None
    assert body["max_nights"] == 4
    assert page.evaluate("window.storageAttempts") > 0
