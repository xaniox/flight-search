"""A real browser opens the deep-search dialog and observes its job toast."""

import re
import time
from datetime import date, timedelta

import pytest
from playwright.sync_api import Page, expect
from test_browser_search import ONE_PER_CITY, city_group, search


@ONE_PER_CITY
def test_deep_search_dialog_shows_both_roundtrip_choices_and_can_cancel(
    page: Page, app_url: str, flight_gates
):
    search(page, app_url)
    lisbon = city_group(page, "#pairs", "Lisbon")
    action = lisbon.get_by_role("button", name=re.compile("Gezielt nachsuchen"))
    expect(action).to_be_visible(timeout=2000)
    action.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible(timeout=2000)
    confirm = dialog.get_by_role(
        "button", name=re.compile(r"Nächste.*Paare bestätigen")
    )
    expect(confirm).to_be_visible(timeout=2000)
    expect(
        dialog.get_by_role("button", name=re.compile("Alle Tage dieser Stadt"))
    ).to_be_visible(timeout=2000)
    expect(dialog).to_contain_text(re.compile(r"≈\s*\d+"), timeout=2000)

    fetch = flight_gates.block_next("LIS")
    with deep_search_started(page) as started:
        confirm.click()
    assert fetch.entered.wait(5), "the job did not reach its flight fetch"
    expect(dialog).to_be_hidden(timeout=2000)
    cancel = page.get_by_role("button", name="Abbrechen", exact=True)
    expect(cancel).to_be_visible(timeout=2000)
    with deep_search_cancelled(page, run_url(started.value)) as cancelled:
        cancel.click()
    assert cancelled.value.status == 202
    fetch.release.set()
    expect(cancel).to_be_hidden(timeout=5000)
    expect(page.locator(".toast").filter(has_text="Lisbon")).to_contain_text(
        "abgebrochen"
    )
    expect(lisbon.locator(".trip").first).to_be_visible(timeout=2000)


def job_toast(page: Page, control, city: str):
    """The innermost element around a toast control that names the city."""
    return page.locator("*", has=control).filter(has_text=city).last


@ONE_PER_CITY
def test_running_deep_search_shows_city_and_progress_in_a_toast(
    page: Page, app_url: str, flight_gates
):
    search(page, app_url)
    fetch = flight_gates.block_next("LIS")
    city_group(page, "#pairs", "Lisbon").get_by_role(
        "button", name=re.compile("Gezielt nachsuchen")
    ).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name=re.compile("Alle Tage dieser Stadt")).click()

    cancel = page.get_by_role("button", name="Abbrechen", exact=True)
    expect(cancel).to_be_visible(timeout=2000)
    toast = job_toast(page, cancel, "Lisbon")
    expect(toast.locator(".city-group")).to_have_count(0)
    expect(toast).to_contain_text(re.compile(r"\d+\s*/\s*\d+"), timeout=2000)
    assert fetch.entered.wait(5), "the job did not reach its flight fetch"
    fetch.release.set()


@ONE_PER_CITY
def test_finished_deep_search_names_new_results_and_leads_to_the_city(
    page: Page, app_url: str
):
    page.set_viewport_size({"width": 1280, "height": 600})
    search(page, app_url)
    lisbon = city_group(page, "#pairs", "Lisbon")
    lisbon.get_by_role("button", name=re.compile("Gezielt nachsuchen")).click()
    page.get_by_role("dialog").get_by_role(
        "button", name=re.compile("Alle Tage dieser Stadt")
    ).click()

    show = page.get_by_text("anzeigen", exact=True)
    expect(show).to_be_visible(timeout=15_000)
    notice = job_toast(page, show, "Lisbon")
    expect(notice.locator(".city-group")).to_have_count(0)
    expect(notice).to_contain_text(re.compile(r"\d+\s+neue"))
    page.evaluate("window.scrollTo(0, 0)")
    show.click()
    expect(lisbon).to_be_in_viewport(timeout=2000)


