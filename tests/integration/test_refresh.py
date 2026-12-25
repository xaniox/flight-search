"""A refresh fetches the stale prices of a finished browser search again.

It asks Google only for what is older than ``stale_after`` and names the number
of requests before it starts. The new prices replace the old ones: a price that
changed keeps its first one as ``was``, and a flight or a pair of dates that is
gone leaves a placeholder (``gone``) until it returns or a new search starts.
Every test refreshes one city, one card of it or all cities through the
browser server; what a refresh buys is in test_paid_fallbacks.py.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from threading import Event
from typing import NamedTuple

import pytest
from airport_factory import airport
from cache_db import age, cache_file
from cache_failures import (
    GARBAGE,
    WRITE_FAILURE,
    failing_write_after,
    set_aside,
)
from fake_flights import fake_detail_results
from recorded_searches import BARCELONA, LISBON, PALMA, Row, flights_of
from search_inputs import AIRPORTS, next_friday
from web_client import (
    ALL,
    Card,
    cancel_refresh,
    deep_url,
    finished_search,
    join_job,
    launch_all,
    refresh_estimate,
    refresh_fields,
    refresh_url,
    refreshed,
    start_refresh,
    start_search,
    wait_for_completion,
    wait_for_final_state,
    wait_for_refresh,
    web_client,
)

from flight_search import store, web
from flight_search.destinations import DestinationChoice

MODES = pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
# The one-way batch of a search over the airports of ``search_inputs.AIRPORTS``.
BATCH = ("BCN", "LIS", "PMI")
# What every flight back costs unless a test says otherwise.
BACK = 40


# --- Searches with stale prices ----------------------------------------------


def trips(mode, count=4) -> list[tuple[date, ...]]:
    """The days of each trip: a weekend out and back, or one day after the other."""
    friday = next_friday()
    if mode == "oneway":
        return [(friday + timedelta(days=n),) for n in range(count)]
    fridays = [friday + timedelta(weeks=n) for n in range(count)]
    return [(day, day + timedelta(days=2)) for day in fridays]


def fare(mode, price, back=BACK) -> float:
    """What a trip costs whose flight out costs ``price``."""
    return price if mode == "oneway" else price + back


def costs(mode, *, back=BACK, **fares):
    """Google's answer: per airport the flights out of each trip.

    A trip has one flight of the given price, the ``Row`` of each flight, or
    none for ``None``.
    """
    table = {}
    for code, per_trip in fares.items():
        for (out, *ret), rows in zip(trips(mode), per_trip, strict=True):
            if rows is None:
                rows = ()
            table[code, out] = rows if isinstance(rows, tuple) else (Row(rows),)
            table.update({(code, day): (Row(back),) for day in ret})
    return flights_of(table)


def client_of(tmp_path, **options):
    """A server whose round trips confirm all four weekends of each city."""
    query = {"weekends": 4, "per_city": 4, **options.pop("query", {})}
    return web_client(cache_dir=tmp_path, query=query, **options)


def fields(mode, count=4) -> dict[str, str]:
    if mode == "roundtrip":
        return {"mode": mode}
    return {"mode": mode, "end": trips(mode, count)[-1][0].isoformat()}


def stale_search(client, tmp_path, transport, mode, *, count=4, **aged):
    """A search that shows prices two days old, all or the ``aged`` ones.

    Afterwards ``transport.calls`` holds only what a refresh asks.
    """
    finished_search(client, **fields(mode, count))
    age(tmp_path, **aged)
    transport.calls.clear()
    path, result = finished_search(client, **fields(mode, count))
    assert transport.calls == []
    return path, result


class Shown(NamedTuple):
    departs: str
    price: float
    was: float | None
    stale: bool
    ids: tuple[str, ...]
    card: Card


def shown(result, city) -> list[Shown]:
    """The city's flights, or each combination of a round trip, by departure."""
    if result["mode"] == "oneway":
        options = result["options"]
        [entry] = [entry for entry in result["cities"] if entry["key"] == city]
        rows = [
            (row["id"], row, (row["id"],), Card(row["id"])) for row in entry["rows"]
        ]
    else:
        choices = result["outbound_choices"]
        options = choices["options"]
        rows = [
            (
                outbound,
                back,
                (outbound, back["id"]),
                Card(f"{city}|{group['date']}|{back['date']}"),
            )
            for group in choices["outbound_groups"]
            if group["city_key"] == city
            for outbound in group["options"]
            for back in choices["returns_by_outbound"][outbound]
        ]
    return sorted(
        Shown(
            options[outbound]["departure"],
            row["keys"]["price"],
            row.get("was"),
            row.get("stale", options[outbound]["stale"]),
            ids,
            card,
        )
        for outbound, row, ids, card in rows
    )


