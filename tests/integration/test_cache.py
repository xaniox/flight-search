"""What the cache saves, how old a price may get and what a broken cache does.

Every answer of Google is kept and serves every search mode for the time
``--cache-ttl`` sets; a price older than ``--stale-after`` is marked, and a
cache that cannot be used ends the run with its cause (docs/behaviour.md,
Requests, failures and diagnostics). The tests run the command line and the
browser server against a fake provider that records its requests, and move
stored fetches back in time instead of the clock.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from airport_factory import airport
from cache_db import (
    age,
    cache_file,
    corrupt_payloads,
    fetch_count,
    fetch_times,
    outdate_format,
)
from cache_failures import (
    GARBAGE,
    WRITE_FAILURE,
    failing_close,
    failing_write,
    failing_write_after,
    held_close,
    set_aside,
)
from cli_runs import (
    BASE_ARGS,
    ONEWAY_ARGS,
    json_run,
    run_cli,
    run_quiet,
    weekend_args,
)
from fake_flights import fake_detail_results, flight_leg, flight_option
from recorded_searches import LISBON, Row, flights_of
from search_inputs import next_friday
from web_client import (
    deep_url,
    finished_search,
    join_job,
    launch_all,
    start_search,
    wait_for_completion,
    wait_for_final_state,
    web_client,
)

from flight_search.destinations import DestinationChoice

HOME = ("FRA", "STR")
FRI, SAT, SUN = (date(2027, 3, day) for day in (5, 6, 7))
# One weekend at any time of day, so both modes ask the same flights out.
ROUNDTRIP = ("roundtrip", *ONEWAY_ARGS[1:], "--depart-days", "fri")
SUNDAY = ("--depart-days", "sun")
# The stored answer is the airport's own, the same batch or a part of the new one.
STORED_THEN_ASKED = pytest.mark.parametrize(
    ("stored", "asked"),
    [
        (("--dest", "PMI"), ("--dest", "PMI")),
        (("--countries", "ES"), ("--countries", "ES")),
        (("--countries", "ES"), ("--countries", "ES,PT")),
    ],
    ids=["own", "batch", "part-of-a-batch"],
)
BOTH_MODES = pytest.mark.parametrize(
    "base", [ROUNDTRIP, ONEWAY_ARGS], ids=["roundtrip", "oneway"]
)
MODES = pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
# A batch of Barcelona, Girona and Palma, and Lisbon alone.
BATCH_AND_SINGLE = ("--countries", "ES", "--add-dest", "LIS")


def fields(mode: str) -> dict[str, str]:
    """The form of a browser search; one-way over four days."""
    if mode == "roundtrip":
        return {"mode": mode}
    return {"mode": mode, "end": (next_friday() + timedelta(days=3)).isoformat()}


def days_of_palma(transport) -> set[date]:
    """The days Google was asked for flights to Palma."""
    return {day for _, codes, day in transport.calls if "PMI" in codes}


def lisbon_alone_cheaper(origins, destinations, *args, **kwargs):
    """The fake flights; a request for Lisbon alone brings them 25 cheaper."""
    options = fake_detail_results(origins, destinations, *args, **kwargs)
    if ("LIS",) in (tuple(origins), tuple(destinations)):
        return [replace(option, price=option.price - 25) for option in options]
    return options


# --- What an earlier answer saves --------------------------------------------


@pytest.mark.parametrize("fare", [150.0, None], ids=["fare", "no-fare"])
def test_a_repeated_search_shows_the_same_trips_without_a_request(
    cache_dir, capsys, transport, fare
):
    """Every detail of a flight survives the cache, and so does the answer
    that no round-trip fare exists."""

    def answer(origins, destinations, day, *_args, return_date=None, **_kwargs):
        origin, destination = origins[0], destinations[0]
        at = datetime(day.year, day.month, day.day, 9)
        first = flight_leg(origin, "MAD", at, 150, ("IB", "Iberia"), "3101")
        second = flight_leg(
            "MAD",
            destination,
            at + timedelta(hours=4),
            airline=("IB", "Iberia"),
            operating=("I2", "Iberia Express"),
        )
        legs = [replace(first, aircraft="Airbus A321neo", overnight=True), second]
        if return_date is not None:
            return [] if fare is None else [flight_option(legs, fare)]
        return [flight_option(legs, 91.5, self_transfer=True)]

    transport.answer = answer
    trip = ("--dest", "LIS", "--compare-roundtrip")
    first = json_run(cache_dir, capsys, *trip, base=ROUNDTRIP)
    assert [hit["roundtrip_price"] for hit in first["results"]] == [fare]
    assert first["stats"]["cache_hits"] == 0
    transport.calls.clear()

    again = json_run(cache_dir, capsys, *trip, base=ROUNDTRIP)

    assert again["results"] == first["results"]
    assert transport.calls == []
    assert again["stats"]["cache_hits"] > 0


def test_one_answer_serves_both_modes_and_any_order_of_the_origins(
    cache_dir, transport
):
    assert run_quiet(cache_dir, "--dest", "LIS") == 0
    transport.calls.clear()

    trip = ("--dest", "LIS", "--origin", "STR,FRA")
    assert run_quiet(cache_dir, *trip, base=ROUNDTRIP) == 0

    # The way out is known, only the days back are asked.
    assert transport.calls
    assert {origins for origins, _, _ in transport.calls} == {("LIS",)}


@BOTH_MODES
@pytest.mark.parametrize(
    "change",
    [
        ("--cabin", "business"),
        ("--adults", "2"),
        ("--currency", "USD"),
        ("--depart-after", "6"),
        ("--origin", "FRA"),
    ],
    ids=lambda change: change[0][2:],
)
@STORED_THEN_ASKED
def test_a_search_that_differs_in_one_option_asks_google_again(
    cache_dir, transport, base, change, stored, asked
):
    """Otherwise it would show the prices of another search."""
    assert run_quiet(cache_dir, *stored, base=base) == 0
    # The departure window concerns the outbound days alone.
    fridays = {day for day in days_of_palma(transport) if day.weekday() == 4}
    transport.calls.clear()

    assert run_quiet(cache_dir, *asked, *change, base=base) == 0

    assert fridays
    assert fridays <= days_of_palma(transport)


@STORED_THEN_ASKED
def test_a_flight_back_is_no_answer_for_the_way_out_on_that_day(
    cache_dir, transport, stored, asked
):
    assert run_quiet(cache_dir, *stored, base=weekend_args("roundtrip")) == 0
    transport.calls.clear()

    assert run_quiet(cache_dir, *asked, base=weekend_args("oneway", *SUNDAY)) == 0

    assert days_of_palma(transport) == {date(2027, 3, 7)}


def test_a_compared_fare_serves_only_its_own_search_and_cache_time(
    cache_dir, transport
):
    """One Friday and back on Sunday, so one fare to ask for."""
    fares = []

    def answer(*args, return_date=None, **kwargs):
        if return_date is not None:
            fares.append(return_date)
        return fake_detail_results(*args, return_date=return_date, **kwargs)

    transport.answer = answer

    def asked(*extra):
        fares.clear()
        trip = weekend_args("roundtrip", "--dest", "PMI", "--compare-roundtrip")
        assert run_quiet(cache_dir, *extra, base=trip) == 0
        return len(fares)

    assert asked() == 1
    assert asked() == 0
    assert asked("--return-days", "sat") == 1
    assert asked("--start", "2027-03-04", "--depart-days", "thu") == 1
    assert asked("--currency", "USD") == 1
    assert asked("--origin", "STR") == 1
    age(cache_dir, by=timedelta(hours=2))
    assert asked("--cache-ttl", "3h") == 0
    assert asked("--cache-ttl", "1h") == 1


def test_a_batch_asks_only_for_the_airports_no_earlier_answer_covers(
    cache_dir, capsys, transport
):
    assert run_quiet(cache_dir, "--dest", "BCN", base=ROUNDTRIP) == 0
    transport.calls.clear()

    payload = json_run(
        cache_dir, capsys, *("--countries", "ES", "--top", "100"), base=ROUNDTRIP
    )

    # Out and back; Barcelona is then confirmed whole, Palma alone.
    assert sorted(transport.calls) == sorted(
        call
        for codes in (("GRO", "PMI"), ("GRO",), ("PMI",))
        for call in ((HOME, codes, FRI), (codes, HOME, SUN))
    )
    assert {hit["city"] for hit in payload["results"]} == {"Barcelona", "Palma"}


def test_a_search_also_shows_the_trips_an_earlier_one_confirmed(
    cache_dir, capsys, transport
):
    """More trips than ``--max-candidates``, at no extra cost."""
    search = ("--countries", "ES,PT", "--top", "100")
    wide = json_run(cache_dir, capsys, *search, base=BASE_ARGS)
    transport.calls.clear()

    narrow = json_run(
        cache_dir,
        capsys,
        *(*search, "--per-city", "1", "--max-candidates", "1"),
        base=BASE_ARGS,
    )

    assert transport.calls == []
    assert narrow["results"] == wide["results"]


def test_the_newer_of_two_answers_sets_the_price_of_a_flight(transport, tmp_path):
    """The batch and Lisbon alone bring the same flight at different prices.
    It shows once, at the newer answer's price, also when that is the dearer
    one or the one read first."""
    friday = next_friday()
    client = web_client(cache_dir=tmp_path)

    def lisbon_costs(price):
        transport.answer = flights_of({("LIS", friday): (Row(price),)})

    def searched():
        return finished_search(client, mode="oneway", end=friday.isoformat())

    def lisbon_prices(result):
        [city] = [city for city in result["cities"] if city["key"] == LISBON]
        return [row["keys"]["price"] for row in city["rows"]]

    lisbon_costs(100)
    searched()
    age(tmp_path, by=timedelta(hours=1))
    path, batch = searched()
    assert lisbon_prices(batch) == [100]

    lisbon_costs(120)
    launch_all(client, path, LISBON)
    deep = wait_for_completion(client, path, LISBON, "done")
    assert lisbon_prices(deep) == [120]

    # Now the answer for Lisbon alone is the older one.
    age(tmp_path, destinations=("LIS",), by=timedelta(hours=2))
    _, again = searched()
    assert lisbon_prices(again) == [100]


@MODES
def test_a_new_search_shows_what_a_deep_search_fetched(transport, tmp_path, mode):
    transport.answer = lisbon_alone_cheaper
    client = web_client(cache_dir=tmp_path)
    path, before = finished_search(client, **fields(mode))
    launch_all(client, path, LISBON)
    deep = wait_for_completion(client, path, LISBON, "done")
    transport.calls.clear()

    again, result = finished_search(client, **fields(mode))

    assert transport.calls == []
    # Only the prices of Lisbon asked alone are the cheaper ones.
    assert result["matrix"] == deep["matrix"] != before["matrix"]
    [choice] = client.get(deep_url(again, LISBON)).get_json()["choices"]
    assert (choice["kind"], choice["requests"]) == ("all", 0)


# --- How long an answer counts -----------------------------------------------


@BOTH_MODES
def test_a_price_is_reused_for_the_cache_ttl_only_and_stays_in_the_history(
    cache_dir, transport, base
):
    args = (*BATCH_AND_SINGLE, "--cache-ttl", "30m")
    assert run_quiet(cache_dir, *args, base=base) == 0
    first = list(transport.calls)
    age(cache_dir, by=timedelta(minutes=29))
    transport.calls.clear()

    assert run_quiet(cache_dir, *args, base=base) == 0
    assert transport.calls == []

    age(cache_dir, by=timedelta(minutes=2))
    assert run_quiet(cache_dir, *args, base=base) == 0
    assert sorted(transport.calls) == sorted(first)
    assert fetch_count(cache_dir) == 2 * len(first)


def test_a_deep_search_asks_only_for_the_days_whose_answer_expired(transport, tmp_path):
    client = web_client(cache_dir=tmp_path)
    path, _ = finished_search(client)
    launch_all(client, path, LISBON)
    wait_for_completion(client, path, LISBON, "done")
    back = next_friday() + timedelta(days=9)
    age(
        tmp_path,
        by=timedelta(days=40),
        destinations=("LIS",),
        day=back,
        direction="ret",
    )
    transport.calls.clear()
    # Without a shortlist the search shows only what the cache still answers.
    later = web_client(cache_dir=tmp_path, query={"max_candidates": 0})
    path, result = finished_search(later)
    assert result["pairs"]
    assert transport.calls == []

    choices = later.get(deep_url(path, LISBON)).get_json()["choices"]
    launch_all(later, path, LISBON)
    wait_for_completion(later, path, LISBON, "done")

    assert {choice["requests"] for choice in choices} == {1}
    assert transport.calls == [(("LIS",), ("FRA",), back)]


@pytest.mark.parametrize("spoil", [corrupt_payloads, outdate_format])
def test_an_answer_that_cannot_be_read_any_more_is_asked_again(
    cache_dir, capsys, transport, spoil
):
    """After a change of the stored format the run costs requests, no error."""
    first = json_run(cache_dir, capsys, *BATCH_AND_SINGLE)
    sent = list(transport.calls)
    spoil(cache_dir)
    transport.calls.clear()

    second = json_run(cache_dir, capsys, *BATCH_AND_SINGLE)

    assert sorted(transport.calls) == sorted(sent)
    assert second["count"] == first["count"]
    transport.calls.clear()
    assert run_quiet(cache_dir, *BATCH_AND_SINGLE) == 0
    assert transport.calls == []


@pytest.mark.parametrize("off", [("--no-cache",), ("--cache-ttl", "0")])
def test_a_cache_switched_off_is_neither_read_nor_written(cache_dir, transport, off):
    assert run_quiet(cache_dir, "--dest", "PMI", *off) == 0
    assert not cache_file(cache_dir).exists()
    assert run_quiet(cache_dir, "--dest", "PMI") == 0
    stored = fetch_count(cache_dir)
    transport.calls.clear()

    assert run_quiet(cache_dir, "--dest", "PMI", *off) == 0

    assert len(transport.calls) == 3
    assert fetch_count(cache_dir) == stored


@pytest.mark.usefixtures("cache_dir")
@pytest.mark.parametrize("xdg", [True, False], ids=["xdg-data-home", "home"])
def test_without_a_cache_dir_the_history_lies_in_the_users_data_folder(
    monkeypatch, tmp_path, xdg_config_home, xdg
):
    # The first case also shows that conftest keeps every test away from the
    # developer's own history.
    folder = xdg_config_home / "data"
    if not xdg:
        monkeypatch.delenv("XDG_DATA_HOME")
        monkeypatch.setenv("HOME", str(tmp_path))
        folder = tmp_path / ".local" / "share"

    assert run_cli([*ONEWAY_ARGS, "--dest", "PMI", "--quiet"]) == 0

    assert fetch_count(folder / "flight-search") == 3


# --- Stale prices ------------------------------------------------------------


def moment(row) -> datetime:
    return datetime.fromisoformat(row["fetched_at"])


@MODES
@pytest.mark.parametrize(
    ("options", "stale"),
    [({}, True), ({"stale_after": "72h"}, False)],
    ids=["default-24h", "stale-after-72h"],
)
def test_the_browser_gets_each_price_with_its_fetch_time_and_stale_mark(
    transport, tmp_path, mode, options, stale
):
    """A trip carries the older time of its two flights (ADR 0010). One
    direction lies two days back, so a round trip joins a fresh and an old
    flight."""
    finished_search(web_client(cache_dir=tmp_path), **fields(mode))
    aged = "ret" if mode == "roundtrip" else "out"
    age(tmp_path, direction=aged, by=timedelta(days=2))
    fetched = fetch_times(tmp_path)
    old = {when for when in fetched if when < max(fetched) - timedelta(days=1)}
    old = old or fetched

    _, result = finished_search(
        web_client(cache_dir=tmp_path, **options), **fields(mode)
    )

    def is_old(row) -> bool:
        when = moment(row)
        assert when in fetched, row
        assert row["stale"] is (stale and when in old), row
        return when in old

    if mode == "oneway":
        assert {is_old(row) for row in result["options"].values()} == {True}
        return
    choices = result["outbound_choices"]
    assert {is_old(row) for row in choices["options"].values()} == {True, False}
    assert result["pairs"]
    for pair in result["pairs"]:
        assert is_old(pair)
        assert moment(pair) == min(moment(pair["outbound"]), moment(pair["return"]))
    assert any(choices["returns_by_outbound"].values())
    for outbound, returns in choices["returns_by_outbound"].items():
        assert all(is_old(entry) for entry in returns)
        assert choices["options"][outbound]["trip_stale"] is stale


def test_an_outbound_flight_carries_the_age_of_its_cheapest_round_trip(
    transport, tmp_path
):
    """Lisbon has two airports, each asked alone. The returns from the second
    are the cheaper and fresh, those from LIS come first and are aged, so the
    cheapest round trip of an outbound is neither its first entry nor its
    oldest."""

    def answer(origins, *args, **kwargs):
        options = fake_detail_results(origins, *args, **kwargs)
        if "LSX" in origins:
            return [replace(option, price=option.price - 50) for option in options]
        return options

    transport.answer = answer
    lisbon = tuple(airport(c, "PT", municipality="Lisbon") for c in ("LIS", "LSX"))
    query = {"destination": DestinationChoice(codes=("LIS", "LSX"))}
    client = web_client(cache_dir=tmp_path, airports=lisbon, query=query)
    finished_search(client)
    age(tmp_path, direction="ret", destinations=("LIS",), by=timedelta(days=2))

    _, result = finished_search(client)

    choices = result["outbound_choices"]
    assert choices["returns_by_outbound"]
    for outbound, returns in choices["returns_by_outbound"].items():
        cheapest = min(returns, key=lambda entry: entry["keys"]["price"])
        assert returns[0]["stale"] and not cheapest["stale"]
        shown = choices["options"][outbound]
        assert shown["trip_fetched_at"] == cheapest["fetched_at"]
        assert shown["trip_stale"] is False


# --- A cache that cannot be used ---------------------------------------------


def not_a_database(file):
    file.write_bytes(GARBAGE)


def newer_than_the_code(file):
    connection = sqlite3.connect(file)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA user_version = 99")
    connection.close()


@BOTH_MODES
@pytest.mark.parametrize(
    ("spoil", "cause", "advice"),
    [
        # Its newest rows lie beside it and must move with it.
        (not_a_database, "file is not a database", "-wal"),
        (newer_than_the_code, "version 99", "--no-cache"),
    ],
)
def test_an_unusable_cache_stops_the_command_line_and_stays_as_it_is(
    cache_dir, capsys, transport, base, spoil, cause, advice
):
    """The file is the user's history: named with the cause, never replaced."""
    cache_dir.mkdir()
    spoil(cache_file(cache_dir))
    before = cache_file(cache_dir).read_bytes()

    code = run_quiet(cache_dir, "--dest", "PMI", base=base)

    err = capsys.readouterr().err.replace("\n", "")
    assert code == 2
    assert str(cache_file(cache_dir)) in err
    assert cause in err
    assert advice in err
    assert transport.calls == []
    assert cache_file(cache_dir).read_bytes() == before