@ONE_PER_CITY
def test_an_estimated_date_pair_can_be_checked_from_the_matrix(
    page: Page, app_url: str
):
    search(page, app_url)
    matrix = page.get_by_role("table", name="Preismatrix")
    expect(matrix).to_be_visible(timeout=2500)
    page.get_by_text("Hinflug × Rückflug", exact=True).click(timeout=2500)
    page.get_by_label("Zielstadt").select_option(label="Lisbon", timeout=2500)
    estimates = matrix.get_by_role("cell").filter(has_text="≈")
    expect(estimates.first).to_be_visible(timeout=2500)
    before = estimates.count()

    estimates.first.click()
    dialog = page.get_by_role("dialog")
    check = dialog.get_by_role("button", name=re.compile("Dieses Datumspaar prüfen"))
    expect(check).to_be_visible(timeout=2000)
    expect(dialog).to_contain_text(re.compile(r"≈\s*2\b"))
    check.click()

    expect(estimates).to_have_count(before - 1, timeout=15_000)


@ONE_PER_CITY
def test_oneway_deep_search_offers_one_way_with_its_estimate(page: Page, app_url: str):
    page.goto(app_url)
    submit = page.get_by_role("button", name="Flüge suchen")
    expect(submit).to_be_enabled()
    first_day = date.fromisoformat(page.locator("#search [name=start]").input_value())
    page.get_by_text("Einweg", exact=True).click(timeout=2500)
    page.locator("#search [name=end]").fill((first_day + timedelta(days=1)).isoformat())
    submit.click()
    rome = city_group(page, "#results", "Rome")
    expect(rome).to_be_visible(timeout=15_000)
    action = rome.get_by_role("button", name=re.compile("Gezielt nachsuchen"))
    expect(action).to_be_visible(timeout=15_000)

    action.click()

    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible(timeout=2000)
    # Two airports of Rome, each on two admissible days.
    choice = dialog.get_by_role(
        "button", name=re.compile(r"Alle Tage dieser Stadt\s*\(≈\s*4\)")
    )
    expect(choice).to_have_count(1, timeout=2000)
    expect(
        dialog.get_by_role("button", name=re.compile("Paare bestätigen"))
    ).to_have_count(0)
    expect(dialog.get_by_role("button", name=re.compile("Datumspaar"))).to_have_count(0)


@pytest.mark.parametrize(
    "app_url",
    [{"per_city": 1, "return_days": ("sat", "sun"), "min_nights": 1, "max_nights": 2}],
    indirect=True,
)
def test_an_estimated_return_alternative_can_be_checked_from_the_overview(
    page: Page, app_url: str
):
    search(page, app_url)
    matrix = page.get_by_role("table", name="Preismatrix")
    expect(matrix).to_be_visible(timeout=2500)
    lisbon = matrix.get_by_role("row").filter(has_text="Lisbon")
    estimated = lisbon.get_by_role("button").filter(has_text="≈")
    expect(estimated.first).to_be_visible(timeout=2500)
    before = estimated.count()

    estimated.first.click()
    alternative = page.locator(".matrix-alternatives li").filter(has_text="≈").first
    expect(alternative).to_be_visible(timeout=2000)
    check = alternative.get_by_role("button", name="prüfen", exact=True)
    expect(check).to_be_visible(timeout=2000)
    check.click()

    dialog = page.get_by_role("dialog")
    start = dialog.get_by_role(
        "button", name=re.compile(r"Dieses Datumspaar prüfen\s*\(≈\s*2\)")
    )
    expect(start).to_be_visible(timeout=2000)
    start.click()

    expect(estimated).to_have_count(before - 1, timeout=15_000)


# --- Review fixes of slice 8: polling survives a failure (LOG-DECISION-128),
# the toast uses the server's total, ≈ 0 is greyed out and a 409 on cancel is
# ignored (LOG-DECISION-130) ---

RUN_STATE = re.compile(r"/api/searches/[0-9a-f]+$")


def start_all_days(page: Page, city: str = "Lisbon"):
    city_group(page, "#pairs", city).get_by_role(
        "button", name=re.compile("Gezielt nachsuchen")
    ).click()
    dialog = page.get_by_role("dialog")
    choice = dialog.get_by_role("button", name=re.compile("Alle Tage dieser Stadt"))
    expect(choice).to_be_enabled(timeout=2000)
    choice.click()


class HeldPolls:
    """Holds every poll of the run state until released."""

    def __init__(self, page: Page):
        self.page = page
        self.routes = []
        page.route(RUN_STATE, lambda route: self.routes.append(route))

    def release(self):
        self.page.unroute(RUN_STATE)
        for route in self.routes:
            route.continue_()


