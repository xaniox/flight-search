"""The market comparison command shares the cache and market job of the web app."""

from __future__ import annotations

import json
import signal
from dataclasses import replace
from datetime import datetime, timedelta
from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest
from cache_db import NOW, Clock, clocked_store, query
from cache_failures import WRITE_FAILURE, failing_write
from cli_runs import fix_console, run_printed, timetable, write_config
from fake_flights import use_provider
from fake_markets import (
    DAY,
    MARKET_DE,
    MARKET_US,
    NO_PRICE,
    RETURN_DAY,
    asked_pages,
    booked,
    heads,
    offer,
    opened_browsers,
    option,
    searched_client,
)
from google_rows import CLICK_URL
from web_client import start_comparison, wait_for_comparison

from flight_search import fli_api, market_compare
from flight_search.booking_browser import BookingBrowserUnavailable
from flight_search.config import SearchSettings
from flight_search.market_comparison import estimated_seconds
from flight_search.markets import Market
from flight_search.render import fmt_money
from flight_search.store import LegQuery

OUT = f"LH100@{DAY}"
INBOUND = f"LH200@{RETURN_DAY}"
SETTINGS = SearchSettings()
DETAILS = {"outbound", "return", "roundtrip", "one_ticket", "error"}
SUMMARY = {"code", "name", "status", "section", "checked", "best_total"}


@pytest.fixture(autouse=True)
def two_markets(monkeypatch):
    monkeypatch.setattr(market_compare, "load_markets", lambda: (MARKET_DE, MARKET_US))


def put_flight(history, flight, settings=SETTINGS):
    returning = flight.origin == "LIS"
    history.put_leg(
        LegQuery(
            trip_origins=("FRA",),
            trip_destinations=("LIS",),
            day=RETURN_DAY if returning else DAY,
            direction="ret" if returning else "out",
            restrictions=None,
            settings=settings,
        ),
        [flight],
    )


def arrival(flight):
    return datetime.fromisoformat(flight.arrival)


def compare(capsys, cache_dir, *args):
    return run_printed(capsys, "compare-markets", *args, "--cache-dir", str(cache_dir))


def test_cli_compares_cached_flights_and_reads_the_stored_comparison_after_a_change(
    cache_dir, capsys, monkeypatch, transport, tmp_path
):
    """Use the newest matching settings, even when another fare was seen later.

    Only the own market and cheaper ones carry details, as all markets in full
    are too long to read for an agent.
    """
    settings = replace(SETTINGS, adults=2, cabin="BUSINESS")
    original = option(hour=18)
    changed = option(hour=12)
    back = option(RETURN_DAY, origin="LIS", destination="FRA", number="200")
    clock = Clock()
    with clocked_store(cache_dir, clock) as history:
        put_flight(history, option(hour=8), settings)
        clock.now += timedelta(minutes=1)
        put_flight(history, original, settings)
        put_flight(history, replace(back, price=321.75))
        clock.now += timedelta(minutes=1)
        put_flight(history, changed)
    priced = timetable(original, back)

    def compare_in_markets(origins, destinations, day, restrictions, request, **kwargs):
        if request.country != MARKET_US.code:
            return []
        return priced(origins, destinations, day, restrictions, request, **kwargs)

    transport.answer = compare_in_markets
    markets = (MARKET_DE, MARKET_US, Market("FR", "France"))
    monkeypatch.setattr(market_compare, "load_markets", lambda: markets)

    def with_vendor_form(item, booking):
        page = booking.pages[0]
        offer = replace(
            page.offers[0],
            click=fli_api.VendorClick(url=CLICK_URL, fields=(("form", "value"),)),
        )
        return replace(booking, pages=(replace(page, offers=(offer,)),))

    browsers = opened_browsers(monkeypatch, with_vendor_form)
    args = (
        f"lh0100@{DAY}",
        INBOUND,
        "--adults",
        "2",
        "--cabin",
        "BUSINESS",
        "--thorough",
        "--all-markets",
        "--format",
        "json",
    )
    output = tmp_path / "comparison.json"
    code, stdout, stderr = compare(
        capsys, cache_dir, *args, "--quiet", "--output", str(output)
    )
    assert code == 0, stderr
    assert "Checking" not in stderr
    payload = json.loads(stdout)
    assert json.loads(output.read_text()) == payload
    assert payload.keys() == {
        *("target", "currency", "phase", "passes", "status", "markets", "winner"),
        *("current", "checked_at", "error", "vendor_error", "shopping_error"),
        *("stopped", "history_save_failed"),
    }
    assert "FRA" in stdout and "LIS" in stdout and "18:00" in stdout
    assert CLICK_URL not in stdout
    assert "321.75" not in stdout
    found = {market["code"]: market for market in payload["markets"]}
    assert {
        code: (market["section"], market["best_total"])
        for code, market in found.items()
    } == {"DE": ("own", None), "US": ("cheaper", 160.0), "FR": ("unchecked", None)}
    assert found["DE"].keys() == found["US"].keys() == SUMMARY | DETAILS
    assert found["FR"].keys() == SUMMARY
    outbound = found["US"]["outbound"]
    assert urlsplit(outbound["booking_url"]).hostname == "www.google.com"
    [vendor] = outbound["confirmed"]["offers"]
    assert vendor["vendor"] == "Test OTA"
    assert {browser.settings.adults for browser in browsers} == {2}
    assert {browser.settings.cabin for browser in browsers} == {"BUSINESS"}
    assert all(browser.options["thorough"] for browser in browsers)
    assert heads(cache_dir) == ["done"]

    with clocked_store(cache_dir, Clock(clock.now + timedelta(minutes=1))) as history:
        put_flight(history, changed, settings)
    transport.calls.clear()
    pages = len(asked_pages(browsers))
    code, stdout, stderr = compare(capsys, cache_dir, *args, "--stored")
    assert code == 0, stderr
    assert json.loads(stdout)["markets"] == payload["markets"]
    assert "Test OTA" in stdout
    assert transport.calls == []
    assert len(asked_pages(browsers)) == pages
    assert heads(cache_dir) == ["done"]


