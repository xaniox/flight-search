"""The market comparison, from its start in the server to the shown and kept result.

One exact itinerary is priced in every market, first at Google, then at the
vendors on the booking pages (docs/behaviour.md, Market comparison; ADR 0015).
Every test runs a search and compares a card of it through the Flask client.
Google is a fake behind ``fake_flights.use_provider``, the booking pages come
from ``fake_markets``; the history (ADR 0017) is read with SQL of its own.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date, datetime
from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest
from cache_db import cache_file, count, query
from cache_failures import (
    GARBAGE,
    WRITE_FAILURE,
    failing_close,
    failing_write,
    held_close,
    set_aside,
)
from fake_flights import fake_detail_results, use_provider
from fake_markets import (
    MARKET_DE,
    MARKET_US,
    FakeBookingBrowser,
    FakeBrowser,
    FakeFactory,
    VirtualClock,
    blank_page,
    one_offer_per_answer,
    opened_browsers,
    searched_client,
    vendor_page,
)
from recorded_searches import Recorder
from web_client import finished_search, start_comparison, wait_for_comparison

from flight_search import booking_browser, market_compare, web
from flight_search.booking_browser import (
    BookingBrowser,
    BookingBrowserUnavailable,
    BrowserBooking,
)
from flight_search.config import SearchSettings
from flight_search.markets import Market, load_markets
from flight_search.windows import HourBounds


def comparison_url(path: str) -> str:
    return f"{path}/market-comparison"


def pair_card(result) -> dict[str, str]:
    """What the browser sends to compare the first round trip of ``result``."""
    return {"kind": "pair", "row": result["pairs"][0]["id"]}


def google(answer):
    """A provider that lets ``answer(market, options)`` change its options."""

    def search(*args, **kwargs):
        return answer(args[4].country, fake_detail_results(*args, **kwargs))

    return search


def dearer(options, by):
    return [replace(option, price=option.price + by) for option in options]


def ranking(comparison) -> list[tuple[str, float | None]]:
    """Each market in the order of the table with its savings."""
    return [
        (market["code"], market["delta_to_current"]) for market in comparison["markets"]
    ]


def heads(directory) -> list[str]:
    """The end states of the comparisons the history holds."""
    rows = query(directory, "SELECT status FROM market_comparison ORDER BY id")
    return [status for (status,) in rows]


# --- The result -------------------------------------------------------------------


def test_the_cheapest_vendor_total_wins_and_ranks_the_markets(monkeypatch, tmp_path):
    """The vendor price decides, not Google's. Germany, the market of the search,
    is the cheaper one at Google and the dearer one at the vendor."""
    vendors = {
        "DE": (80.0, "https://example.test/vendor"),
        "US": (70.0, "http://example.test/insecure"),
    }

    def book(item, booking):
        price, url = vendors[item.market.code]
        return replace(booking, price=price, booking_url=url)

    def answer(market, options):
        # Every flight is listed twice, the dearer one first.
        extra = 10.0 if market == "US" else 0.0
        return [*dearer(options, extra + 40.0), *dearer(options, extra)]

    client, path, result = searched_client(monkeypatch, cache_dir=tmp_path)
    pair = result["pairs"][0]
    use_provider(monkeypatch, google(answer))
    opened_browsers(monkeypatch, book)

    start_comparison(client, path, pair)
    comparison = wait_for_comparison(client, path, "done")

    assert comparison["winner"] == "US"
    assert ranking(comparison) == [("US", -20.0), ("DE", 0.0)]
    us, de = comparison["markets"]
    assert (us["total"], de["total"]) == (pair["total"] + 20.0, pair["total"])
    assert (us["confirmed_total"], de["confirmed_total"]) == (140.0, 160.0)
    # Only a safe address becomes a link; each market has its own at Google.
    assert us["outbound"]["confirmed"]["booking_url"] is None
    assert de["outbound"]["confirmed"]["booking_url"] == vendors["DE"][1]
    assert [parse_qs(urlsplit(row["booking_url"]).query)["gl"] for row in (us, de)] == [
        ["US"],
        ["DE"],
    ]
    # The history keeps every option Google gave and which one was chosen.
    assert heads(tmp_path) == ["done"]
    chosen = query(
        tmp_path,
        "SELECT market, sum(price * selected), sum(selected), count(*) > 2"
        " FROM market_shopping_option GROUP BY market ORDER BY market",
    )
    assert chosen == [("DE", de["total"], 2, 1), ("US", us["total"], 2, 1)]


def test_a_comparison_asks_each_market_once_per_flight_as_estimated(
    monkeypatch, tmp_path
):
    """The dialog names the cost first. Thorough loads every vendor page twice;
    neither run reads the cache or the history, as fresh prices are the purpose."""
    client, path, result = searched_client(
        monkeypatch, cache_dir=tmp_path, query={"concurrency": 3}
    )
    pair, card = result["pairs"][0], pair_card(result)
    asked = []

    def recorded(origins, destinations, day, window, settings, **kwargs):
        asked.append((settings, *origins, *destinations, day, window))
        return fake_detail_results(
            origins, destinations, day, window, settings, **kwargs
        )

    use_provider(monkeypatch, recorded)
    browsers = opened_browsers(monkeypatch)

    normal, thorough = (
        client.get(comparison_url(path), query_string={**card, "thorough": flag})
        for flag in ("0", "1")
    )
    for flag, response in ((False, normal), (True, thorough)):
        estimate = response.get_json()
        assert estimate["markets"] == 2
        assert estimate["requests"] == 4
        assert estimate["vendor_requests"] == (8 if flag else 4)
        assert estimate["vendor_requests_max"] == 8
        assert estimate["over_limit"] is True  # this client's max_requests is 1
    # The pauses between the page starts, 2.75 s on average.
    more_seconds = (
        thorough.get_json()["estimated_seconds"]
        - normal.get_json()["estimated_seconds"]
    )
    assert more_seconds == pytest.approx(2.75 * 4, abs=1)
    assert asked == []

    # Each flight in each market, narrowed to its departure hour.
    base = SearchSettings(currency="EUR")
    expected = []
    for country in ("DE", "US"):
        for direction, day in (("outbound", "depart_date"), ("return", "return_date")):
            leg = pair[direction]["legs"][0]
            hour = datetime.fromisoformat(leg["departure"]).hour
            route = (leg["origin"], leg["destination"], date.fromisoformat(pair[day]))
            window = HourBounds(earliest_departure=hour, latest_departure=hour)
            expected.append((replace(base, country=country), *route, window))
    for flag in (False, True):
        response = client.post(comparison_url(path), json={**card, "thorough": flag})
        assert response.status_code == 202, response.get_json()
        wait_for_comparison(client, path, "done")
        assert sorted(asked, key=repr) == sorted(expected, key=repr)
        asked.clear()

    assert [browser.options for browser in browsers] == [
        {"thorough": False, "concurrency": 3},
        {"thorough": True, "concurrency": 3},
    ]
    assert query(tmp_path, "SELECT thorough FROM market_comparison ORDER BY id") == [
        (0,),
        (1,),
    ]


def test_a_comparison_asks_the_shipped_markets_all_of_them(monkeypatch):
    """``refresh_markets.py`` rewrites the list, and a broken row ends every
    comparison."""
    client, path, result = searched_client(monkeypatch, markets=load_markets())

    start_comparison(client, path, result["pairs"][0])
    comparison = wait_for_comparison(client, path, "done")

    names = {market["code"]: market["name"] for market in comparison["markets"]}
    assert {"DE": "Germany", "US": "United States", "ZW": "Zimbabwe"}.items() <= (
        names.items()
    )


def test_only_a_market_that_sells_every_flight_in_the_currency_is_ranked(monkeypatch):
    """Others stay in the table with their reason, below the ranked ones. Where a
    vendor gave no price, Google's price counts for that flight."""
    france, britain, portugal = (
        Market("FR", "France"),
        Market("GB", "United Kingdom"),
        Market("PT", "Portugal"),
    )
    client, path, result = searched_client(
        monkeypatch, markets=(MARKET_DE, france, britain, portugal, MARKET_US)
    )
    pair = result["pairs"][0]
    home = pair["outbound"]["legs"][0]["origin"]

    def answer(market, options):
        outbound = options[0].origin == home
        if market == "FR":
            raise RuntimeError("market unavailable")
        if market == "GB" and outbound:
            return [replace(option, currency="GBP") for option in options]
        if market == "PT" and not outbound:
            return []
        return options

    def book(item, booking):
        sold = {"US": item.option.origin == home, "GB": item.option.origin != home}
        if sold.get(item.market.code):
            return replace(booking, price=1.0)
        return BrowserBooking("partial")

    use_provider(monkeypatch, google(answer))
    browsers = opened_browsers(monkeypatch, book)
    start_comparison(client, path, pair)
    comparison = wait_for_comparison(client, path, "done")

    assert [
        (row["code"], row["status"], row["ranking_total"])
        for row in comparison["markets"]
    ] == [
        ("US", "priced", 1.0 + pair["return"]["price"]),
        ("DE", "priced", pair["total"]),
        ("FR", "failed", None),
        ("GB", "currency_mismatch", None),
        ("PT", "not_seen", None),
    ]
    assert comparison["winner"] == "US"
    assert comparison["error"] is None
    # No page for a market without both flights.
    [browser] = browsers
    assert {item.market.code for item in browser.items} == {"US", "DE", "GB"}


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (RuntimeError("fake browser crashed"), "RuntimeError: fake browser crashed"),
        (BookingBrowserUnavailable("no browser found"), "no browser found"),
    ],
    ids=["crash", "unavailable"],
)
def test_without_vendor_prices_the_google_prices_rank_the_markets(
    failure, message, monkeypatch
):
    """A failing or missing browser ends the comparison with a warning, not as
    an error."""

    def book(item, booking):
        raise failure

    client, path, result = searched_client(monkeypatch)
    use_provider(
        monkeypatch,
        google(lambda market, found: dearer(found, -10.0 if market == "US" else 0.0)),
    )
    opened_browsers(monkeypatch, book)

    start_comparison(client, path, result["pairs"][0])
    comparison = wait_for_comparison(client, path, "done")

    assert comparison["error"] is None
    assert comparison["vendor_error"] == message
    assert comparison["winner"] == "US"
    assert ranking(comparison) == [("US", -20.0), ("DE", 0.0)]
    # Without a cache there is no history that could fail.
    assert "history_save_failed" not in comparison