@pytest.mark.parametrize("endpoint", ["/api/searches", "/api/estimate"])
def test_the_browser_answers_an_unusable_cache_with_its_path_and_runs_nothing(
    endpoint, transport, tmp_path
):
    client = web_client(cache_dir=tmp_path)
    cache_file(tmp_path).write_bytes(GARBAGE)

    response = client.post(endpoint, json={"mode": "roundtrip"})

    body = response.get_json()
    if response.status_code == 202:
        # Let a wrongly started run end while the fake provider still answers.
        join_job(f"/api/searches/{body['id']}", "search")
    assert response.status_code == 500, body
    assert str(cache_file(tmp_path)) in body["error"]
    assert "id" not in body
    assert transport.calls == []


def test_a_deep_search_answers_an_unusable_cache_and_starts_once_it_is_fixed(
    transport, tmp_path
):
    client = web_client(cache_dir=tmp_path)
    path, _ = finished_search(client)
    set_aside(tmp_path, "healthy")
    cache_file(tmp_path).write_bytes(GARBAGE)

    response = client.post(deep_url(path, LISBON), json={"kind": "all"})

    body = response.get_json()
    if response.status_code == 202:
        # Let a wrongly started job end while the fake provider still answers.
        join_job(path, "deep-search", LISBON)
    assert response.status_code == 500, body
    assert str(cache_file(tmp_path)) in body["error"]
    # No deep search was left running: once the file is gone, one starts.
    set_aside(tmp_path, "garbage")
    launch_all(client, path, LISBON)
    wait_for_completion(client, path, LISBON, "done")