def prices(result, city=LISBON) -> list[tuple[float, float | None]]:
    """Each price the city shows with its first one, if that differs."""
    return [(row.price, row.was) for row in shown(result, city)]


def stale(result, city=LISBON) -> int:
    """How many stale prices the city has."""
    [entry] = [entry for entry in result["cities"] if entry["key"] == city]
    return entry["stale"]


def gone(result, city=LISBON) -> list[dict]:
    [entry] = [entry for entry in result["cities"] if entry["key"] == city]
    return entry["gone"]


def assert_refused(answer, status):
    """The server names the reason, unlike its answer to an unknown address."""
    text = answer.get_data(as_text=True)
    assert answer.status_code == status, text
    assert answer.is_json and answer.get_json()["error"], text


# --- What a refresh asks and shows -------------------------------------------


@MODES
def test_a_refresh_sends_the_named_requests_and_shows_what_changed_in_the_city(
    transport, tmp_path, mode
):
    """One-way it asks for the whole batch of a day, yet leaves Palma alone."""
    transport.answer = costs(mode, LIS=[100] * 4, PMI=[80] * 4)
    client = client_of(tmp_path)
    path, before = stale_search(client, tmp_path, transport, mode)
    assert before["refreshable"] is True
    assert before["stale_after_seconds"] == 86_400
    assert gone(before) == []
    transport.answer = costs(mode, LIS=[90, 115, None, 100], PMI=[70] * 4)
    asked = [
        (("FRA",), BATCH, out) if mode == "oneway" else (("FRA",), ("LIS",), out)
        for out, *_ in trips(mode)
    ]
    asked += [(("LIS",), ("FRA",), day) for _, *back in trips(mode) for day in back]

    estimate = refresh_estimate(client, path, LISBON)
    assert estimate == {
        "requests": len(asked),
        "over_limit": True,
    }
    assert (stale(before), stale(before, PALMA)) == (4, 4)
    assert transport.calls == []
    started = start_refresh(client, path, LISBON)
    assert started == {
        "job": started["job"],
        "total": len(asked),
        "cities": [LISBON],
    }
    after, refresh = wait_for_refresh(client, path, started["job"])

    assert Counter(transport.calls) == Counter(asked)
    assert refresh == {
        "status": "done",
        "scope": "city",
        "done": len(asked),
        "total": len(asked),
        "cities": [LISBON],
        "skipped": [],
        "summary": {
            "prices": 4,
            "cheaper": 1,
            "dearer": 1,
            "gone": 1,
            "requests": len(asked),
            "paid": 0,
        },
    }
    first = fare(mode, 100)
    assert prices(after) == [
        (fare(mode, 90), first),
        (fare(mode, 115), first),
        (first, None),
    ]
    assert not any(row.stale for row in shown(after, LISBON))
    [placeholder] = gone(after)
    assert placeholder["was"] == first
    dates = ("date",) if mode == "oneway" else ("depart", "return")
    assert [placeholder[name] for name in dates] == [
        day.isoformat() for day in trips(mode)[2]
    ]
    if mode == "oneway":
        [flight_id] = shown(before, LISBON)[2].ids
        assert placeholder["id"] == flight_id
        assert placeholder["flight"].keys() == before["options"][flight_id].keys()
        assert (
            placeholder["flight"]["departure"]
            == before["options"][flight_id]["departure"]
        )
    assert after["revision"] > before["revision"]
    assert shown(after, PALMA) == shown(before, PALMA) != []
    assert gone(after, PALMA) == []


MORNING, EVENING = "09:00", "18:00"