# --- The own market first ---------------------------------------------------------------


@pytest.mark.parametrize("missing", ["outbound", "return"])
def test_a_flight_missing_in_the_own_market_stops_before_the_other_markets(
    missing, monkeypatch, tmp_path
):
    """Two requests show that the market of the search does not list a flight;
    the hundreds for the other markets follow only when the user asks for them."""
    client, path, result = searched_client(
        monkeypatch,
        markets=(MARKET_US, MARKET_DE),
        cache_dir=tmp_path,
        query={"concurrency": 2},
    )
    pair = result["pairs"][0]
    departs_from = pair[missing]["legs"][0]["origin"]
    asked = []

    def answer(market, options):
        asked.append(market)
        if market == "DE" and options[0].origin == departs_from:
            return []
        return options

    use_provider(monkeypatch, google(answer))
    browsers = opened_browsers(monkeypatch)

    start_comparison(client, path, pair)
    comparison = wait_for_comparison(client, path, "done")

    assert asked == ["DE", "DE"]
    assert browsers == []
    assert comparison["stopped"] is True
    assert comparison["error"] is None
    assert comparison["winner"] is None
    # The row of the own market tells which flight is missing.
    [own] = comparison["markets"]
    assert own["code"] == "DE"
    assert {leg: own[leg]["status"] for leg in ("outbound", "return")} == {
        "outbound": "priced",
        "return": "priced",
        missing: "not_seen",
    }
    kept = (
        "SELECT status, shopping_error IS NOT NULL FROM market_comparison ORDER BY id"
    )
    assert query(tmp_path, kept) == [("done", 1)]

    asked.clear()
    response = client.post(
        comparison_url(path), json={**pair_card(result), "all_markets": True}
    )
    assert response.status_code == 202, response.get_json()
    comparison = wait_for_comparison(client, path, "done")

    assert sorted(asked) == ["DE", "DE", "US", "US"]
    assert not comparison.get("stopped")
    assert comparison["winner"] == "US"
    assert {row["code"]: row["status"] for row in comparison["markets"]} == {
        "DE": "not_seen",
        "US": "priced",
    }
    assert query(tmp_path, kept) == [("done", 1), ("done", 0)]


