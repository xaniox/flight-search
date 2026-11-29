"""The central result store of the browser, as a pure module without a DOM.

The tests import ``/assets/store.js`` inside a page of the running app and call
it through ``page.evaluate`` (design note §7, level 3). They expect this API:

``createStore()``
    Returns a Vue ``reactive`` store (design note §5.3). In slice 0b only the
    round trip mode exists, so ``store.mode`` is ``'roundtrip'`` and its run is
    ``store.runs.roundtrip`` (``store.runs.oneway`` stays ``null``). Before the
    first search ``store.runs.roundtrip`` is ``null``. ``store.dialog`` is the
    open deep-search dialog, or ``null``.

    ``store.view`` holds the view state of the result area:

    - ``sort``: ``{ key: 'price' | 'travel' | 'stops', ascending: boolean }``,
      the default ``{ key: 'price', ascending: true }`` (``Preis aufsteigend``);
    - ``tab``: ``'pairs'`` (``Fertige Paare``) or ``'outbound'``
      (``Hinflug zuerst``), the default ``'pairs'``;
    - ``selectedOutbound``: the option id of the chosen outbound flight in the
      tab ``Hinflug zuerst``, or ``null``;
    - ``folds``: maps of open city folds for the ``pairs`` and ``outbound``
      panels, both empty by default.

``showRun(store, url, data)``
    Shows a new search run: ``url`` is its search URL
    (``/api/searches/<id>``), ``data`` the ``result`` of its finished state.
    Sets ``store.runs.roundtrip`` to ``{ url, data, submitted: null, loading: {},
    errors: {}, actions: {}, dismissed: {} }`` and resets the view (price ascending, tab
    ``'pairs'``, no selected outbound, and no open folds). By city key,
    ``run.loading`` is ``true`` while a deep search starts, ``run.errors`` holds
    the error of a start that failed, ``run.actions`` the deep searches, the
    local entries of their starts merged with the states the server reports,
    and ``run.dismissed`` the closed notices.

``toggleSort(store, key)``
    The click on the sort button of ``key`` (LOG-REQUIREMENT-12): the active
    key turns its direction around, another key becomes active ascending.

``applyAnswer(store, url, data)``
    Offers a later snapshot of the run's ``result`` with its own ``revision``,
    for example one polled after a deep search. Returns ``true`` and replaces
    ``run.data`` only when ``url`` is the URL of the current run and
    ``data.revision`` is greater than the revision the run shows; otherwise it
    returns ``false`` and changes nothing (LOG-DECISION-20, LOG-DECISION-67).
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

RUN = "/api/searches/aaaa"
NEWER_RUN = "/api/searches/bbbb"


def result(revision: int, city: str = "Rome") -> dict:
    """A minimal ``result`` payload shaped like the one ``web.py`` sends."""
    return {
        "pairs": [],
        "pending": {
            city.lower(): {
                "city": city,
                "country": "IT",
                "low": 80.0,
            }
        },
        "per_city": 1,
        "currency": "EUR",
        "outbound_choices": {
            "options": {},
            "outbound_groups": [],
        },
        "revision": revision,
    }


@pytest.fixture
def store(page: Page, app_url: str):
    """Runs a script against a fresh store; the script sees ``s`` and ``store``.

    ``s`` is the imported module, ``store`` the result of ``s.createStore()``,
    ``arg`` the argument. The script's return value comes back as JSON.
    """
    page.goto(app_url)

    def run(script: str, arg=None):
        return page.evaluate(
            "async ([script, arg]) => {"
            " const s = await import('/assets/store.js');"
            " const store = s.createStore();"
            " const body = new Function('s', 'store', 'arg', script);"
            " return JSON.parse(JSON.stringify(body(s, store, arg) ?? null));"
            "}",
            [script, arg],
        )

    return run


def test_store_discards_an_answer_whose_revision_is_not_newer(store):
    outcome = store(
        """
        s.showRun(store, arg.url, arg.shown);
        const equal = s.applyAnswer(store, arg.url, arg.equal);
        const lower = s.applyAnswer(store, arg.url, arg.lower);
        return { equal, lower, run: store.runs.roundtrip };
        """,
        {
            "url": RUN,
            "shown": result(3, "Rome"),
            "equal": result(3, "Lisbon"),
            "lower": result(2, "Palma"),
        },
    )

    assert outcome["equal"] is False
    assert outcome["lower"] is False
    assert outcome["run"]["url"] == RUN
    assert outcome["run"]["data"] == result(3, "Rome")


def test_store_accepts_an_answer_with_a_higher_revision(store):
    outcome = store(
        """
        s.showRun(store, arg.url, arg.shown);
        const accepted = s.applyAnswer(store, arg.url, arg.newer);
        return { accepted, run: store.runs.roundtrip };
        """,
        {"url": RUN, "shown": result(3, "Rome"), "newer": result(4, "Lisbon")},
    )

    assert outcome["accepted"] is True
    assert outcome["run"]["url"] == RUN
    assert outcome["run"]["data"] == result(4, "Lisbon")


def test_store_discards_a_late_answer_of_an_older_run(store):
    outcome = store(
        """
        s.showRun(store, arg.old, arg.oldShown);
        s.showRun(store, arg.current, arg.currentShown);
        const accepted = s.applyAnswer(store, arg.old, arg.late);
        return { accepted, run: store.runs.roundtrip };
        """,
        {
            "old": RUN,
            "oldShown": result(1, "Rome"),
            "current": NEWER_RUN,
            "currentShown": result(1, "Palma"),
            "late": result(5, "Lisbon"),
        },
    )

    assert outcome["accepted"] is False
    assert outcome["run"]["url"] == NEWER_RUN
    assert outcome["run"]["data"] == result(1, "Palma")


def test_showing_a_new_run_resets_the_view_and_the_loading_cities(store):
    outcome = store(
        """
        s.showRun(store, arg.old, arg.oldShown);
        const defaults = JSON.parse(JSON.stringify(store.view));
        store.view.sort = { key: 'travel', ascending: false };
        store.view.tab = 'outbound';
        store.view.selectedOutbound = 'some-option-id';
        s.openFolds(store, 'rome');
        store.runs.roundtrip.loading.rome = true;
        store.runs.roundtrip.errors = { rome: 'Load failed' };
        s.showRun(store, arg.current, arg.currentShown);
        return { defaults, view: store.view, run: store.runs.roundtrip };
        """,
        {
            "old": RUN,
            "oldShown": result(1, "Rome"),
            "current": NEWER_RUN,
            "currentShown": result(1, "Rome"),
        },
    )

    view = outcome["view"]
    assert outcome["defaults"]["sort"] == {"key": "price", "ascending": True}
    assert outcome["defaults"]["tab"] == "pairs"
    assert outcome["defaults"]["selectedOutbound"] is None
    assert view["sort"] == {"key": "price", "ascending": True}
    assert view["tab"] == "pairs"
    assert view["selectedOutbound"] is None
    assert view["folds"] == {"pairs": {}, "outbound": {}}
    assert outcome["run"]["url"] == NEWER_RUN
    assert outcome["run"]["loading"] == {}
    assert outcome["run"]["errors"] == {}


def test_toggling_a_sort_key_turns_the_active_one_around_and_starts_others_ascending(
    store,
):
    outcome = store(
        """
        const seen = [];
        for (const key of arg) {
            s.toggleSort(store, key);
            seen.push({ ...store.view.sort });
        }
        return seen;
        """,
        ["price", "price", "stops", "stops", "travel", "price"],
    )

    assert outcome == [
        {"key": "price", "ascending": False},
        {"key": "price", "ascending": True},
        {"key": "stops", "ascending": True},
        {"key": "stops", "ascending": False},
        {"key": "travel", "ascending": True},
        {"key": "price", "ascending": True},
    ]