@pytest.mark.parametrize(
    ("now", "first_prices", "cheaper", "dearer"),
    [
        ((Row(130, MORNING), Row(90, EVENING)), [100, 110], 1, 0),
        ((Row(110, EVENING),), [None], 0, 1),
    ],
    ids=["another-flight-is-cheapest", "cheapest-flight-is-gone"],
)
def test_a_weekend_that_keeps_a_flight_is_not_gone(
    transport, tmp_path, now, first_prices, cheaper, dearer
):
    """A round trip counts its weekends, by the cheapest price of each."""
    rest = [100] * 3
    first = (Row(100, MORNING), Row(110, EVENING))
    transport.answer = costs("roundtrip", LIS=[first, *rest])
    client = client_of(tmp_path)
    path, before = stale_search(client, tmp_path, transport, "roundtrip")
    assert stale(before) == 4
    transport.answer = costs("roundtrip", LIS=[now, *rest])

    after, refresh = refreshed(client, path, LISBON)

    assert gone(after) == []
    counts = refresh["summary"]
    assert [counts[name] for name in ("prices", "cheaper", "dearer", "gone")] == [
        *(4, cheaper, dearer, 0)
    ]
    expected = [
        (row.price + BACK, None if was is None else was + BACK)
        for row, was in zip(now, first_prices, strict=True)
    ]
    assert prices(after)[: len(now)] == expected
    # The line of the flight out carries the price of its trip.
    options = after["outbound_choices"]["options"]
    lines = [options[row.ids[0]] for row in shown(after, LISBON)[: len(now)]]
    assert [(line["keys"]["price"], line.get("was")) for line in lines] == expected


# --- One card ----------------------------------------------------------------

# The day of the flight out and those of the flights back, in days after it.
WEEKEND = {"fri": 0, "sun": 2, "mon": 3}


@pytest.mark.parametrize(
    ("mode", "aged", "back", "asked"),
    [
        ("oneway", None, None, ("fri",)),
        ("roundtrip", "ret", "sun", ("sun",)),
        ("roundtrip", None, "sun", ("fri", "sun")),
        ("roundtrip", None, None, ("fri", "mon")),
    ],
    ids=[
        "oneway-flight",
        "date-pair-with-a-stale-return",
        "return-of-a-flight-out",
        "flight-out-with-its-cheapest-return",
    ],
)
def test_a_card_refreshes_only_its_own_stale_flights(
    transport, tmp_path, mode, aged, back, asked
):
    """The card shows the dearer flight out of the Friday, alone or with a
    flight ``back``, and counts as one price: one-way its flight, else its pair
    of dates."""
    friday = next_friday()
    days = {name: friday + timedelta(days=n) for name, n in WEEKEND.items()}

    def google_with(discount):
        table = {
            "fri": (Row(100 - discount, MORNING), Row(110 - discount, EVENING)),
            "sun": (Row(40 - discount),),
            "mon": (Row(30 - discount),),
        }
        return flights_of({("LIS", days[name]): rows for name, rows in table.items()})

    transport.answer = google_with(0)
    end = days["mon"].isoformat()
    client = client_of(
        tmp_path,
        query={"return_days": ("sun", "mon"), "max_nights": 3, "end": end},
    )
    form = {"mode": mode} if mode == "roundtrip" else {"mode": mode, "end": end}
    finished_search(client, **form)
    age(tmp_path, direction=aged)
    path, before = finished_search(client, **form)

    def flies_back(row):
        if mode == "oneway":
            return True
        out = before["outbound_choices"]["options"][row.ids[0]]
        day = days[back].isoformat() if back else out["trip_return"]
        return row.card.id.endswith(day)

    [card] = {
        row.card
        for row in shown(before, LISBON)
        if row.departs.startswith(f"{friday}T{EVENING}") and flies_back(row)
    }
    transport.calls.clear()
    transport.answer = google_with(10)

    estimate = refresh_estimate(client, path, card)
    assert transport.calls == []
    _, refresh = refreshed(client, path, card)

    assert estimate["requests"] == len(asked)
    batch = BATCH if mode == "oneway" else ("LIS",)
    assert Counter(transport.calls) == Counter(
        (("FRA",), batch, friday) if name == "fri" else (("LIS",), ("FRA",), days[name])
        for name in asked
    )
    assert (refresh["scope"], refresh["total"]) == ("card", len(asked))
    changes = refresh["summary"]
    assert (changes["prices"], changes["cheaper"]) == (1, 1)
    # The card is fresh now, so there is nothing left to fetch for it.
    assert_refused(client.post(refresh_url(path), json=refresh_fields(card)), 409)


