"""How the vendor prices of a booking page are read: which offer counts, when a
page is loaded again, at which pace the pages open, and what every load leaves
for the history.

A unit test, because the tests may start no Chrome (it would load Google), and
because the reload rule, the pace and the choice of the vendor have many cases
(ADR 0015).
"""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise
from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest
from fake_markets import (
    BOOKING_RESULTS,
    GOOGLE,
    FakeBrowser,
    FakeFactory,
    FakePage,
    FakeResponse,
    VirtualClock,
    blank_page,
    failing_page,
    make_item,
    offer,
    one_offer_per_answer,
    option,
    unanswered_page,
    vendor_page,
)
from market_records import RETURN_DAY

from flight_search import booking_browser, links
from flight_search.booking_browser import (
    BookingBrowser,
    BookingBrowserUnavailable,
    BookingItem,
)
from flight_search.config import SearchSettings
from flight_search.markets import Market

FULL = (offer("Opodo", 134.0), offer("Kiwi", 120.0), offer("eDreams", 150.0))
# As long as a full list, but without a vendor beside the airline.
DIRECT = tuple(offer("TAP", price, direct=True) for price in (143.0, 163.0, 183.0))
SPARSE = (offer("Opodo", 100.0),)


@pytest.mark.parametrize(
    ("loads", "options", "outcomes", "chosen", "status", "error"),
    [
        ([FULL], {}, ["parsed"], (1, 1), "full", None),
        (
            [(offer("TAP", 90.0, direct=True), *FULL)],
            {},
            ["parsed"],
            (1, 0),
            "full",
            None,
        ),
        (
            [(offer("Gotogate", 90.0, "USD"), *FULL)],
            {},
            ["parsed"],
            (1, 2),
            "full",
            None,
        ),
        ([DIRECT, SPARSE], {}, ["parsed", "parsed"], (2, 0), "full", None),
        (
            [SPARSE, (offer("Kiwi", 120.0), offer("Trip.com", 100.0))],
            {},
            ["parsed", "parsed"],
            (1, 0),
            "full",
            None,
        ),
        ([(), SPARSE], {}, ["parsed", "parsed"], (2, 0), "full", None),
        ([None, SPARSE], {}, ["no_response", "parsed"], (2, 0), "full", None),
        (
            [SPARSE, RuntimeError("bot check")],
            {},
            ["parsed", "failed"],
            (1, 0),
            "full",
            None,
        ),
        ([(), ()], {}, ["parsed", "parsed"], None, "partial", None),
        (
            [RuntimeError("bot check")] * 2,
            {},
            ["failed", "failed"],
            None,
            "failed",
            "RuntimeError: bot check",
        ),
        (
            [FULL, (offer("Cheap", 50.0),)],
            {"thorough": True},
            ["parsed", "parsed"],
            (2, 0),
            "full",
            None,
        ),
    ],
    ids=[
        "full-list",
        "cheap-airline-beside-vendors",
        "cheaper-in-a-foreign-currency",
        "airline-only-then-vendors",
        "sparse-then-dearer-and-equal",
        "empty-then-vendors",
        "no-response-then-vendors",
        "second-load-fails",
        "twice-empty",
        "twice-failed",
        "thorough-reloads-a-full-list",
    ],
)
def test_a_thin_page_is_loaded_once_more_and_the_cheapest_offer_of_all_loads_wins(
    monkeypatch, loads, options, outcomes, chosen, status, error
):
    """The reload rule and vendor choice of ADR 0015; ADR 0017 keeps every load."""
    monkeypatch.setattr(
        booking_browser,
        "parse_booking_options",
        lambda body: body["offers"] if body else (),
    )
    remaining = iter(loads)

    async def loader(page, item, timeout):
        load = next(remaining)
        if isinstance(load, Exception):
            raise load
        return None if load is None else {"offers": load}

    browser = FakeBrowser()
    [booking] = BookingBrowser(
        SearchSettings(currency="EUR"),
        loader=loader,
        browser_factory=FakeFactory(browser),
        pause=VirtualClock().pause,
        **options,
    ).price_many([make_item()], cancel=Event(), progress=lambda item, booking: None)

    assert [context.closed for context in browser.contexts] == [True] * len(loads)
    assert (booking.status, booking.error) == (status, error)
    assert [
        (page.page_no, page.outcome, page.offers, page.error) for page in booking.pages
    ] == [
        (
            number,
            outcome,
            load if outcome == "parsed" else (),
            f"RuntimeError: {load}" if outcome == "failed" else None,
        )
        for number, (outcome, load) in enumerate(
            zip(outcomes, loads, strict=True), start=1
        )
    ]
    assert booking.chosen == chosen
    if chosen is None:
        assert booking.price is None
    else:
        page_no, position = chosen
        picked = booking.pages[page_no - 1].offers[position]
        assert (booking.price, booking.currency) == (picked.price, "EUR")