@pytest.mark.parametrize(
    ("base", "method", "extra"),
    [
        (ONEWAY_ARGS, "put_leg", ()),
        (ROUNDTRIP, "put_leg", ()),
        (ROUNDTRIP, "put_roundtrip", ("--compare-roundtrip",)),
    ],
    ids=["oneway", "roundtrip", "compare-roundtrip"],
)
def test_a_cache_write_failing_mid_run_ends_the_command_line_with_its_cause(
    cache_dir, capsys, transport, monkeypatch, base, method, extra
):
    """Nothing more is asked of Google once its answers cannot be kept."""
    failing_write(monkeypatch, method)
    args = ("--dest", "PMI,LIS", "--concurrency", "1", *extra)

    # An escaping exception would fail the test with its traceback.
    code = run_quiet(cache_dir, *args, base=base)

    err = capsys.readouterr().err.replace("\n", "")
    assert code == 2
    assert WRITE_FAILURE in err
    assert "Traceback" not in err
    # The four requests of the search come before the first fare.
    assert len(transport.calls) == (1 if method == "put_leg" else 4 + 1)


@MODES
def test_a_deep_search_ending_on_a_store_error_keeps_what_it_fetched(
    mode, monkeypatch, transport, tmp_path
):
    transport.answer = lisbon_alone_cheaper
    client = web_client(cache_dir=tmp_path)
    path, before = finished_search(client, **fields(mode))
    # Round trip: the outbound and return of the first pair are written, the
    # next fetch fails. One-way: the first day is written.
    failing_write_after(monkeypatch, 2 if mode == "roundtrip" else 1)

    launch_all(client, path, LISBON)
    after = wait_for_completion(client, path, LISBON, "error")

    assert WRITE_FAILURE in after["actions"][LISBON]["error"]
    if mode == "roundtrip":
        assert len(after["pairs"]) == len(before["pairs"]) + 1
    else:
        first, earlier = (r["matrix"]["FRA"][LISBON][0] for r in (after, before))
        assert first[1] == earlier[1] - 25