@ONE_PER_CITY
def test_one_failed_poll_does_not_end_the_watch_of_a_running_deep_search(
    page: Page, app_url: str, flight_gates
):
    search(page, app_url)
    fetch = flight_gates.block_next("LIS")
    failed = []

    def fail_first_poll(route):
        if not failed:
            failed.append(route.request.url)
            route.abort()
        else:
            route.continue_()

    page.route(RUN_STATE, fail_first_poll)
    with page.expect_event(
        "requestfailed", predicate=lambda request: RUN_STATE.search(request.url)
    ):
        start_all_days(page)
    fetch.release.set()

    show = page.get_by_text("anzeigen", exact=True)
    expect(show).to_be_visible(timeout=15_000)
    assert failed
    notice = job_toast(page, show, "Lisbon")
    expect(notice).to_contain_text(re.compile(r"\d+\s+neue"))
    expect(page.locator(".toasts")).not_to_contain_text("fehlgeschlagen")


@ONE_PER_CITY
def test_polls_that_keep_failing_end_in_an_error_toast(
    page: Page, app_url: str, flight_gates
):
    search(page, app_url)
    fetch = flight_gates.block_next("LIS")
    page.clock.install()
    page.clock.pause_at(page.evaluate("new Date(Date.now() + 1000).toISOString()"))
    page.evaluate(
        """() => {
            const schedule = window.setTimeout;
            let delays = 0;
            window.setTimeout = (callback, delay, ...args) => {
                if (delay === 350) document.documentElement.dataset.pollDelays = ++delays;
                return schedule(callback, delay, ...args);
            };
        }"""
    )
    failed = []

    def fail_poll(route):
        failed.append(route.request.url)
        route.abort()

    page.route(RUN_STATE, fail_poll)
    toasts = page.locator(".toasts")
    with page.expect_event(
        "requestfailed", predicate=lambda request: RUN_STATE.search(request.url)
    ):
        start_all_days(page)

    for failed_count in (1, 2):
        expect(page.locator("html")).to_have_attribute(
            "data-poll-delays", str(failed_count)
        )
        assert len(failed) == failed_count
        expect(toasts).not_to_contain_text("Nachsuche fehlgeschlagen")
        page.clock.run_for(349)
        assert len(failed) == failed_count
        with page.expect_event(
            "requestfailed", predicate=lambda request: RUN_STATE.search(request.url)
        ):
            page.clock.run_for(1)

    assert len(failed) == 3
    expect(toasts).to_contain_text("Nachsuche fehlgeschlagen")
    assert fetch.entered.wait(5), "the job did not reach its flight fetch"
    fetch.release.set()


@ONE_PER_CITY
def test_running_toast_counts_against_the_total_the_server_answered(
    page: Page, app_url: str, flight_gates
):
    search(page, app_url)
    fetch = flight_gates.block_next("LIS")

    def stale_estimate(route):
        if route.request.method != "GET":
            route.continue_()
            return
        answer = route.fetch()
        choices = [
            {**choice, "requests": choice["requests"] + 90}
            for choice in answer.json()["choices"]
        ]
        route.fulfill(response=answer, json={"choices": choices})

    page.route(re.compile(r"/deep-search(\?.*)?$"), stale_estimate)
    held = HeldPolls(page)
    try:
        with page.expect_response(
            lambda response: (
                response.request.method == "POST"
                and response.url.endswith("/deep-search")
            )
        ) as started:
            start_all_days(page)
        total = started.value.json()["total"]
        cancel = page.get_by_role("button", name="Abbrechen", exact=True)
        expect(cancel).to_be_visible(timeout=2000)
        toast = job_toast(page, cancel, "Lisbon")
        expect(toast).to_contain_text(
            re.compile(rf"\b0\s*/\s*{total}(?!\d)"), timeout=2000
        )
    finally:
        fetch.release.set()
        held.release()
    expect(page.get_by_text("anzeigen", exact=True)).to_be_visible(timeout=15_000)


@ONE_PER_CITY
def test_a_choice_estimated_at_zero_requests_is_shown_greyed_out(
    page: Page, app_url: str
):
    search(page, app_url)
    start_all_days(page)
    expect(page.get_by_text("anzeigen", exact=True)).to_be_visible(timeout=15_000)

    city_group(page, "#pairs", "Lisbon").get_by_role(
        "button", name=re.compile("Gezielt nachsuchen")
    ).click()
    dialog = page.get_by_role("dialog")
    nothing_left = dialog.get_by_role(
        "button", name=re.compile(r"Alle Tage dieser Stadt\s*\(≈\s*0\)")
    )
    expect(nothing_left).to_be_visible(timeout=2000)
    expect(nothing_left).to_be_disabled()