@pytest.mark.parametrize("roundtrip", [False, True], ids=["oneway", "pair"])
def test_the_printed_comparison_names_each_ticket_with_its_price_vendors_and_link(
    cache_dir, capsys, monkeypatch, transport, roundtrip
):
    """Of the cheaper markets and the own one; the others are only counted.

    Also in a narrow terminal, where a wrapped link could not be opened.
    """
    fix_console(monkeypatch, columns=80)
    out = option(price=1100.5)
    back = option(RETURN_DAY, origin="LIS", destination="FRA", number="200", price=118)
    with clocked_store(cache_dir, Clock()) as history:
        put_flight(history, out)
        put_flight(history, back)
    sold = timetable(out, back)
    # The vendors' price of the outbound flight; Poland does not list it.
    fares = {"DE": 1034.5, "US": 900.25, "AT": 1034.5, "CH": 1200.0}
    if roundtrip:
        fares["FR"] = 1300.0
    others = (
        *(Market("AT", "Austria"), Market("CH", "Switzerland")),
        *(Market("FR", "France"), Market("PL", "Poland")),
    )
    markets = [
        market
        for market in (MARKET_DE, MARKET_US, *others)
        if market.code in {*fares, "PL"}
    ]
    monkeypatch.setattr(market_compare, "load_markets", lambda: markets)
    transport.answer = lambda *args, **kwargs: (
        sold(*args, **kwargs) if args[4].country in fares else []
    )

    def book(item, _):
        if item.options[0] == out:
            fare = fares[item.market.code]
            return booked(offer("Kiwi", fare), offer("Opodo", fare))
        return NO_PRICE if item.market == MARKET_DE else booked(offer("TAP", 118.0))

    opened_browsers(monkeypatch, book, lambda item: booked(offer("TAP", 1250.0)))
    flights = (OUT, INBOUND) if roundtrip else (OUT,)

    code, printed, stderr = compare(capsys, cache_dir, *flights)
    assert code == 0, stderr
    total = len(markets)
    assert f"Checking markets: {total}/{total}" in stderr
    assert "Checking vendor prices: " in stderr
    code, stored, stderr = compare(capsys, cache_dir, *flights, "--stored")
    assert (code, stderr) == (0, "")

    for number, flight in enumerate(flights):
        other = [*flights]
        other[number] = flight.replace("LH", "LX")
        assert compare(capsys, cache_dir, *other, "--stored")[0] == 1

    _, stdout, _ = compare(capsys, cache_dir, *flights, "--stored", "--format", "json")
    payload = json.loads(stdout)
    details = {market["code"]: market for market in payload["markets"]}
    # Old prices must not read as fresh ones.
    ended = datetime.fromisoformat(payload["stored_at"]).astimezone()
    age = f"From {ended:%a %d %b %Y, %H:%M} · {total} markets · 1 adult"
    assert age in stored and "From " not in printed

    def tickets(code, return_vendor):
        def link(ticket):
            return details[code][ticket]["booking_url"]

        outbound = f"{fmt_money(fares[code], 'EUR')} · Kiwi · Opodo"
        if not roundtrip:
            return [f"Flight · {outbound}", link("outbound")]
        return [
            *(f"Outbound · {outbound}", link("outbound")),
            f"Return · {fmt_money(118, 'EUR')} · {return_vendor}",
            link("return"),
            *(f"Round trip · {fmt_money(1250, 'EUR')} · TAP", link("roundtrip")),
        ]

    back_price = 118 if roundtrip else 0
    # Without a vendor for the own return flight the saving is not certain.
    saving = f"{'Potentially ' if roundtrip else ''}{fmt_money(134.25, 'EUR')}"
    expected = [
        (
            f"{MARKET_US.name} · {fmt_money(900.25 + back_price, 'EUR')}"
            f" · {saving} less than {MARKET_DE.name}"
        ),
        *tickets("US", "TAP"),
        f"{MARKET_DE.name} · {fmt_money(1034.5 + back_price, 'EUR')}",
        *tickets("DE", "No vendor price"),
        (
            f"1 at the same price · {'2 cost' if roundtrip else '1 costs'} more"
            " · 1 not fully checked"
        ),
    ]
    trip = [f"FRA → LIS · {DAY:%a %d %b %Y} · 18:00 – {arrival(out):%H:%M}"]
    if roundtrip:
        trip.append(
            f"LIS → FRA · {RETURN_DAY:%a %d %b %Y} · 18:00 – {arrival(back):%H:%M}"
        )
    for text in (printed, stored):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        assert lines[: len(trip)] == trip
        assert lines[-len(expected) :] == expected
        assert not [market.name for market in others if market.name in text]