# --- All cities --------------------------------------------------------------


@MODES
def test_all_stale_cities_are_refreshed_together_with_the_named_requests(
    transport, tmp_path, mode
):
    """One-way both cities are in one batch, which goes out once a day; its
    answer also has flights to Barcelona, which only the next search shows."""
    transport.answer = costs(mode, LIS=[100] * 4, PMI=[80] * 4)
    client = client_of(tmp_path)
    path, before = stale_search(client, tmp_path, transport, mode)
    transport.answer = costs(mode, BCN=[50] * 4, LIS=[90, 115, None, 100], PMI=[70] * 4)
    groups = [BATCH] if mode == "oneway" else [("LIS",), ("PMI",)]
    asked = [
        call
        for out, *back in trips(mode)
        for codes in groups
        for call in ((("FRA",), codes, out), *((codes, ("FRA",), day) for day in back))
    ]

    estimate = refresh_estimate(client, path, ALL)
    assert transport.calls == []
    after, refresh = refreshed(client, path, ALL)

    assert estimate["requests"] == len(asked)
    # The limit the browser names where the requests exceed it.
    assert before["max_requests"] == 1
    assert Counter(transport.calls) == Counter(asked)
    assert (refresh["scope"], set(refresh["cities"])) == ("all", {LISBON, PALMA})
    counts = refresh["summary"]
    assert [counts[name] for name in ("prices", "cheaper", "dearer", "gone")] == [
        *(8, 5, 1, 1)
    ]
    assert [row.price for row in shown(after, LISBON)] == [
        fare(mode, price) for price in (90, 115, 100)
    ]
    assert prices(after, PALMA) == [(fare(mode, 70), fare(mode, 80))] * 4
    assert {city["key"] for city in after["cities"]} == {
        city["key"] for city in before["cities"]
    }


# --- The next search ---------------------------------------------------------

CATALONIA = (airport("GRO", "ES"), airport("REU", "ES"))
BARCELONA_NAMED = {
    "airports": (*AIRPORTS, *CATALONIA),
    "query": {
        "destination": DestinationChoice(
            countries=frozenset({"ES", "PT"}), codes=("BCN",)
        )
    },
}
BARCELONA_ONLY = {
    "airports": (AIRPORTS[0], AIRPORTS[1], CATALONIA[0]),
    "query": {"destination": DestinationChoice(countries=frozenset({"ES"}))},
}


def google(discount=0):
    """The fake flights, ``discount`` cheaper. As on Google's page, several
    airports crowd out the later flight, which only a single one shows."""

    def answer(origins, destinations, *args, **kwargs):
        options = fake_detail_results(origins, destinations, *args, **kwargs)
        if len(origins) + len(destinations) > 2:
            options = options[::2]
        return [replace(option, price=option.price - discount) for option in options]

    return answer


@pytest.mark.parametrize(
    ("mode", "city", "options", "deep", "groups"),
    [
        ("oneway", LISBON, {}, False, [BATCH]),
        ("roundtrip", LISBON, {}, False, [("LIS",)]),
        (
            *("oneway", BARCELONA, BARCELONA_NAMED, False),
            [("GRO", "LIS", "PMI", "REU"), ("BCN",)],
        ),
        (
            *("roundtrip", BARCELONA, BARCELONA_NAMED, False),
            [("BCN",), ("GRO", "REU")],
        ),
        ("roundtrip", BARCELONA, BARCELONA_ONLY, False, [("BCN", "GRO")]),
        ("oneway", LISBON, {}, True, [BATCH, ("LIS",)]),
    ],
    ids=[
        "oneway-batch",
        "roundtrip-batch",
        "oneway-named-airport",
        "roundtrip-named-airport",
        "roundtrip-batch-of-one-city",
        "oneway-after-a-deep-search",
    ],
)
def test_the_next_search_shows_what_a_refresh_showed_without_a_request(
    transport, tmp_path, mode, city, options, deep, groups
):
    """So a refresh asks what a search asks: a named airport alone, the others
    of the city together or in the batch of the day."""
    transport.answer = google()
    client = client_of(tmp_path, **options)
    if deep:
        path, _ = finished_search(client, **fields(mode))
        launch_all(client, path, city)
        wait_for_completion(client, path, city, "done")
    path, before = stale_search(client, tmp_path, transport, mode)
    transport.answer = google(discount=10)

    after, _ = refreshed(client, path, city)

    assert Counter(transport.calls) == Counter(
        call
        for out, *back in trips(mode)
        for codes in groups
        for call in ((("FRA",), codes, out), *((codes, ("FRA",), day) for day in back))
    )
    cheaper = 10 * len(trips(mode)[0])
    assert [(row.ids, row.price, row.was) for row in shown(after, city)] == [
        (row.ids, row.price - cheaper, row.price) for row in shown(before, city)
    ]
    transport.calls.clear()

    _, again = finished_search(client, **fields(mode))

    assert transport.calls == []
    assert shown(again, city) == [row._replace(was=None) for row in shown(after, city)]