def test_each_market_is_reported_with_its_own_price(monkeypatch):
    prices = {"DE": 134.0, "GB": 120.0}
    monkeypatch.setattr(
        booking_browser,
        "parse_booking_options",
        lambda code: [offer(price=prices[code])],
    )
    reported = []

    async def loader(page, item, timeout):
        return item.market.code

    BookingBrowser(
        SearchSettings(),
        loader=loader,
        browser_factory=FakeFactory(FakeBrowser()),
        pause=VirtualClock().pause,
    ).price_many(
        [make_item(code) for code in prices],
        cancel=Event(),
        progress=lambda item, booking: reported.append(
            (item.market.code, booking.price)
        ),
    )

    assert sorted(reported) == sorted(prices.items())


def test_cancel_stops_queued_pages(monkeypatch):
    monkeypatch.setattr(
        booking_browser,
        "parse_booking_options",
        lambda body: [
            offer("Opodo", 134.0),
            offer("Kiwi", 140.0),
            offer("eDreams", 150.0),
        ],
    )
    cancel = Event()
    calls = []
    progress = []

    async def loader(page, item, timeout):
        calls.append(1)
        cancel.set()
        return "body"

    BookingBrowser(
        SearchSettings(),
        concurrency=1,
        loader=loader,
        browser_factory=FakeFactory(FakeBrowser()),
        pause=VirtualClock().pause,
    ).price_many(
        [make_item("DE"), make_item("GB")],
        cancel=cancel,
        progress=lambda item, booking: progress.append(booking),
    )

    assert len(calls) == 1
    assert len(progress) == 1


def test_broken_browser_factory_raises_install_hint():
    def factory():
        raise RuntimeError("no chrome")

    with pytest.raises(BookingBrowserUnavailable) as error:
        BookingBrowser(SearchSettings(), browser_factory=factory).price_many(
            [make_item()], cancel=Event(), progress=lambda item, booking: None
        )
    assert "playwright install chromium" in str(error.value)


@pytest.mark.parametrize(
    ("answer", "vendors", "status", "error"),
    [
        (
            {
                "responses": [
                    FakeResponse(f"{BOOKING_RESULTS}?x=1", "Opodo"),
                    FakeResponse(f"{GOOGLE}/GetOtherResults", "Foreign"),
                    FakeResponse(f"{BOOKING_RESULTS}?x=2", "Kiwi"),
                ]
            },
            ["Opodo", "Kiwi"],
            "full",
            None,
        ),
        (
            {"error": RuntimeError("bot check")},
            [],
            "failed",
            "no booking response",
        ),
    ],
    ids=["two-responses", "blocked-page"],
)
def test_the_booking_page_of_the_market_is_opened_and_all_its_responses_are_read(
    monkeypatch, answer, vendors, status, error
):
    """The page load itself, without a loader of the test's own (ADR 0015)."""
    monkeypatch.setattr(booking_browser, "parse_booking_options", one_offer_per_answer)
    clock = VirtualClock()
    fake_page = FakePage(clock, **answer)

    [booking] = BookingBrowser(
        SearchSettings(currency="EUR", language="en-GB"),
        reloads=0,
        settle=0,
        browser_factory=FakeFactory(FakeBrowser(lambda: fake_page)),
        pause=clock.pause,
    ).price_many([make_item("GB")], cancel=Event(), progress=lambda item, booking: None)

    assert (booking.status, booking.error) == (status, error)
    [observed] = booking.pages
    assert [one.vendor for one in observed.offers] == vendors
    [url] = fake_page.opened
    asked = parse_qs(urlsplit(url).query)
    assert "tfs" in asked
    assert (asked["gl"], asked["curr"], asked["hl"]) == (["GB"], ["EUR"], ["en-GB"])