def test_a_failed_request_in_the_own_market_does_not_stop_the_comparison(monkeypatch):
    """A failure says nothing about the flight. The own market is asked first,
    wherever it stands in the list."""
    client, path, result = searched_client(monkeypatch, markets=(MARKET_US, MARKET_DE))
    asked = []

    def answer(market, options):
        asked.append(market)
        if market == "DE":
            raise RuntimeError("market unavailable")
        return options

    use_provider(monkeypatch, google(answer))

    start_comparison(client, path, result["pairs"][0])
    comparison = wait_for_comparison(client, path, "done")

    assert asked == ["DE", "DE", "US", "US"]
    assert not comparison.get("stopped")
    assert comparison["winner"] == "US"
    assert {row["code"]: row["status"] for row in comparison["markets"]} == {
        "DE": "failed",
        "US": "priced",
    }


# --- The chosen card ----------------------------------------------------------------


def chosen_pair(result):
    pair = result["pairs"][-1]
    return (
        {"row": pair["id"]},
        [
            (pair["depart_date"], pair["outbound"]),
            (pair["return_date"], pair["return"]),
        ],
        pair["total"],
    )


def chosen_combination(result):
    choices = result["outbound_choices"]
    group = choices["outbound_groups"][-1]
    outbound = group["options"][-1]
    inbound = choices["returns_by_outbound"][outbound][-1]
    return (
        {"outbound": outbound, "return": inbound["id"]},
        [
            (group["date"], choices["options"][outbound]),
            (inbound["date"], choices["options"][inbound["id"]]),
        ],
        inbound["keys"]["price"],
    )