# --- What costs nothing ------------------------------------------------------


@pytest.mark.parametrize("meanwhile", [False, True], ids=["after", "meanwhile"])
def test_a_second_city_of_the_same_batch_is_refreshed_without_a_request(
    transport, tmp_path, meanwhile
):
    """Also while the first refresh runs: the second waits for a batch under way
    instead of sending it again (ADR 0005)."""
    transport.answer = costs("oneway", LIS=[100] * 4, PMI=[80] * 4)
    client = client_of(tmp_path)
    path, _ = stale_search(client, tmp_path, transport, "oneway")
    cheaper = costs("oneway", LIS=[90] * 4, PMI=[70] * 4)
    sent, second_runs, sent_again = Event(), Event(), Event()

    def answer(*args, **kwargs):
        if sent.is_set():
            sent_again.set()
        elif meanwhile:
            sent.set()
            assert second_runs.wait(5)
            # Only a batch sent twice ends this wait early.
            sent_again.wait(0.2)
        return cheaper(*args, **kwargs)

    transport.answer = answer
    lisbon = start_refresh(client, path, LISBON)["job"]
    if meanwhile:
        assert sent.wait(5)
    else:
        wait_for_refresh(client, path, lisbon)
        assert refresh_estimate(client, path, PALMA)["requests"] == 0
    palma = start_refresh(client, path, PALMA)["job"]
    second_runs.set()
    wait_for_refresh(client, path, lisbon)
    after, refresh = wait_for_refresh(client, path, palma)

    assert len(transport.calls) == 4
    assert refresh["summary"]["prices"] == 4
    assert meanwhile or refresh["summary"]["requests"] == 0
    assert prices(after, PALMA) == [(70, 80)] * 4


@pytest.mark.parametrize("open_for", [timedelta(0), timedelta(days=2)], ids=str)
def test_a_round_trip_asks_only_for_the_direction_that_is_marked(
    transport, tmp_path, monkeypatch, open_for
):
    """Also in a page left open, where the other direction has aged unmarked:
    the cost named beside the marks holds."""
    transport.answer = costs("roundtrip", LIS=[100] * 4)
    client = client_of(tmp_path)
    path, before = stale_search(
        client, tmp_path, transport, "roundtrip", direction="ret"
    )
    transport.answer = costs("roundtrip", LIS=[60] * 4, back=BACK - 10)
    later = datetime.now(UTC) + open_for
    monkeypatch.setattr(store, "now_utc", lambda: later)

    estimate = refresh_estimate(client, path, LISBON)
    after, _ = refreshed(client, path, LISBON)

    assert (stale(before), estimate["requests"]) == (4, 4)
    assert Counter(transport.calls) == Counter(
        (("LIS",), ("FRA",), back) for _, back in trips("roundtrip")
    )
    assert prices(after) == [(130, 140)] * 4


# --- A mark's end ------------------------------------------------------------