US_CHEAPER = {"DE": 100.0, "US": 70.0}
# The search price of each market with the flight, further arguments and the lines
# to print. Only the own market has a vendor price, 80.
INCOMPLETE = {
    "none-cheaper": (
        {"DE": 100.0, "US": 100.0},
        (),
        ("No cheaper market found", "1 not fully checked"),
    ),
    "own-price-missing": (
        {"US": 70.0},
        ("--all-markets",),
        (
            f"{MARKET_US.name} · {fmt_money(70, 'EUR')}",
            f"No price for {MARKET_DE.name}. Savings are unavailable.",
        ),
    ),
    "no-price": (
        {},
        ("--all-markets",),
        ("No market has a price for these flights.", "1 not fully checked"),
    ),
    "stopped": (
        {"US": 70.0},
        (),
        (
            (
                f"Flight missing in {MARKET_DE.name}. The other markets were not"
                " checked; use --all-markets to check them."
            ),
        ),
    ),
    "vendor-error": (
        US_CHEAPER,
        (),
        (
            (
                f"{MARKET_US.name} · {fmt_money(70, 'EUR')}"
                f" · Potentially {fmt_money(30, 'EUR')} less than {MARKET_DE.name}"
            ),
            "Vendor prices incomplete: no browser.",
        ),
    ),
    "not-saved": (
        US_CHEAPER,
        (),
        (
            (
                f"{MARKET_US.name} · {fmt_money(70, 'EUR')}"
                f" · Potentially {fmt_money(10, 'EUR')} less than {MARKET_DE.name}"
            ),
            "Not saved to history.",
        ),
    ),
    "throttled": (
        {"DE": 100.0},
        ("--concurrency", "1"),
        (
            (
                "Market check incomplete: {shopping_error}."
                " The other markets were not checked."
            ),
            f"{market_compare.MIN_CONSECUTIVE_FAILURES} not fully checked",
        ),
    ),
    "all-failed": ({}, (), ("No market could be compared.",)),
}