def test_a_failing_close_after_a_browser_run_keeps_its_result(
    monkeypatch, transport, tmp_path
):
    """The run spent its requests, so its result stays (ADR 0009)."""
    failing_close(monkeypatch)

    _, result = finished_search(web_client(cache_dir=tmp_path))

    assert result["pairs"]


def test_a_browser_job_closes_its_store_before_it_shows_its_end(
    monkeypatch, transport, tmp_path
):
    """A finished job holds no connection (ADR 0009)."""
    client = web_client(cache_dir=tmp_path)

    with held_close(monkeypatch) as closing:
        path = start_search(client)
        assert closing.wait(5)
        assert client.get(path).get_json()["status"] == "running"
    assert wait_for_final_state(client, path)["status"] == "done"

    with held_close(monkeypatch) as closing:
        launch_all(client, path, LISBON)
        assert closing.wait(5)
        actions = client.get(path).get_json()["result"]["actions"]
        assert actions[LISBON]["status"] == "running"
    wait_for_completion(client, path, LISBON, "done")


def test_a_cache_file_renamed_between_two_browser_runs_is_created_anew(
    transport, tmp_path
):
    client = web_client(cache_dir=tmp_path)
    finished_search(client)
    first = set_aside(tmp_path, "first")
    sent = len(transport.calls)

    finished_search(client)

    assert len(transport.calls) == 2 * sent
    assert fetch_count(tmp_path) == fetch_count(first)