@MODES
def test_a_mark_outlives_other_jobs_and_ends_when_its_price_returns(
    transport, tmp_path, monkeypatch, mode
):
    """The first day loses its evening flight, so one-way it gets a placeholder;
    a weekend keeps its morning flight and gets none."""
    first = (Row(100, MORNING), Row(110, EVENING))
    google_first = costs(mode, LIS=[first, 100, 100, 100], PMI=[80] * 4)
    transport.answer = google_first
    client = client_of(tmp_path)
    path, before = stale_search(client, tmp_path, transport, mode)
    transport.answer = costs(mode, LIS=[80, 100, 100, 100], PMI=[80] * 4)

    changed, _ = refreshed(client, path, LISBON)

    assert prices(changed)[0] == (fare(mode, 80), fare(mode, 100))
    lost = [entry["was"] for entry in gone(changed)]
    assert lost == ([110] if mode == "oneway" else [])

    # Two days pass, and a deep search of Palma builds the page anew.
    later = datetime.now(UTC) + timedelta(days=2)
    monkeypatch.setattr(store, "now_utc", lambda: later)
    transport.answer = costs(mode, LIS=[80, 100, 100, 100], PMI=[70] * 4)
    launch_all(client, path, PALMA)
    kept = wait_for_completion(client, path, PALMA, "done")
    assert prices(kept) == prices(changed)
    assert gone(kept) == gone(changed)
    # Only a refreshed city shows first prices.
    assert {was for _, was in prices(kept, PALMA)} == {None}

    transport.answer = google_first
    back, _ = refreshed(client, path, LISBON)

    assert prices(back) == prices(before)
    assert {was for _, was in prices(back)} == {None}
    assert gone(back) == []


# --- An early end ------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "end", "status", "sent", "answered"),
    [
        ("roundtrip", "cancel", "cancelled", 2, 2),
        ("oneway", "cancel", "cancelled", 2, 2),
        ("roundtrip", "failed-fetch", "error", 2, 1),
        # One-way each day stands alone, so the other days are still asked.
        ("oneway", "failed-fetch", "done", 4, 3),
        ("oneway", "failing-cache", "error", 2, 1),
    ],
)
def test_a_refresh_that_ends_early_keeps_what_it_fetched_and_the_other_prices(
    transport, tmp_path, monkeypatch, mode, end, status, sent, answered
):
    """The second request is under way at the cancel, or fails."""
    transport.answer = costs(mode, LIS=[100] * 4)
    client = client_of(tmp_path)
    path, _ = stale_search(client, tmp_path, transport, mode)
    total = refresh_estimate(client, path, LISBON)["requests"]
    cheaper = costs(mode, LIS=[90] * 4, back=BACK - 10)
    second, release = Event(), Event()
    fresh = set()

    def answer(origins, destinations, day, *args, **kwargs):
        if len(transport.calls) == 2:
            second.set()
            if end == "cancel":
                assert release.wait(8)
            if end == "failed-fetch":
                raise RuntimeError("fake outage")
        if end != "failing-cache" or len(transport.calls) == 1:
            fresh.add(day)
        return cheaper(origins, destinations, day, *args, **kwargs)

    transport.answer = answer
    if end == "failing-cache":
        failing_write_after(monkeypatch, 1)

    job = start_refresh(client, path, LISBON)["job"]
    if end == "cancel":
        try:
            assert second.wait(5)
            assert cancel_refresh(client, path, job).status_code == 202
        finally:
            release.set()
    after, refresh = wait_for_refresh(client, path, job, status)

    assert (len(transport.calls), len(fresh)) == (sent, answered)
    assert refresh["summary"]["requests"] == sent
    if status == "error":
        cause = WRITE_FAILURE if end == "failing-cache" else "fake outage"
        assert cause in refresh["error"]
    # Each flight fetched again is 10 cheaper.
    saved = [10 * len(fresh.intersection(days)) for days in trips(mode)]
    old = fare(mode, 100)
    assert prices(after) == [(old - less, old if less else None) for less in saved]
    assert gone(after) == []
    # The user sees that a day is missing, and a second refresh fetches the rest.
    warned = mode == "oneway" and end == "failed-fetch"
    assert bool(client.get(path).get_json()["warnings"]) is warned
    rest = refresh_estimate(client, path, LISBON)
    assert rest["requests"] == total - answered
    assert cancel_refresh(client, path, job).status_code == 409
    again = start_refresh(client, path, LISBON)
    join_job(path, "refresh", again["job"])