def chosen_oneway(result):
    row = result["cities"][-1]["rows"][-1]
    return (
        {"row": row["id"]},
        [(row["date"], result["options"][row["id"]])],
        row["keys"]["price"],
    )


@pytest.mark.parametrize(
    ("kind", "mode", "choose"),
    [
        ("pair", "roundtrip", chosen_pair),
        ("combination", "roundtrip", chosen_combination),
        ("oneway", "oneway", chosen_oneway),
    ],
    ids=["pair", "combination", "oneway"],
)
def test_the_comparison_targets_the_flights_of_the_chosen_card(
    kind, mode, choose, monkeypatch
):
    """The flights, days, route and total of the card, which is the last of several,
    and every market gets a vendor price for each of its flights."""
    client, path, result = searched_client(monkeypatch, mode=mode)
    browsers = opened_browsers(monkeypatch)
    fields, legs, total = choose(result)
    card = {"kind": kind, **fields}

    response = client.get(comparison_url(path), query_string=card)

    assert response.status_code == 200, response.get_json()
    target = response.get_json()["target"]
    assert target["kind"] == kind
    assert target["shopping_total"] == total
    shown = [leg for leg in (target["outbound"], target["return"]) if leg is not None]
    assert [
        {name: leg[name] for name in ("date", "route", "flights", "price")}
        for leg in shown
    ] == [
        {
            "date": day,
            "route": f"{flight['legs'][0]['origin']}"
            f" → {flight['legs'][-1]['destination']}",
            "flights": flight["legs"],
            "price": flight["price"],
        }
        for day, flight in legs
    ]

    response = client.post(comparison_url(path), json=card)
    assert response.status_code == 202, response.get_json()
    comparison = wait_for_comparison(client, path, "done")
    [browser] = browsers
    assert [
        (item.market.code, item.option.origin, item.option.price)
        for item in browser.items
    ] == [
        (code, flight["legs"][0]["origin"], flight["price"])
        for code in ("DE", "US")
        for _, flight in legs
    ]
    # Every page of the fake sells its flight for 80.
    assert {row["code"]: row["confirmed_total"] for row in comparison["markets"]} == {
        code: 80.0 * len(legs) for code in ("DE", "US")
    }


@pytest.mark.parametrize(
    ("searched_for", "chosen", "adults"),
    [(1, {"adults": web.MAX_ADULTS}, web.MAX_ADULTS), (2, {}, 2)],
    ids=["chosen", "from-the-search"],
)
def test_a_comparison_prices_the_chosen_adults_or_those_of_the_search(
    searched_for, chosen, adults, monkeypatch
):
    """The total and the link of the card belong to the adults of the search, so
    another count shows no total and leads to another booking page."""
    client, path, result = searched_client(
        monkeypatch,
        query={"settings": SearchSettings(currency="EUR", adults=searched_for)},
    )
    browsers = opened_browsers(monkeypatch)
    pair = result["pairs"][0]
    card = {**pair_card(result), **chosen}
    same = adults == searched_for

    estimate = client.get(comparison_url(path), query_string=card).get_json()
    assert estimate["target"]["adults"] == adults
    assert estimate["target"]["shopping_total"] == (pair["total"] if same else None)

    response = client.post(comparison_url(path), json=card)
    assert response.status_code == 202, response.get_json()
    comparison = wait_for_comparison(client, path, "done")
    assert comparison["target"]["adults"] == adults
    assert [browser.settings.adults for browser in browsers] == [adults]
    links = {market["code"]: market["booking_url"] for market in comparison["markets"]}
    assert (links["DE"] == pair["booking_url"]) is same