@ONE_PER_CITY
def test_a_409_on_cancel_shows_no_raw_error_in_the_toast(
    page: Page, app_url: str, flight_gates
):
    search(page, app_url)
    fetch = flight_gates.block_next("LIS")
    page.route(
        re.compile(r"/deep-search/cancel$"),
        lambda route: route.fulfill(
            status=409, json={"error": "No deep search of this city is running."}
        ),
    )
    held = HeldPolls(page)
    try:
        start_all_days(page)
        cancel = page.get_by_role("button", name="Abbrechen", exact=True)
        expect(cancel).to_be_visible(timeout=2000)
        toast = job_toast(page, cancel, "Lisbon")
        with page.expect_response(re.compile(r"/deep-search/cancel$")):
            cancel.click()
        page.wait_for_timeout(500)
        expect(toast).not_to_contain_text("No deep search")
        expect(toast.locator(".error")).to_have_count(0)
    finally:
        fetch.release.set()
        held.release()
    expect(page.get_by_text("anzeigen", exact=True)).to_be_visible(timeout=15_000)


# --- Review fixes of PR E, round 1: the watch of a deep search ends only when
# its run is replaced, a poll merges the actions instead of replacing them, the
# toasts come from the runs of both modes, and replacing a run cancels its
# running deep searches (LOG-DECISION-193) ---


def run_url(response) -> str:
    """The URL of the run whose deep search answered ``response``."""
    return response.url.split("/cities/")[0]


def server_actions(page: Page, url: str) -> dict:
    return page.request.get(url).json()["result"]["actions"]


def wait_for_server(page: Page, url: str, done, timeout: float = 15.0) -> dict:
    """Asks the server, past the page's routes, until ``done(actions)`` holds."""
    deadline = time.monotonic() + timeout
    while True:
        actions = server_actions(page, url)
        if done(actions):
            return actions
        if time.monotonic() > deadline:
            raise AssertionError(
                f"actions at {url} did not reach expected state: {actions}"
            )
        page.wait_for_timeout(25)


def deep_search_started(page: Page):
    return page.expect_response(
        lambda response: (
            response.request.method == "POST" and response.url.endswith("/deep-search")
        )
    )


def deep_search_cancelled(page: Page, run: str):
    return page.expect_response(
        lambda response: (
            response.request.method == "POST"
            and response.url.startswith(f"{run}/cities/")
            and response.url.endswith("/deep-search/cancel")
        ),
        timeout=10_000,
    )


@ONE_PER_CITY
def test_a_failed_new_search_keeps_watching_the_running_deep_search(
    page: Page, app_url: str, flight_gates
):
    search(page, app_url)
    fetch = flight_gates.block_next("LIS")
    start_all_days(page)
    expect(page.get_by_role("button", name="Abbrechen", exact=True)).to_be_visible(
        timeout=2000
    )
    page.route(
        re.compile(r"/api/searches$"),
        lambda route: (
            route.fulfill(status=500, json={"error": "kaputt"})
            if route.request.method == "POST"
            else route.continue_()
        ),
    )

    page.get_by_role("button", name="Flüge suchen").click()

    expect(page.get_by_text("Suche fehlgeschlagen", exact=True)).to_be_visible(
        timeout=2000
    )
    fetch.release.set()
    show = page.get_by_text("anzeigen", exact=True)
    expect(show).to_be_visible(timeout=15_000)
    expect(job_toast(page, show, "Lisbon")).to_contain_text(re.compile(r"\d+\s+neue"))