@pytest.mark.parametrize(
    ("city", "codes", "options", "first_prices"),
    [
        # After a deep search a day is asked in its batch and for Lisbon alone.
        (LISBON, ("LIS",), {}, [(100, None)]),
        # Barcelona is named, so only Girona is in the batch.
        (BARCELONA, ("BCN", "GRO"), BARCELONA_NAMED, [(90, 100), (100, None)]),
    ],
    ids=["same-airport", "two-airports"],
)
def test_a_failed_batch_stays_named_when_the_airport_alone_is_answered(
    transport, tmp_path, city, codes, options, first_prices
):
    """Without the batch the old price of its airports stays, so the user must
    see why, and the summary counts what did change."""
    transport.answer = costs("oneway", **{code: [100] * 4 for code in codes})
    client = client_of(tmp_path, **options)
    if city == LISBON:
        path, _ = finished_search(client, **fields("oneway"))
        launch_all(client, path, LISBON)
        wait_for_completion(client, path, LISBON, "done")
    path, _ = stale_search(client, tmp_path, transport, "oneway")
    cheaper = costs("oneway", **{code: [90] * 4 for code in codes})
    [first_day] = trips("oneway")[0]

    def answer(origins, destinations, day, *args, **kwargs):
        if day == first_day and len(destinations) > 1:
            raise RuntimeError("fake outage")
        return cheaper(origins, destinations, day, *args, **kwargs)

    transport.answer = answer
    after, refresh = refreshed(client, path, city)

    shown_prices = prices(after, city)
    assert shown_prices == [*first_prices, *[(90, 100)] * 3 * len(codes)]
    assert refresh["summary"]["cheaper"] == shown_prices.count((90, 100))
    assert refresh["summary"]["prices"] == refresh["summary"]["cheaper"]
    assert client.get(path).get_json()["warnings"]


@pytest.mark.parametrize(
    ("every", "sent"), [(1, 8), (5, 20)], ids=["eight-in-a-row", "a-tenth-of-twenty"]
)
def test_a_one_way_refresh_stops_asking_where_a_search_would(
    transport, tmp_path, every, sent
):
    """Google may be throttling the address already (ADR 0005)."""
    client = client_of(tmp_path)
    path, before = stale_search(client, tmp_path, transport, "oneway", count=24)

    def failing(*args, **kwargs):
        if len(transport.calls) % every == 0:
            raise RuntimeError("fake outage")
        return google(discount=10)(*args, **kwargs)

    transport.answer = failing
    assert refresh_estimate(client, path, LISBON)["requests"] == 24

    job = start_refresh(client, path, LISBON)["job"]
    after, refresh = wait_for_refresh(client, path, job, "error")

    assert len(transport.calls) == sent
    assert refresh["error"]
    failed = sent // every
    # The other days are stale as before.
    old = [row for row in shown(after, LISBON) if row.stale]
    assert len({row.departs[:10] for row in old}) == 24 - (sent - failed)
    assert set(old) <= set(shown(before, LISBON))


# --- One job per city, and wrong requests ------------------------------------