ADULTS_ERROR = (
    f"adults must be a whole number from {web.MIN_ADULTS} to {web.MAX_ADULTS}."
)


@pytest.mark.parametrize(
    ("fields", "status", "message"),
    [
        ({"adults": web.MIN_ADULTS - 1}, 400, ADULTS_ERROR),
        ({"adults": web.MAX_ADULTS + 1}, 400, ADULTS_ERROR),
        ({"row": "missing"}, 404, None),
    ],
    ids=["too-few-adults", "too-many-adults", "unknown-card"],
)
def test_a_comparison_that_cannot_be_priced_does_not_start(
    monkeypatch, fields, status, message
):
    client, path, result = searched_client(monkeypatch)

    response = client.post(comparison_url(path), json={**pair_card(result), **fields})

    assert response.status_code == status
    error = response.get_json()["error"]
    assert error == message if message else error
    assert "comparison" not in client.get(path).get_json()


# --- One at a time, cancel and the end ------------------------------------------------


def test_a_second_comparison_waits_for_the_first_one_of_any_search(monkeypatch):
    """Two would send twice the requests to Google at the same time."""
    client, first_path, first = searched_client(monkeypatch)
    second_path, second = finished_search(client, mode="roundtrip")
    asked, release = Event(), Event()

    def held(*args, **kwargs):
        asked.set()
        assert release.wait(5)
        return fake_detail_results(*args, **kwargs)

    use_provider(monkeypatch, held)
    start_comparison(client, first_path, first["pairs"][0])
    try:
        assert asked.wait(5)
        for path, result in ((first_path, first), (second_path, second)):
            refused = client.post(comparison_url(path), json=pair_card(result))
            assert refused.status_code == 409
    finally:
        release.set()
    wait_for_comparison(client, first_path, "done")


def test_a_cancel_stops_the_vendor_pages(monkeypatch):
    client, path, result = searched_client(monkeypatch)
    started, release = Event(), Event()

    class HeldBookingBrowser(FakeBookingBrowser):
        def price_many(self, items, *, cancel, progress):
            started.set()
            assert release.wait(5)
            assert cancel.is_set()

    monkeypatch.setattr(market_compare, "BookingBrowser", HeldBookingBrowser)
    start_comparison(client, path, result["pairs"][0])
    try:
        assert started.wait(5)
        # The dialog shows how far a run of minutes is.
        shown = client.get(path).get_json()["comparison"]
        assert shown["phase"] == "vendors"
        assert shown["search"] == {"done": 2, "total": 2}
        assert shown["vendors"] == {"done": 0, "total": 4}
        assert client.post(f"{comparison_url(path)}/cancel").status_code == 202
    finally:
        release.set()

    wait_for_comparison(client, path, "cancelled")
    assert client.post(f"{comparison_url(path)}/cancel").status_code == 409


def all_markets_answer(client, path, pair, monkeypatch):
    start_comparison(client, path, pair)


def all_markets_fail(client, path, pair, monkeypatch):
    def unreachable(*args, **kwargs):
        raise RuntimeError("market unavailable")

    use_provider(monkeypatch, unreachable)
    start_comparison(client, path, pair)


def cancelled_with_a_partial_market(client, path, pair, monkeypatch):
    # One worker: Germany finishes, the outbound of the US blocks; after the
    # cancel its return is never requested.
    blocked, release = Event(), Event()

    def transport(*args, **kwargs):
        if args[4].country == "US":
            blocked.set()
            assert release.wait(5)
        return fake_detail_results(*args, **kwargs)

    use_provider(monkeypatch, transport)
    start_comparison(client, path, pair)
    try:
        assert blocked.wait(5)
        assert client.post(f"{comparison_url(path)}/cancel").status_code == 202
    finally:
        release.set()


