"""The search form state in the store, as a pure module (design note §7, level 3).

The form of the current mode lives in ``store.forms[store.mode]``; in slice 4a
only the round trip form exists. ``restoreForm(store, defaults, choices)`` fills
it from the query saved under ``flight-search:roundtrip-search-input``, the
query of the shareable link (LOG-DECISION-64, -65): CLI names, lists with commas,
empty fields left out, a missing field empty (LOG-DECISION-62). Without a saved
form the server defaults apply. ``saveForm(store)`` saves that query, and
``searchFields(form)`` builds the body of the start request, unchanged.
"""

from __future__ import annotations

from urllib.parse import parse_qsl

import pytest
from picker_controls import choose
from playwright.sync_api import Page, expect

KEY = "flight-search:roundtrip-search-input"

DEFAULTS = {
    "home": ["FRA", "STR"],
    "destination": ["region:europe"],
    "airline_codes": [],
    "start": "2026-12-04",
    "end": "2026-12-20",
    "min_nights": 2,
    "max_nights": 3,
    "depart_after": "9:5",
    "depart_before": None,
    "return_depart_after": None,
    "return_arrive_before": "23:00",
    "depart_days": ["Fri", "Thu"],
    "return_days": ["sunday"],
    "allow_codeshare": True,
}
CHOICES = {
    "home": ["BCN", "FRA", "STR"],
    "destination": ["region:europe", "country:IT", "country:ES"],
    "airline_codes": ["LH", "A3"],
}


@pytest.fixture
def form_state(page: Page, app_url: str):
    """Runs a script against a fresh store; it sees ``s``, ``store`` and ``arg``."""
    page.goto(app_url)

    def run(script: str, arg=None, saved=None):
        return page.evaluate(
            "async ([script, arg, key, saved]) => {"
            " localStorage.removeItem(key);"
            " if (saved) localStorage.setItem(key, saved);"
            " const s = await import('/assets/store.js');"
            " const store = s.createStore();"
            " const body = new Function('s', 'store', 'arg', script);"
            " return JSON.parse(JSON.stringify(body(s, store, arg) ?? null));"
            "}",
            [script, arg, KEY, saved],
        )

    return run


def restore(form_state, saved=None):
    return form_state(
        "s.restoreForm(store, arg.defaults, arg.choices);"
        "return store.forms[store.mode];",
        {"defaults": DEFAULTS, "choices": CHOICES},
        saved,
    )


def test_without_saved_entries_the_form_takes_the_defaults(form_state):
    form = restore(form_state)

    assert form["home"] == ["FRA", "STR"]
    assert form["destination"] == ["region:europe"]
    assert form["airline_codes"] == []
    assert form["start"] == "2026-12-04"
    assert form["min_nights"] == "2"
    assert form["depart_after"] == "09:05"
    assert form["depart_before"] == ""
    assert form["return_arrive_before"] == "23:00"
    assert form["depart_days"] == ["thu", "fri"]
    assert form["return_days"] == ["sun"]
    assert form["allow_codeshare"] is True
    assert form["destinationChanged"] is False


def test_saved_entries_win_and_drop_choices_no_longer_offered(form_state):
    saved = (
        "mode=roundtrip&from=XXX,BCN&start=2026-12-05&end=2026-12-21"
        "&countries=IT&return_days=sat&min_nights=1&max_nights=4"
        "&return_depart_after=15:35&max_requests=42"
    )
    form = restore(form_state, saved)

    assert form["home"] == ["BCN"]
    assert form["destination"] == ["country:IT"]
    assert form["airline_codes"] == []
    assert form["start"] == "2026-12-05"
    assert form["depart_days"] == []
    assert form["return_days"] == ["sat"]
    assert form["min_nights"] == "1"
    assert form["depart_after"] == ""
    assert form["depart_before"] == ""
    assert form["return_depart_after"] == "15:35"
    assert "max_requests" not in form
    assert form["allow_codeshare"] is False
    assert form["destinationChanged"] is True


def test_saved_form_lists_its_entries_in_field_order_and_restores_equal(
    form_state,
):
    outcome = form_state(
        """
        const form = s.restoreForm(store, arg.defaults, arg.choices);
        form.home = ['BCN', 'FRA'];
        form.airline_codes = ['LH'];
        s.saveForm(store);
        const saved = localStorage.getItem(arg.key);
        const again = s.createStore();
        s.restoreForm(again, arg.defaults, arg.choices);
        return { saved, form, again: again.forms.roundtrip };
        """,
        {"defaults": DEFAULTS, "choices": CHOICES, "key": KEY},
    )

    # spec-gap R3: the saved query may carry its mode; the fields follow it.
    assert [
        list(entry) for entry in parse_qsl(outcome["saved"]) if entry[0] != "mode"
    ] == [
        ["from", "BCN,FRA"],
        ["start", "2026-12-04"],
        ["end", "2026-12-20"],
        ["region", "europe"],
        ["airlines", "LH"],
        ["depart_days", "thu,fri"],
        ["return_days", "sun"],
        ["min_nights", "2"],
        ["max_nights", "3"],
        ["depart_after", "09:05"],
        ["return_arrive_before", "23:00"],
        ["allow_codeshare", "true"],
    ]
    assert outcome["again"] == outcome["form"]


def test_search_fields_send_the_destination_only_once_it_changed(form_state):
    outcome = form_state(
        """
        const form = s.restoreForm(store, arg.defaults, arg.choices);
        const unchanged = s.searchFields(form);
        form.destination = ['region:europe', 'country:IT'];
        form.destinationChanged = true;
        return { unchanged, changed: s.searchFields(form) };
        """,
        {"defaults": DEFAULTS, "choices": CHOICES},
    )

    assert outcome["unchanged"] == {
        "start": "2026-12-04",
        "end": "2026-12-20",
        "home": ["FRA", "STR"],
        "depart_days": ["thu", "fri"],
        "return_days": ["sun"],
        "min_nights": 2,
        "max_nights": 3,
        "airline_codes": [],
        "allow_codeshare": True,
        "depart_after": "09:05",
        "depart_before": None,
        "return_depart_after": None,
        "return_arrive_before": "23:00",
    }
    assert outcome["changed"]["regions"] == ["europe"]
    assert outcome["changed"]["countries"] == ["IT"]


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