@ONE_PER_CITY
def test_a_city_started_while_an_older_poll_is_on_its_way_keeps_its_toast(
    page: Page, app_url: str, flight_gates
):
    search(page, app_url)
    held = []
    page.route(RUN_STATE, lambda route: held.append(route))
    with deep_search_started(page) as started:
        start_all_days(page, "Lisbon")
    url = run_url(started.value)
    deadline = time.monotonic() + 5
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert held, "the watch sent no poll"
    wait_for_server(
        page, url, lambda actions: actions["city:PT:lisbon"]["status"] == "done"
    )
    # The answer of the held poll leaves the server now, before Rome starts.
    stale = held[0].fetch()

    fetch = flight_gates.block_next("CIA")
    with deep_search_started(page):
        start_all_days(page, "Rome")
    assert fetch.entered.wait(5), "Rome did not reach its flight fetch"
    rome = page.locator(".toast").filter(has_text="Rome")
    cancel = rome.get_by_role("button", name="Abbrechen")
    expect(cancel).to_be_visible()
    held.pop(0).fulfill(response=stale)
    page.unroute(RUN_STATE)
    for route in held:
        route.continue_()

    lisbon = page.locator(".toast").filter(has_text="Lisbon")
    expect(lisbon).to_contain_text("anzeigen")
    expect(cancel).to_be_visible()
    fetch.release.set()
    expect(rome).to_contain_text(re.compile(r"\d+\s+neue"), timeout=15_000)


@ONE_PER_CITY
def test_a_deep_search_of_the_hidden_mode_keeps_its_toast_and_leads_back(
    page: Page, app_url: str, flight_gates
):
    page.set_viewport_size({"width": 1280, "height": 600})
    search(page, app_url)
    fetch = flight_gates.block_next("LIS")
    start_all_days(page)

    page.get_by_text("Einweg", exact=True).click()

    cancel = page.get_by_role("button", name="Abbrechen", exact=True)
    expect(cancel).to_be_visible(timeout=2000)
    expect(job_toast(page, cancel, "Lisbon")).to_contain_text("Hin & zurück")
    fetch.release.set()
    show = page.get_by_text("anzeigen", exact=True)
    expect(show).to_be_visible(timeout=15_000)
    expect(job_toast(page, show, "Lisbon")).to_contain_text(re.compile(r"neue Paare"))
    show.click()
    expect(page.get_by_role("button", name="Hin & zurück")).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(city_group(page, "#pairs", "Lisbon")).to_be_in_viewport(timeout=2000)


@ONE_PER_CITY
def test_a_new_search_cancels_the_running_deep_searches_of_the_replaced_run(
    page: Page, app_url: str, flight_gates
):
    # One-way, because its deep search fetches one airport and day after the
    # other and so can stop before its last fetch.
    page.goto(app_url)
    submit = page.get_by_role("button", name="Flüge suchen")
    expect(submit).to_be_enabled()
    first_day = date.fromisoformat(page.locator("#search [name=start]").input_value())
    page.get_by_text("Einweg", exact=True).click(timeout=2500)
    page.locator("#search [name=end]").fill((first_day + timedelta(days=1)).isoformat())
    submit.click()
    action = city_group(page, "#results", "Rome").get_by_role(
        "button", name=re.compile("Gezielt nachsuchen")
    )
    expect(action).to_be_visible(timeout=15_000)
    action.click()
    choice = page.get_by_role("dialog").get_by_role(
        "button", name=re.compile("Alle Tage dieser Stadt")
    )
    expect(choice).to_be_enabled(timeout=2000)
    fetch = flight_gates.block_next("CIA")
    with deep_search_started(page) as started:
        choice.click()
    old = run_url(started.value)

    assert fetch.entered.wait(5), "the old job did not reach its flight fetch"
    with deep_search_cancelled(page, old) as cancelled:
        submit.click()
    assert cancelled.value.status == 202
    fetch.release.set()

    actions = wait_for_server(
        page,
        old,
        lambda actions: (
            bool(actions) and all(a["status"] != "running" for a in actions.values())
        ),
    )
    assert [a["status"] for a in actions.values()] == ["cancelled"]
    expect(action).to_be_enabled(timeout=5000)


# --- Review fixes of round 2: an answer counts only for the state it was asked
# for. A start that answers after its run was replaced ends its job, and a poll
# sent before a city's latest start does not end that city (LOG-DECISION-195) ---


def start_choice(page: Page, city: str, choice: str):
    city_group(page, "#pairs", city).get_by_role(
        "button", name=re.compile("Gezielt nachsuchen")
    ).click()
    button = page.get_by_role("dialog").get_by_role("button", name=re.compile(choice))
    expect(button).to_be_enabled(timeout=2000)
    button.click()