@pytest.mark.parametrize(
    ("run", "status", "rows", "winner", "pages", "not_requested"),
    [
        (all_markets_answer, "done", {"DE": "priced", "US": "priced"}, "DE", 4, []),
        (
            cancelled_with_a_partial_market,
            "cancelled",
            {"DE": "priced", "US": "failed"},
            "DE",
            0,
            [("US", "ret")],
        ),
        (all_markets_fail, "error", {"DE": "failed", "US": "failed"}, None, 0, []),
    ],
    ids=["done", "cancelled-partial", "error"],
)
def test_the_history_holds_the_end_the_browser_shows(
    run, status, rows, winner, pages, not_requested, monkeypatch, tmp_path
):
    """A cancel keeps the finished rows; without any price the comparison ends
    with an error text. The store closes before the browser shows the end
    (ADR 0009)."""
    client, path, result = searched_client(monkeypatch, cache_dir=tmp_path)

    with held_close(monkeypatch) as closing:
        run(client, path, result["pairs"][0], monkeypatch)
        assert closing.wait(5)
        assert client.get(path).get_json()["comparison"]["status"] == "running"

    comparison = wait_for_comparison(client, path, status)
    assert {row["code"]: row["status"] for row in comparison["markets"]} == rows
    assert comparison["winner"] == winner
    assert bool(comparison["error"]) is (status == "error")
    assert heads(tmp_path) == [status]
    assert count(tmp_path, "market_result") == len(rows)
    assert count(tmp_path, "market_vendor_page") == pages
    unsent = query(
        tmp_path,
        "SELECT market, direction FROM market_leg"
        " WHERE shopping_fetch_state = 'not_requested' ORDER BY market, direction",
    )
    assert unsent == not_requested


# --- Failures ---------------------------------------------------------------------------

MANY_MARKETS = tuple(
    Market(f"{first}{second}", "X") for first in "ABCE" for second in "ABCDEFGHIJ"
)
MANY_CODES = [market.code for market in MANY_MARKETS]


@pytest.mark.parametrize(
    ("failing", "asked"),
    [
        (MANY_CODES[5:], 5 + market_compare.MIN_CONSECUTIVE_FAILURES),
        # Every fifth market, more than the share of failures allowed.
        (MANY_CODES[4::5], market_compare.RATIO_MIN_DONE),
    ],
    ids=["in-a-row", "scattered"],
)
def test_a_throttled_search_stops_and_keeps_the_prices_it_has(
    failing, asked, monkeypatch
):
    """After too many failures no market follows and no vendor page is opened, as
    more requests would only prolong the block."""
    client, path, result = searched_client(monkeypatch, markets=MANY_MARKETS)

    def throttled(*args, **kwargs):
        if args[4].country in failing:
            raise RuntimeError("throttled")
        return fake_detail_results(*args, **kwargs)

    recorder = Recorder(throttled)
    use_provider(monkeypatch, recorder)
    browsers = opened_browsers(monkeypatch)

    start_comparison(client, path, result["pairs"][0])
    comparison = wait_for_comparison(client, path, "done")

    assert comparison["shopping_error"]
    assert len(recorder.calls) == 2 * asked
    assert len(comparison["markets"]) == asked
    ranked = [market["code"] for market in comparison["markets"] if market["ranked"]]
    assert ranked == [code for code in MANY_CODES[:asked] if code not in failing]
    assert browsers == []


# The vendor phase goes on up to this many failures among both pages of all markets.
TOLERATED_PAGES = int(2 * len(MANY_MARKETS) * market_compare.VENDOR_FAILURE_RATIO)


def test_too_many_failing_vendor_pages_end_the_vendor_phase(monkeypatch):
    """Every other market fails, until one page more than tolerated."""
    client, path, result = searched_client(monkeypatch, markets=MANY_MARKETS)

    def book(item, booking):
        if item.market.code in MANY_CODES[::2]:
            return BrowserBooking("failed", error="unusual traffic")
        return booking

    browsers = opened_browsers(monkeypatch, book)
    start_comparison(client, path, result["pairs"][0])
    comparison = wait_for_comparison(client, path, "done")

    [browser] = browsers
    assert len(browser.items) == 2 * TOLERATED_PAGES + 1
    assert comparison["vendor_error"]
    assert len(comparison["markets"]) == len(MANY_MARKETS)
    confirmed = [row["code"] for row in comparison["markets"] if row["confirmed_total"]]
    assert confirmed == MANY_CODES[1:TOLERATED_PAGES:2]