def test_two_flights_of_one_ticket_open_one_page_for_the_round_trip(monkeypatch):
    """Two pages would give the prices of two separate tickets."""
    monkeypatch.setattr(booking_browser, "parse_booking_options", one_offer_per_answer)
    clock = VirtualClock()
    opened = []

    def new_page():
        opened.append(vendor_page(clock))
        return opened[-1]

    settings = SearchSettings(currency="EUR", language="en-GB")
    outbound = option(number="100")
    inbound = option(RETURN_DAY, origin="LIS", destination="FRA", number="101")
    ticket = BookingItem(Market("GB", "United Kingdom"), (outbound, inbound))
    reported = []

    BookingBrowser(
        settings,
        settle=0,
        browser_factory=FakeFactory(FakeBrowser(new_page)),
        pause=clock.pause,
    ).price_many(
        [ticket],
        cancel=Event(),
        progress=lambda item, booking: reported.append((item, booking.status)),
    )

    assert reported == [(ticket, "full")]
    [page] = opened
    in_britain = replace(settings, country="GB")
    assert page.opened == [links.itinerary_url(outbound, inbound, in_britain)]


# --- The pace of the pages ----------------------------------------------------

# The random pause between two page starts, in seconds.
SHORTEST, LONGEST = 0.5, 5.0
# A loaded page without a request for the vendors counts as blank after this.
BLANK_AFTER = 3.0
# A page that gets no answer is given up after this.
TIMEOUT = 20.0
# How late a page may notice its load or its answer, and the noise of adding up.
POLLING, NOISE = 0.2, 1e-6


def price_pages(monkeypatch, clock, pages, codes, **options):
    """Prices one flight in each market of ``codes``; ``pages`` are the loads in
    the order they open. Gives the browser and what was reported, in order."""
    monkeypatch.setattr(booking_browser, "parse_booking_options", one_offer_per_answer)
    remaining = iter(pages)
    browser = FakeBrowser(lambda: next(remaining))
    reported = []
    BookingBrowser(
        SearchSettings(currency="EUR"),
        settle=0,
        browser_factory=FakeFactory(browser),
        pause=clock.pause,
        **options,
    ).price_many(
        [make_item(code) for code in codes],
        cancel=Event(),
        progress=lambda item, booking: reported.append((item.market.code, booking)),
    )
    return browser, reported


def markets(number: int) -> list[str]:
    return [f"M{index}" for index in range(number)]


def test_pages_open_one_after_the_other_at_random_intervals(monkeypatch):
    """Also with free workers no two pages open together, or Google answers with
    blank pages."""
    clock = VirtualClock()
    pages = [vendor_page(clock, response_after=1.0) for _ in range(100)]

    price_pages(monkeypatch, clock, pages, markets(100), concurrency=8)

    starts = sorted(page.opened_at for page in pages)
    gaps = [later - earlier for earlier, later in pairwise(starts)]
    assert min(gaps) >= SHORTEST - NOISE
    assert max(gaps) <= LONGEST + NOISE
    # A hundred draws reach both ends of the range.
    assert min(gaps) < 1.0
    assert max(gaps) > 4.5