@ONE_PER_CITY
def test_a_start_that_answers_after_its_run_was_replaced_cancels_its_job(
    page: Page, app_url: str, flight_gates
):
    # One-way, because its deep search can stop before its last fetch.
    page.goto(app_url)
    submit = page.get_by_role("button", name="Flüge suchen")
    expect(submit).to_be_enabled()
    first_day = date.fromisoformat(page.locator("#search [name=start]").input_value())
    page.get_by_text("Einweg", exact=True).click(timeout=2500)
    page.locator("#search [name=end]").fill((first_day + timedelta(days=1)).isoformat())
    submit.click()
    action = city_group(page, "#results", "Rome").get_by_role(
        "button", name=re.compile("Gezielt nachsuchen")
    )
    expect(action).to_be_visible(timeout=15_000)
    action.click()
    dialog = page.get_by_role("dialog")
    choice = dialog.get_by_role("button", name=re.compile("Alle Tage dieser Stadt"))
    expect(choice).to_be_enabled(timeout=2000)
    held = []
    start = re.compile(r"/deep-search$")
    page.route(
        start,
        lambda route: (
            held.append(route) if route.request.method == "POST" else route.continue_()
        ),
    )
    choice.click()
    deadline = time.monotonic() + 5
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert held, "the dialog sent no start"
    old = run_url(held[0].request)
    dialog.get_by_role("button", name="Schließen").click()
    expect(dialog).to_be_hidden(timeout=2000)

    with page.expect_response(
        lambda response: (
            RUN_STATE.search(response.url) is not None
            and not response.url.startswith(old)
            and response.json()["status"] == "done"
        ),
        timeout=15_000,
    ):
        submit.click()
    expect(action).to_be_visible(timeout=5000)

    fetch = flight_gates.block_next("CIA")
    with deep_search_cancelled(page, old) as cancelled:
        request = held.pop(0)
        started = request.fetch()
        assert started.status == 202
        assert fetch.entered.wait(5), "the old job did not reach its flight fetch"
        request.fulfill(response=started)
        page.unroute(start)
    assert cancelled.value.status == 202
    fetch.release.set()

    actions = wait_for_server(
        page,
        old,
        lambda actions: (
            bool(actions) and all(a["status"] != "running" for a in actions.values())
        ),
    )
    assert [a["status"] for a in actions.values()] == ["cancelled"]
    expect(page.locator(".toast").filter(has_text="Rome")).to_have_count(0)


@ONE_PER_CITY
def test_a_poll_sent_before_a_city_started_again_does_not_end_that_city(
    page: Page, app_url: str, flight_gates
):
    search(page, app_url)
    lisbon = page.locator(".toast").filter(has_text="Lisbon")
    rome = page.locator(".toast").filter(has_text="Rome")
    start_choice(page, "Lisbon", r"Nächste.*Paare bestätigen")
    expect(lisbon).to_contain_text("anzeigen", timeout=15_000)

    held = []
    page.route(RUN_STATE, lambda route: held.append(route))
    with deep_search_started(page) as started:
        start_choice(page, "Rome", "Alle Tage dieser Stadt")
    url = run_url(started.value)
    deadline = time.monotonic() + 5
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert held, "the watch sent no poll"
    wait_for_server(
        page, url, lambda actions: actions["metro:rome"]["status"] == "done"
    )
    # The answer of the held poll leaves the server now: Rome done, and Lisbon
    # done from its first deep search.
    stale = held[0].fetch()

    fetch = flight_gates.block_next("LIS")
    with deep_search_started(page):
        start_choice(page, "Lisbon", "Alle Tage dieser Stadt")
    cancel = lisbon.get_by_role("button", name="Abbrechen", exact=True)
    expect(cancel).to_be_visible()
    held.pop(0).fulfill(response=stale)
    page.unroute(RUN_STATE)
    for route in held:
        route.continue_()

    expect(rome).to_contain_text("anzeigen", timeout=2000)
    expect(cancel).to_be_visible()
    fetch.release.set()
    actions = wait_for_server(
        page, url, lambda actions: actions["city:PT:lisbon"]["status"] == "done"
    )
    expect(lisbon).to_contain_text(
        f"{actions['city:PT:lisbon']['new']} neue Paare", timeout=5000
    )
    expect(lisbon.get_by_role("button", name="Abbrechen", exact=True)).to_be_hidden()