@pytest.mark.parametrize("scenario", INCOMPLETE)
def test_the_printed_comparison_says_what_it_could_not_find_or_check(
    cache_dir, capsys, monkeypatch, transport, scenario
):
    """A missing or cut-off result must not read as a complete one."""
    prices, args, expected = INCOMPLETE[scenario]
    fix_console(monkeypatch, columns=200)
    flight = option()
    with clocked_store(cache_dir, Clock()) as history:
        put_flight(history, flight)
    markets = [MARKET_DE, MARKET_US]
    if scenario == "throttled":
        markets += [Market(f"X{letter}", f"Land {letter}") for letter in "ABCDEFGHIJ"]
    monkeypatch.setattr(market_compare, "load_markets", lambda: markets)

    def answer(*args, **kwargs):
        price = prices.get(args[4].country)
        if price is not None:
            return [replace(flight, price=price)]
        if scenario in ("throttled", "all-failed"):
            raise RuntimeError("throttled")
        return []

    transport.answer = answer

    def book(item, booking):
        if scenario == "vendor-error":
            raise BookingBrowserUnavailable("no browser")
        return booking if item.market == MARKET_DE else NO_PRICE

    opened_browsers(monkeypatch, book)
    if scenario == "not-saved":
        failing_write(monkeypatch, "put_market_comparison")

    _, stdout, _ = compare(capsys, cache_dir, OUT, *args, "--format", "json")
    shopping_error = json.loads(stdout)["shopping_error"]
    wanted = {line.format(shopping_error=shopping_error) for line in expected}
    runs = [[*args]]
    if scenario in ("none-cheaper", "own-price-missing", "vendor-error"):
        # The history shows only comparisons with a price that checked all markets.
        runs.append([*args, "--stored"])
    for run in runs:
        code, stdout, stderr = compare(capsys, cache_dir, OUT, *run)
        # A script must not take a failure for a result without a cheaper market.
        assert code == (2 if scenario == "all-failed" else 0), stderr
        printed = stderr if scenario == "all-failed" else stdout
        assert wanted - {line.strip() for line in printed.splitlines()} == set()
        if shopping_error:
            assert "No cheaper market found" not in stdout


@pytest.mark.parametrize(
    ("args", "code", "reason"),
    [
        ((OUT, "--max-requests", "1"), 2, "--max-requests"),
        (
            (f"LH999@{DAY}",),
            1,
            f"LH999@{DAY} is not in the cache. Search for its route",
        ),
        ((OUT, "--stored"), 1, "No stored comparison"),
        ((OUT,), 2, WRITE_FAILURE),
    ],
    ids=["budget", "unknown", "no-stored", "broken-cache"],
)
def test_cli_explains_why_it_cannot_compare_without_fetching(
    cache_dir, capsys, monkeypatch, transport, args, code, reason
):
    with clocked_store(cache_dir, Clock()) as history:
        put_flight(history, option())
    browsers = opened_browsers(monkeypatch)
    if reason == WRITE_FAILURE:
        failing_write(monkeypatch, "market_rows")

    ended, _, stderr = compare(capsys, cache_dir, *args)

    assert (ended, reason in stderr) == (code, True), stderr
    assert transport.calls == []
    assert browsers == []


def test_a_dry_run_estimates_the_requests_and_the_time_without_fetching(
    cache_dir, capsys, monkeypatch, transport, tmp_path, xdg_config_home
):
    """Also with ``stored`` in the config file, which the command line overrides."""
    write_config(xdg_config_home, "stored = true\n")
    with clocked_store(cache_dir, Clock()) as history:
        put_flight(history, option())
        put_flight(
            history, option(RETURN_DAY, origin="LIS", destination="FRA", number="200")
        )
    browsers = opened_browsers(monkeypatch)
    output = tmp_path / "estimate.json"
    args = (OUT, INBOUND, "--dry-run")

    code, stdout, stderr = compare(capsys, cache_dir, *args, "--output", str(output))

    assert code == 0, stderr
    estimate = json.loads(output.read_text())
    assert (estimate["requests"], estimate["booking_pages"]) == (4, 6)
    shortest, longest = (
        round(seconds / 60)
        for seconds in (
            estimate["estimated_seconds"],
            estimated_seconds(estimate["booking_pages_max"]),
        )
    )
    text = " ".join(stdout.split())
    assert "4 search requests and 6 to 12 booking pages" in text
    assert f"{shortest} to {longest} minutes" in text
    code, stdout, stderr = compare(capsys, cache_dir, *args, "--format", "json")
    assert code == 0, stderr
    assert json.loads(stdout) == estimate
    assert transport.calls == []
    assert browsers == []