@pytest.mark.parametrize(
    ("running", "mode", "meanwhile"),
    [
        ("refresh", "roundtrip", PALMA),
        ("deep-search", "oneway", PALMA),
        ("refresh", "roundtrip", ALL),
        ("deep-search", "oneway", ALL),
    ],
    ids=[
        "refresh",
        "deep-search",
        "refresh-skipped-by-all",
        "deep-search-skipped-by-all",
    ],
)
def test_a_city_takes_one_refresh_or_deep_search_at_a_time(
    transport, tmp_path, running, mode, meanwhile
):
    """Another city is refreshed meanwhile, and both keep their new prices. A
    refresh of all cities leaves the held one out and names it."""
    transport.answer = costs(mode, LIS=[100] * 4, PMI=[80] * 4)
    client = client_of(tmp_path)
    path, before = stale_search(client, tmp_path, transport, mode)
    cheaper = costs(mode, LIS=[90] * 4, PMI=[70] * 4)
    blocked, release = Event(), Event()

    def answer(*args, **kwargs):
        if not blocked.is_set():
            blocked.set()
            assert release.wait(8)
        return cheaper(*args, **kwargs)

    transport.answer = answer
    job = None
    if running == "refresh":
        job = start_refresh(client, path, LISBON)["job"]
    else:
        launch_all(client, path, LISBON)
    try:
        assert blocked.wait(5)
        for url, body in (
            (refresh_url(path), refresh_fields(LISBON)),
            (refresh_url(path), refresh_fields(shown(before, LISBON)[0].card)),
            (deep_url(path, LISBON), {"kind": "all"}),
        ):
            assert_refused(client.post(url, json=body), 409)
        assert len(transport.calls) == 1

        palma, refresh = refreshed(client, path, meanwhile)
        assert prices(palma) == [(fare(mode, 100), None)] * 4

        if meanwhile == ALL:
            assert (refresh["cities"], refresh["skipped"]) == ([PALMA], [LISBON])
            # It asks and counts for Palma alone; the first call is of the other job.
            assert refresh["total"] == len(transport.calls) - 1
            assert refresh["total"] == 4 * len(trips(mode)[0])
            assert refresh["summary"]["prices"] == 4
            assert shown(palma, LISBON) == shown(before, LISBON)
            # Now the held city is the only one with stale prices.
            answer_to_all = client.post(refresh_url(path), json=refresh_fields(ALL))
            assert_refused(answer_to_all, 409)
            assert answer_to_all.get_json()["error"] == web.CITY_BUSY
    finally:
        release.set()
        # A failed check must not leave the job asking a removed fake.
        join_job(path, running, LISBON if job is None else job)

    if job is None:
        after = wait_for_completion(client, path, LISBON, "done")
    else:
        after, _ = wait_for_refresh(client, path, job)
    assert [row.price for row in shown(after, LISBON)] == [fare(mode, 90)] * 4
    assert prices(after, PALMA) == [(fare(mode, 70), fare(mode, 80))] * 4


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"scope": "city", "city": "city:XX:nowhere"}, 404),
        ({"scope": "everything", "city": LISBON}, 400),
        (["city", LISBON], 400),
        ({"scope": "card", "id": "nowhere"}, 404),
    ],
    ids=[
        "unknown-city",
        "unknown-scope",
        "no-object",
        "unknown-card",
    ],
)
def test_a_wrong_refresh_is_refused_and_sends_nothing(
    transport, tmp_path, body, status
):
    client = client_of(tmp_path)
    path, _ = stale_search(client, tmp_path, transport, "roundtrip")

    answers = [client.post(refresh_url(path), json=body)]
    if isinstance(body, dict):
        answers.append(client.get(refresh_url(path), query_string=body))

    for answer in answers:
        assert_refused(answer, status)
    assert client.get(path).get_json()["result"]["refreshes"] == {}
    assert transport.calls == []


def refresh_answers(client, path):
    """The answers to the estimate and to the start of a refresh of Lisbon."""
    body = refresh_fields(LISBON)
    return (
        client.get(refresh_url(path), query_string=body),
        client.post(refresh_url(path), json=body),
    )


def test_a_city_without_stale_prices_is_not_refreshed(transport, tmp_path):
    client = client_of(tmp_path)
    path, _ = finished_search(client)
    transport.calls.clear()

    estimate, start = refresh_answers(client, path)

    assert estimate.status_code == 200, estimate.get_data(as_text=True)
    counts = estimate.get_json()
    assert counts["requests"] == 0
    assert_refused(start, 409)
    assert transport.calls == []


def test_a_search_without_a_result_is_not_refreshed(transport, tmp_path):
    def outage(*args, **kwargs):
        raise RuntimeError("fake outage")

    transport.answer = outage
    client = client_of(tmp_path)
    path = start_search(client)
    assert wait_for_final_state(client, path)["status"] == "error"
    transport.calls.clear()

    for answer in refresh_answers(client, path):
        assert_refused(answer, 409)
    assert transport.calls == []


def test_without_the_cache_no_price_is_refreshed(transport):
    """A refresh reads its answers back from the cache."""
    client = web_client()
    path, result = finished_search(client)
    transport.calls.clear()

    assert result["refreshable"] is False
    for answer in refresh_answers(client, path):
        assert_refused(answer, 409)
    assert transport.calls == []


def test_an_unusable_cache_is_named_and_a_refresh_starts_once_it_is_fixed(
    transport, tmp_path
):
    client = client_of(tmp_path)
    path, _ = stale_search(client, tmp_path, transport, "roundtrip")
    set_aside(tmp_path, "healthy")
    cache_file(tmp_path).write_bytes(GARBAGE)

    for answer in refresh_answers(client, path):
        assert_refused(answer, 500)
        assert str(cache_file(tmp_path)) in answer.get_json()["error"]
    assert transport.calls == []

    # The city was not left taken: once the file is gone, a refresh starts.
    set_aside(tmp_path, "garbage")
    refreshed(client, path, LISBON)