def test_eight_pages_in_a_row_without_an_answer_end_the_vendor_phase(monkeypatch):
    """Google then holds back every page, or the network is gone; the markets
    already priced stay."""
    client, path, result = searched_client(
        monkeypatch, markets=MANY_MARKETS, query={"concurrency": 1}
    )
    clock = VirtualClock()
    pages = []

    def new_page():
        # Both pages of the first market are good.
        page = vendor_page(clock) if len(pages) < 2 else blank_page(clock)
        pages.append(page)
        return page

    def browser(settings, **options):
        return BookingBrowser(
            settings,
            settle=0,
            browser_factory=FakeFactory(FakeBrowser(new_page)),
            pause=clock.pause,
            **options,
        )

    monkeypatch.setattr(booking_browser, "parse_booking_options", one_offer_per_answer)
    monkeypatch.setattr(market_compare, "BookingBrowser", browser)
    start_comparison(client, path, result["pairs"][0])
    comparison = wait_for_comparison(client, path, "done")

    assert len(pages) == 2 + 8
    assert comparison["vendor_error"]
    assert len(comparison["markets"]) == len(MANY_MARKETS)
    confirmed = [row["code"] for row in comparison["markets"] if row["confirmed_total"]]
    assert confirmed == MANY_CODES[:1]


@pytest.mark.parametrize(
    ("broken", "saved"),
    [
        ("before-the-first-market", []),
        ("after-one-page", ["error"]),
        ("result", ["error"]),
    ],
)
def test_a_broken_comparison_ends_as_an_error_and_keeps_what_it_finished(
    broken, saved, monkeypatch, tmp_path
):
    """The browser would wait for ever for an end that does not come. A confirmed
    outbound of an unfinished market reaches the history."""
    client, path, result = searched_client(monkeypatch, cache_dir=tmp_path)
    real_run = market_compare.MarketComparisonJob.run

    class OneFlightOnly(FakeBookingBrowser):
        def price_many(self, items, *, cancel, progress):
            progress(items[0], self.booking())

    def run(self, **kwargs):
        if broken == "after-one-page":
            real_run(self, **kwargs)
        raise RuntimeError("comparison broke")

    def payload(*args, **kwargs):
        raise RuntimeError("comparison broke")

    monkeypatch.setattr(market_compare, "BookingBrowser", OneFlightOnly)
    if broken == "result":
        monkeypatch.setattr(market_compare, "comparison_payload", payload)
    else:
        monkeypatch.setattr(market_compare.MarketComparisonJob, "run", run)
    start_comparison(client, path, result["pairs"][0])
    comparison = wait_for_comparison(client, path, "error")

    assert comparison["error"] == "comparison broke"
    assert comparison["history_save_failed"] is False
    assert heads(tmp_path) == saved
    vendors = query(
        tmp_path,
        "SELECT market, direction, vendor_status FROM market_leg"
        " WHERE vendor_status IS NOT NULL",
    )
    assert vendors == ([("DE", "out", "full")] if saved else [])


def test_an_unusable_cache_refuses_the_start_without_a_request(monkeypatch, tmp_path):
    """The estimate still works, and once the cache is readable a start does too."""
    recorder = Recorder()
    client, path, result = searched_client(
        monkeypatch, provider=recorder, cache_dir=tmp_path
    )
    set_aside(tmp_path, "healthy")
    cache_file(tmp_path).write_bytes(GARBAGE)
    before = len(recorder.calls)
    card = pair_card(result)

    response = client.post(comparison_url(path), json=card)

    assert response.status_code == 500
    assert str(cache_file(tmp_path)) in response.get_json()["error"]
    assert len(recorder.calls) == before
    estimate = client.get(comparison_url(path), query_string=card)
    assert estimate.status_code == 200
    set_aside(tmp_path, "garbage")
    start_comparison(client, path, result["pairs"][0])
    wait_for_comparison(client, path, "done")


def test_a_failing_cache_at_the_end_keeps_the_result_and_flags_it(
    monkeypatch, tmp_path, caplog
):
    client, path, result = searched_client(monkeypatch, cache_dir=tmp_path)
    failing_write(monkeypatch, "put_market_comparison")
    failing_close(monkeypatch)

    with caplog.at_level(logging.ERROR):
        start_comparison(client, path, result["pairs"][0])
        comparison = wait_for_comparison(client, path, "done")

    assert len(comparison["markets"]) == 2
    assert comparison["history_save_failed"] is True
    assert WRITE_FAILURE in caplog.text
    assert heads(tmp_path) == []