def test_a_web_comparison_excludes_the_cli_on_the_same_cache(
    cache_dir, capsys, monkeypatch
):
    """Separate cache handles must still contend for the same running job."""
    with clocked_store(cache_dir, Clock()) as history:
        put_flight(history, option())
    client, path, result = searched_client(monkeypatch, cache_dir=cache_dir)
    entered, finish = Event(), Event()

    def hold_booking(item, booking):
        entered.set()
        assert finish.wait(timeout=10), "CLI contender never returned"
        return booking

    opened_browsers(monkeypatch, hold_booking)
    start_comparison(client, path, result["pairs"][0])
    try:
        assert entered.wait(timeout=5), "browser never began pricing vendors"
        code, stdout, stderr = compare(capsys, cache_dir, OUT)
    finally:
        finish.set()
        wait_for_comparison(client, path, "done")
    assert code == 2 and "already running" in (stdout + stderr).lower()
    assert not stdout
    assert heads(cache_dir) == ["done"]
    use_provider(monkeypatch, timetable(option()))
    code, _, stderr = compare(capsys, cache_dir, OUT)
    assert code == 0, stderr
    assert heads(cache_dir) == ["done", "done"]


@pytest.mark.parametrize("interruption", [signal.SIGINT, signal.SIGTERM])
def test_interrupted_cli_comparison_keeps_completed_prices(
    cache_dir, capsys, monkeypatch, transport, tmp_path, interruption
):
    flight = option()
    with clocked_store(cache_dir, Clock(NOW)) as history:
        put_flight(history, flight)
    transport.answer = timetable(flight)
    before = signal.getsignal(interruption)
    delivered = Event()

    def interrupt(item, booking):
        if not delivered.is_set():
            assert signal.getsignal(interruption) != before, (
                "no CLI cancellation handler"
            )
            delivered.set()
            signal.raise_signal(interruption)
        return booking

    opened_browsers(monkeypatch, interrupt)
    output = tmp_path / "comparison.json"
    code, stdout, stderr = compare(capsys, cache_dir, OUT, "--output", str(output))
    assert delivered.is_set(), stderr
    assert code == 130
    assert "Cancelled. The comparison is incomplete." in stdout
    payload = json.loads(output.read_text())
    [own] = [row for row in payload["markets"] if row["code"] == "DE"]
    assert own["outbound"]["confirmed"]["price"] == 80.0
    vendor_prices = query(cache_dir, "SELECT market, price FROM market_vendor_offer")
    assert vendor_prices == [("DE", 80.0)]
    assert heads(cache_dir) == ["cancelled"]
    assert signal.getsignal(interruption) == before


def test_a_saved_market_comparison_prints_its_browser_link(
    cache_dir, capsys, monkeypatch, transport, xdg_config_home
):
    """A saved comparison can be opened for the party and cabin it priced."""
    address = "http://flightbox.example.org:8765"
    write_config(xdg_config_home, f'web_url = "{address}"\ncache_dir = "{cache_dir}"\n')
    settings = replace(SETTINGS, adults=2, cabin="BUSINESS")
    flight = option()
    with clocked_store(cache_dir, Clock()) as history:
        put_flight(history, flight, settings)
    transport.answer = timetable(flight)
    opened_browsers(monkeypatch)
    args = (OUT, "--adults", "2", "--cabin", "BUSINESS", "--quiet")

    code, stdout, err = compare(capsys, cache_dir, *args, "--format", "json")

    assert code == 0, err
    assert heads(cache_dir) == ["done"]
    link = json.loads(stdout)["web_url"]
    parts = urlsplit(link)
    assert f"{parts.scheme}://{parts.netloc}" == address
    assert parse_qs(parts.query) == {
        "flight": [OUT],
        "compare": ["true"],
        "adults": ["2"],
        "cabin": ["BUSINESS"],
    }

    transport.calls.clear()
    code, stdout, err = compare(capsys, cache_dir, *args, "--stored")
    assert code == 0, err
    assert link in stdout
    assert transport.calls == []
