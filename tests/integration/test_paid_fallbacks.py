"""Paid fallbacks: when SerpApi and SearchApi are asked, and how often.

A purchase costs a credit (docs/behaviour.md, Paid fallbacks; ADR 0018). Every
test enters at the command line or at the server ``flight-search web`` starts,
with the keys in the config file. Google is the recording fake ``transport``; a
provider is a ``fake_paid.Paid`` in place of its client's ``make_transport``, or
the real client over ``fake_paid.FakeHttp``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import urllib.request
from collections import Counter
from dataclasses import replace
from datetime import timedelta

import pytest
from cache_db import age
from cli_runs import AIRPORTS, BASE_ARGS, ONEWAY_ARGS, run_quiet, write_config
from fake_flights import empty_detail_results, fake_detail_results
from fake_paid import (
    KEY,
    OTHER_KEY,
    PAID_PRICE,
    SEARCHAPI_HOST,
    SERPAPI_HOST,
    FakeHttp,
    Paid,
    answer,
    assert_no_secret,
    paid_config,
)
from recorded_searches import LISBON, PALMA
from search_inputs import next_friday
from web_client import (
    client_from_cli,
    finished_search,
    launch_all,
    refreshed,
    start_search,
    wait_for_completion,
    wait_for_final_state,
)

from flight_search import searchapi_api, serpapi_api

ROME = "metro:rome"
# Friday 5 to Sunday 7 March 2027: three days one-way, one trip there and back.
WEEKEND = ("roundtrip", *ONEWAY_ARGS[1:])
# Every day from 5 to 16 March.
TWELVE_DAYS = (*ONEWAY_ARGS, "--end", "2027-03-16")


@pytest.fixture
def providers(monkeypatch, xdg_config_home) -> dict[str, Paid]:
    """Both providers with their keys in the config file; each sells flights."""
    paid = {"serpapi": Paid("serpapi"), "searchapi": Paid("searchapi")}
    for name, client in (("serpapi", serpapi_api), ("searchapi", searchapi_api)):
        monkeypatch.setattr(client, "make_transport", paid[name].make_transport)
    write_config(xdg_config_home, paid_config(serpapi="", searchapi=""))
    return paid


def first_days(mode: str, *, weekends: int = 1) -> dict[str, object]:
    """The fields of a browser search from two airports: one-way on one Friday, or the
    trips from Friday to Sunday of ``weekends``."""
    friday = next_friday()
    days = 0 if mode == "oneway" else 7 * weekends - 5
    return {
        "mode": mode,
        "origin": ["FRA", "STR"],
        "start": friday.isoformat(),
        "end": (friday + timedelta(days=days)).isoformat(),
    }


def bought(providers) -> tuple[int, int]:
    """The requests SerpApi and SearchApi got."""
    return len(providers["serpapi"].calls), len(providers["searchapi"].calls)


def alone_empty(origins, destinations, *args, **kwargs):
    """From two airports Google answers a batch, but nothing for one airport."""
    if kwargs.get("return_date") is None and 1 in (len(origins), len(destinations)):
        return []
    return fake_detail_results(origins, destinations, *args, **kwargs)


def paid_messages(caplog, err="") -> list[str]:
    """The warnings about the paid fallbacks, logged or printed."""
    logged = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    printed = [line for line in err.splitlines() if "warning" in line.lower()]
    return [text for text in (*logged, *printed) if "Api" in text]


def summaries(caplog) -> list[str]:
    """The lines that name the paid requests of a finished run."""
    messages = [record.getMessage() for record in caplog.records]
    return [text for text in messages if text.startswith("Paid fallbacks · ")]


# --- Which airports are bought ------------------------------------------------


@pytest.mark.parametrize(
    ("base", "destination", "airports"),
    [
        (WEEKEND, ("--dest", "LIS"), {"LIS"}),
        # Palma's confirmation asks one airport, Barcelona's two.
        (WEEKEND, ("--countries", "ES", "--compare-roundtrip"), {"PMI"}),
        # FCO is named; the confirmation of Rome asks for the rest, CIA.
        (WEEKEND, ("--add-dest", "FCO", "--countries", "ES,IT"), {"FCO", "PMI"}),
        (ONEWAY_ARGS, ("--dest", "LIS"), {"LIS"}),
        # Portugal has one airport, so its batch holds one destination.
        (ONEWAY_ARGS, ("--countries", "PT", "--add-dest", "PMI"), {"PMI"}),
    ],
    ids=[
        "roundtrip-named",
        "roundtrip-one-airport-city",
        "roundtrip-rest-of-a-city",
        "oneway-named",
        "oneway-batch-of-one",
    ],
)
def test_a_search_buys_only_for_an_airport_asked_alone(
    cache_dir, transport, providers, base, destination, airports
):
    """A batch may lack an airport only because cheaper ones crowded it out."""
    transport.answer = alone_empty

    run_quiet(cache_dir, *destination, "--serpapi-max-requests", "100", base=base)

    assert set(providers["serpapi"].airports) == airports
    assert providers["searchapi"].calls == []


@pytest.mark.parametrize(
    ("mode", "weekends", "airports"), [("oneway", 1, ["CIA"]), ("roundtrip", 2, [])]
)
def test_the_deep_search_of_a_city_with_two_airports_buys_only_one_way(
    monkeypatch, transport, providers, xdg_config_home, mode, weekends, airports
):
    """One-way it asks for each airport alone. A round trip already has the
    flights of FCO, which is named, so CIA is not worth a credit."""

    def cia_alone_empty(origins, destinations, *args, **kwargs):
        if ["CIA"] in (list(origins), list(destinations)):
            return []
        return fake_detail_results(origins, destinations, *args, **kwargs)

    transport.answer = cia_alone_empty
    # The run confirms one trip, so another one is left for the deep search.
    config = f"per_city = 1\n{paid_config(serpapi='')}"
    write_config(xdg_config_home, config)
    client = client_from_cli(monkeypatch, airports=AIRPORTS)
    fields = first_days(mode, weekends=weekends)
    path = start_search(client, **fields, countries=["IT"], dest=["FCO"])
    assert wait_for_final_state(client, path)["status"] == "done"
    assert bought(providers) == (0, 0)

    launch_all(client, path, ROME)
    wait_for_completion(client, path, ROME, "done")

    assert providers["serpapi"].airports == airports


# --- Bought once ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("serpapi", "seller", "calls"),
    [("rows", "serpapi", (3, 0)), ("empty", "searchapi", (3, 3))],
    ids=["first-provider", "second-provider"],
)
def test_a_bought_answer_serves_every_later_search_of_the_airport(
    cache_dir, transport, providers, capsys, serpapi, seller, calls
):
    """SearchApi is asked only where SerpApi has no flights, flights outside the
    window count as flights, and paid requests are no Google requests."""
    transport.answer = empty_detail_results
    providers["serpapi"].answer = serpapi

    def search(*options):
        capsys.readouterr()
        assert run_quiet(cache_dir, "--format", "json", *options) == 0
        return json.loads(capsys.readouterr().out)

    # Each provider sells flights at 08:00 and 19:00 on each of the three days.
    late = ("--dest", "LIS", "--depart-after", "20", "--max-requests", "3")
    assert run_quiet(cache_dir, *late) == 1
    assert bought(providers) == calls
    assert len(transport.calls) == 3

    # Another window, and both providers are switched off.
    off = ("--no-serpapi-fallback", "--no-searchapi-fallback")
    assert search("--dest", "LIS", *off, "--dry-run")["estimated_requests"] == 0
    second = search("--dest", "LIS", *off)
    prices = Counter(flight["total"] for flight in second["results"])
    assert prices == {PAID_PRICE[seller]: 3, PAID_PRICE[seller] + 1: 3}
    assert len(transport.calls) == 3

    # A batch reads it as well and asks Google for the other airports only.
    transport.answer = fake_detail_results
    batch = search("--countries", "IT,PT", *off)
    assert set(transport.batches[3:]) == {("CIA", "FCO")}
    assert "Lisbon" in {flight["city"] for flight in batch["results"]}
    assert bought(providers) == calls


def test_two_searches_at_the_same_time_buy_an_airport_once(
    monkeypatch, transport, providers
):
    both_asked, both_buying = threading.Barrier(2), threading.Barrier(2)

    def empty_for_both(*args, **kwargs):
        both_asked.wait(5)
        return []

    def wait_for_a_second_purchase():
        # Only a second purchase ends the wait early; one alone waits it out.
        with contextlib.suppress(threading.BrokenBarrierError):
            both_buying.wait(0.2)

    transport.answer = empty_for_both
    providers["serpapi"].on_call = wait_for_a_second_purchase
    client = client_from_cli(monkeypatch, airports=AIRPORTS)
    fields = {**first_days("oneway"), "dest": ["LIS"]}

    paths = [start_search(client, **fields) for _ in range(2)]
    results = [wait_for_final_state(client, path)["result"] for path in paths]

    assert providers["serpapi"].airports == ["LIS"]
    assert [len(result["cities"]) for result in results] == [1, 1]


def test_trips_on_the_same_day_ask_a_failing_provider_once(
    cache_dir, transport, providers
):
    """A failing request may cost a credit too."""
    transport.answer = alone_empty
    for provider in providers.values():
        provider.answer = RuntimeError("busy")

    # Two or three nights, back on Sunday or Monday: each Friday has two trips.
    args = ("--countries", "ES", "--return-days", "sun,mon", "--end", "2027-03-22")
    run_quiet(cache_dir, *args, "--serpapi-max-requests", "100", base=BASE_ARGS)

    asked = Counter(
        (origins, destinations, day)
        for origins, destinations, day, _window in providers["serpapi"].calls
    )
    assert asked
    assert set(asked.values()) == {1}


# --- The refresh of stale prices -----------------------------------------------


def stale_search(client, config_home, **fields):
    """A search that shows only prices two days old."""
    finished_search(client, **fields)
    age(config_home / "data" / "flight-search")
    return finished_search(client, **fields)


@pytest.mark.parametrize("sells", [True, False], ids=["bought", "provider-fails"])
@pytest.mark.parametrize("mode", ["oneway", "roundtrip"])
def test_a_refresh_buys_once_for_a_named_airport_google_answers_empty(
    monkeypatch, transport, providers, xdg_config_home, mode, sells
):
    """While no provider answered, the purchase is open and the old price stays."""
    # One day out, for the round trip one back as well.
    fetches = 1 if mode == "oneway" else 2
    client = client_from_cli(monkeypatch, airports=AIRPORTS)
    fields = {**first_days(mode), "dest": ["LIS"]}
    path, before = stale_search(client, xdg_config_home, **fields)
    assert bought(providers) == (0, 0)
    transport.answer = alone_empty
    if not sells:
        for provider in providers.values():
            provider.answer = RuntimeError("busy")

    after, refresh = refreshed(client, path, LISBON)

    assert refresh["summary"]["requests"] == fetches
    assert providers["serpapi"].airports == ["LIS"] * fetches
    [city], [old] = after["cities"], before["cities"]
    if not sells:
        assert (city["best"], city["rows"]) == (old["best"], old["rows"])
        assert city["gone"] == []
        return
    assert refresh["summary"]["paid"] == fetches
    assert city["best"]["price"] == fetches * PAID_PRICE["serpapi"]
    _, again = finished_search(client, **fields)
    assert again["cities"][0]["best"] == city["best"]
    assert bought(providers) == (fetches, 0)


def test_a_refresh_buys_nothing_for_the_empty_rest_of_a_city(
    monkeypatch, transport, providers, xdg_config_home
):
    """FCO is named and gets its fresh price; CIA may be missing only because
    others crowded it out."""
    client = client_from_cli(monkeypatch, airports=AIRPORTS)
    fields = {**first_days("roundtrip"), "countries": ["IT"], "dest": ["FCO"]}
    path, before = stale_search(client, xdg_config_home, **fields)

    def cia_empty_fco_cheaper(origins, destinations, *args, **kwargs):
        if ["CIA"] in (list(origins), list(destinations)):
            return []
        options = fake_detail_results(origins, destinations, *args, **kwargs)
        return [replace(option, price=option.price - 10) for option in options]

    transport.answer = cia_empty_fco_cheaper

    after, refresh = refreshed(client, path, ROME)

    def by_airports(result):
        return {
            (
                pair["outbound"]["legs"][-1]["destination"],
                pair["return"]["legs"][0]["origin"],
            ): pair
            for pair in sorted(
                result["pairs"], key=lambda pair: pair["keys"]["price"], reverse=True
            )
        }

    assert bought(providers) == (0, 0)
    assert refresh["summary"]["requests"] == 4
    rome = ("FCO", "FCO")
    assert by_airports(before).keys() > {rome}
    assert by_airports(after).keys() == {rome}
    fresh, old = by_airports(after)[rome], by_airports(before)[rome]
    assert fresh["keys"]["price"] == old["keys"]["price"] - 20
    assert fresh["stale"] is False


# --- Limit and switch -------------------------------------------------------------


@pytest.mark.parametrize(
    ("serpapi", "searchapi", "options", "calls"),
    [
        ("", "", (), (10, 10)),
        ("max_requests = 3", "fallback = false", (), (3, 0)),
        (
            "max_requests = 3\nfallback = false",
            "max_requests = 3",
            (
                *("--serpapi-fallback", "--serpapi-max-requests", "2"),
                "--no-searchapi-fallback",
            ),
            (2, 0),
        ),
        ("max_requests = 0", None, (), (0, 0)),
    ],
    ids=["defaults", "tables", "options-win", "limit-0-and-no-key"],
)
def test_a_provider_buys_as_often_as_its_table_and_options_allow(
    cache_dir,
    transport,
    providers,
    xdg_config_home,
    capsys,
    caplog,
    serpapi,
    searchapi,
    options,
    calls,
):
    """A lost limit or switch would cost money. Each provider answers empty, so
    each of the twelve days asks both; the first day over a limit warns."""
    transport.answer = empty_detail_results
    tables = {"serpapi": serpapi, "searchapi": searchapi}
    given = {name: lines for name, lines in tables.items() if lines is not None}
    write_config(xdg_config_home, paid_config(**given))
    for provider in providers.values():
        provider.answer = "empty"

    with caplog.at_level(logging.INFO, logger="flight_search"):
        run_quiet(cache_dir, "--dest", "PMI", *options, base=TWELVE_DAYS)

    assert len(transport.calls) == 12
    assert bought(providers) == calls
    assert [provider.keys for provider in providers.values()] == [
        [key] if count else []
        for key, count in zip((KEY, OTHER_KEY), calls, strict=True)
    ]
    limited = [
        f"{label}: {count} requested, {12 - count} skipped"
        for label, count in zip(("SerpApi", "SearchApi"), calls, strict=True)
        if count
    ]
    assert summaries(caplog) == (
        [f"Paid fallbacks · {' · '.join(limited)}"] if limited else []
    )
    warnings = paid_messages(caplog, capsys.readouterr().err)
    assert len(warnings) == len(limited)


@pytest.mark.parametrize(
    ("mode", "destination"),
    [
        ("oneway", {"dest": ["LIS", "PMI"]}),
        ("roundtrip", {"dest": ["LIS", "PMI"]}),
        # Palma comes with its country and is asked alone for the confirmation.
        ("roundtrip", {"dest": ["LIS"], "countries": ["ES"]}),
    ],
    ids=["oneway", "roundtrip", "roundtrip-confirmation"],
)
def test_a_deep_search_with_its_own_limit_buys_what_the_run_had_to_skip(
    monkeypatch, transport, providers, xdg_config_home, caplog, mode, destination
):
    """An airport skipped at the limit is no airport without flights."""
    # One day out, for the round trip one back as well.
    fetches = 1 if mode == "oneway" else 2
    write_config(xdg_config_home, paid_config(serpapi=f"max_requests = {fetches}"))
    transport.answer = alone_empty
    client = client_from_cli(monkeypatch, airports=AIRPORTS)

    with caplog.at_level(logging.DEBUG, logger="flight_search"):
        path = start_search(client, **first_days(mode), **destination)
        first = wait_for_final_state(client, path)
        assert first["status"] == "done", first
        assert len(providers["serpapi"].calls) == fetches
        asked_google = len(transport.calls)

        for city in (LISBON, PALMA):
            launch_all(client, path, city)
            state = wait_for_completion(client, path, city, "done")

    # Google answered every fetch already; only the skipped ones are bought.
    assert len(transport.calls) == asked_google
    assert Counter(providers["serpapi"].airports) == {"LIS": fetches, "PMI": fetches}
    assert {LISBON, PALMA} <= {city["key"] for city in state["cities"] if city["rows"]}
    assert summaries(caplog)[0] == (
        f"Paid fallbacks · SerpApi: {fetches} requested, {fetches} skipped"
    )
    assert KEY not in str(state) + caplog.text


@pytest.mark.parametrize("mode", ["oneway", "roundtrip"])
def test_a_deep_search_buys_what_a_failing_provider_did_not_answer(
    monkeypatch, transport, providers, xdg_config_home, mode
):
    """A failure is no airport without flights either."""
    write_config(xdg_config_home, paid_config(serpapi=""))
    transport.answer = alone_empty
    provider = providers["serpapi"]
    provider.answer = RuntimeError("busy")
    client = client_from_cli(monkeypatch, airports=AIRPORTS)
    path = start_search(client, **first_days(mode), dest=["LIS"])
    first = wait_for_final_state(client, path)
    assert first["status"] == "done", first
    assert not any(city["rows"] for city in first["result"]["cities"])
    failed, asked_google = list(provider.calls), len(transport.calls)

    provider.answer = "rows"
    launch_all(client, path, LISBON)
    result = wait_for_completion(client, path, LISBON, "done")

    assert len(transport.calls) == asked_google
    assert failed
    assert sorted(provider.calls[len(failed) :]) == sorted(failed)
    [city] = result["cities"]
    assert city["rows"]


def test_a_deep_search_buys_for_the_one_airport_of_a_country(
    monkeypatch, transport, providers, xdg_config_home
):
    """The run does not buy for a batch, and its empty answer is not kept for
    the deep search: the flights a paid provider has would go missing."""
    write_config(xdg_config_home, paid_config(serpapi=""))
    transport.answer = alone_empty
    client = client_from_cli(monkeypatch, airports=AIRPORTS)
    path = start_search(client, **first_days("roundtrip"), countries=["PT"])
    assert wait_for_final_state(client, path)["status"] == "done"
    assert bought(providers) == (0, 0)

    launch_all(client, path, LISBON)
    result = wait_for_completion(client, path, LISBON, "done")

    # One day out and one back.
    assert providers["serpapi"].airports == ["LIS", "LIS"]
    [city] = result["cities"]
    assert city["rows"]


def test_a_cancelled_search_buys_nothing_more_and_logs_what_it_bought(
    monkeypatch, transport, providers, caplog
):
    transport.answer = empty_detail_results
    buying, release = threading.Event(), threading.Event()

    def held():
        buying.set()
        assert release.wait(5)

    providers["serpapi"].on_call = held
    providers["serpapi"].answer = "empty"
    client = client_from_cli(monkeypatch, airports=AIRPORTS)

    with caplog.at_level(logging.INFO, logger="flight_search"):
        path = start_search(client, **first_days("oneway"), dest=["LIS"])
        try:
            assert buying.wait(5)
            assert client.post(f"{path}/cancel").status_code == 202
        finally:
            release.set()
        assert wait_for_final_state(client, path)["status"] == "cancelled"

    assert bought(providers) == (1, 0)
    [summary] = summaries(caplog)
    assert "SerpApi: 1 requested" in summary


def test_without_a_cache_no_provider_is_asked_and_only_the_run_warns(
    cache_dir, transport, providers, capsys, caplog
):
    """A paid answer that is not kept would be bought again and again."""
    transport.answer = empty_detail_results

    run_quiet(cache_dir, "--dest", "PMI", "--no-cache", "--dry-run")
    assert paid_messages(caplog, capsys.readouterr().err) == []

    run_quiet(cache_dir, "--dest", "PMI", "--no-cache")
    assert len(paid_messages(caplog, capsys.readouterr().err)) == 1
    assert bought(providers) == (0, 0)


# --- A failing provider ------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "requests"),
    [
        ((401, {"error": f"Invalid API key: {KEY}"}), 1),
        ((403, {"error": "Forbidden"}), 1),
        ((429, {"error": "Your account has run out of searches."}), 1),
        ((500, {"error": "Internal error"}), 3),
        (TimeoutError("timed out"), 3),
    ],
    ids=["http-401", "http-403", "http-429", "http-500", "timeout"],
)
def test_a_failing_provider_gives_way_to_the_next_and_is_asked_again_next_time(
    cache_dir,
    transport,
    monkeypatch,
    xdg_config_home,
    capsys,
    caplog,
    failure,
    requests,
):
    """A rejected key or an account without credits ends the provider for this
    run; no failure is stored as an answer, and none shows the key."""
    transport.answer = empty_detail_results
    write_config(xdg_config_home, paid_config(serpapi="", searchapi=""))
    nothing = answer("searchapi", currency="EUR", lists="empty")
    http = FakeHttp(outcomes={SERPAPI_HOST: failure, SEARCHAPI_HOST: nothing})
    monkeypatch.setattr(urllib.request, "urlopen", http)

    # One day after the other, so no request is under way when the first fails.
    search = ("--dest", "PMI", "--concurrency", "1")
    with caplog.at_level(logging.DEBUG):
        run_quiet(cache_dir, *search)
        first = Counter(http.hosts())
        run_quiet(cache_dir, *search, "--format", "json")

    # Three days; SearchApi's empty answers are kept, Google's too.
    assert first == {SERPAPI_HOST: requests, SEARCHAPI_HOST: 3}
    assert Counter(http.hosts()) == {SERPAPI_HOST: 2 * requests, SEARCHAPI_HOST: 3}
    assert len(transport.calls) == 3
    shown = capsys.readouterr()
    assert paid_messages(caplog, shown.err)
    assert_no_secret(shown.out + shown.err + caplog.text, http, hosts=True)