@pytest.mark.parametrize(
    ("first", "options", "order", "outcomes"),
    [
        (blank_page, {}, ["DE", "GB", "FR", "DE"], ["no_response", "parsed"]),
        (
            lambda clock: vendor_page(clock, "Opodo"),
            {},
            ["DE", "GB", "FR", "DE"],
            ["parsed", "parsed"],
        ),
        (
            vendor_page,
            {"thorough": True},
            ["DE", "GB", "FR", "DE", "GB", "FR"],
            ["parsed", "parsed"],
        ),
    ],
    ids=["blank", "thin", "thorough"],
)
def test_a_second_load_waits_until_every_flight_had_its_first(
    monkeypatch, first, options, order, outcomes
):
    """Reloading at once would ask Google again while it still holds back."""
    clock = VirtualClock()
    pages = [first(clock), *(vendor_page(clock) for _ in order[1:])]

    _, reported = price_pages(
        monkeypatch, clock, pages, ["DE", "GB", "FR"], concurrency=1, **options
    )

    assert [page.market for page in pages] == order
    # Each flight is reported once, with all its loads.
    assert sorted(code for code, _ in reported) == ["DE", "FR", "GB"]
    booking = dict(reported)["DE"]
    assert booking.status == "full"
    assert [page.outcome for page in booking.pages] == outcomes


@pytest.mark.parametrize(
    ("silent_page", "given_up_after"),
    [(blank_page, BLANK_AFTER), (failing_page, 0.0), (unanswered_page, TIMEOUT)],
)
def test_pages_without_an_answer_slow_the_starts_down_until_a_page_is_good(
    monkeypatch, silent_page, given_up_after
):
    """10 s after the first such page, doubled for each further one up to 80 s."""
    clock = VirtualClock()
    brakes = [10, 20, 40, 80, 80, 80, 80, None, 10, None]
    pages = [vendor_page(clock) if b is None else silent_page(clock) for b in brakes]

    browser, _ = price_pages(
        monkeypatch,
        clock,
        pages,
        markets(len(pages)),
        concurrency=1,
        reloads=0,
        timeout=TIMEOUT,
    )

    gaps = [later.opened_at - page.opened_at for page, later in pairwise(pages)]
    for number, gap in enumerate(gaps):
        brake = brakes[number]
        waited = 0.0 if brake is None else given_up_after + brake
        assert waited - NOISE <= gap <= waited + LONGEST + POLLING, (number, gaps)
    assert all(context.closed for context in browser.contexts)


def test_blank_pages_that_were_open_together_slow_down_only_once(monkeypatch):
    """They say the same about Google; only a page started after the pause tells
    whether it was too short."""
    clock = VirtualClock()
    loaded = 3 * LONGEST
    pages = [blank_page(clock, load_at=loaded) for _ in range(3)]
    pages.append(vendor_page(clock))

    price_pages(
        monkeypatch, clock, pages, markets(4), concurrency=3, reloads=0, timeout=60
    )

    resumed = loaded + BLANK_AFTER + 10
    assert resumed - NOISE <= pages[-1].opened_at <= resumed + LONGEST + POLLING


def test_a_slow_page_that_asks_for_its_vendors_is_not_blank(monkeypatch):
    """The 3 s run from the load, not from the start, and end with the request,
    not with its answer."""
    clock = VirtualClock()
    slow = vendor_page(clock, load_at=10.0, request_after=2.0, response_after=4.0)
    following = vendor_page(clock)

    _, reported = price_pages(
        monkeypatch, clock, [slow, following], ["DE", "GB"], concurrency=1, reloads=0
    )

    assert [(code, booking.status) for code, booking in reported] == [
        ("DE", "full"),
        ("GB", "full"),
    ]
    answered = 10.0 + 2.0 + 4.0
    assert following.opened_at <= answered + LONGEST + POLLING


def test_a_page_whose_window_cannot_be_placed_is_priced_in_a_normal_one(monkeypatch):
    """The prices matter more than the place; ``FakeBrowser`` places no window."""
    clock = VirtualClock()

    _, reported = price_pages(monkeypatch, clock, [vendor_page(clock)], ["DE"])

    assert [(code, booking.status) for code, booking in reported] == [("DE", "full")]
