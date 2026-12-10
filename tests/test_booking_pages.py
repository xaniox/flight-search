"""Every load of a booking page is observed, with all its offers (market history).

The fakes of ``test_booking_browser`` stand in for Chrome; the parser is
replaced by a table from body to offers.
"""

from __future__ import annotations

from datetime import datetime
from threading import Event

import pytest
from test_booking_browser import (
    FakeBrowser,
    FakeFactory,
    SecondContextFails,
    make_item,
    offer,
)

from flight_search import booking_browser
from flight_search.booking_browser import BookingBrowser, BookingPageObservation
from flight_search.config import SearchSettings

OFFERS = {
    "full": (offer("Opodo", 134.0), offer("Kiwi", 120.0), offer("eDreams", 150.0)),
    "direct": (offer("TAP", 143.0, direct=True),),
    "ota": (offer("Opodo", 134.0),),
    "empty": (),
    "sparse": (offer("Opodo", 100.0),),
}
SECOND_CONTEXT_FAILED = "RuntimeError: second context failed"


@pytest.mark.parametrize(
    ("bodies", "browser", "pages", "chosen", "status"),
    [
        (["full"], FakeBrowser, [(1, "parsed", "full", None)], (1, 1), "full"),
        (
            ["direct", "ota"],
            FakeBrowser,
            [(1, "parsed", "direct", None), (2, "parsed", "ota", None)],
            (2, 0),
            "full",
        ),
        (
            ["empty", "ota"],
            FakeBrowser,
            [(1, "parsed", "empty", None), (2, "parsed", "ota", None)],
            (2, 0),
            "full",
        ),
        (
            ["sparse"],
            SecondContextFails,
            [
                (1, "parsed", "sparse", None),
                (2, "failed", "empty", SECOND_CONTEXT_FAILED),
            ],
            (1, 0),
            "full",
        ),
        (
            [None, "ota"],
            FakeBrowser,
            [(1, "no_response", "empty", None), (2, "parsed", "ota", None)],
            (2, 0),
            "full",
        ),
        (
            ["sparse", "sparse"],
            FakeBrowser,
            [(1, "parsed", "sparse", None), (2, "parsed", "sparse", None)],
            (1, 0),
            "full",
        ),
        (
            ["empty", "empty"],
            FakeBrowser,
            [(1, "parsed", "empty", None), (2, "parsed", "empty", None)],
            None,
            "partial",
        ),
    ],
    ids=[
        "one-page",
        "two-pages",
        "empty-page",
        "failed-second-attempt",
        "no-response",
        "duplicate-offer",
        "no-offer",
    ],
)
def test_each_load_is_one_page_observation_and_the_chosen_offer_has_its_position(
    monkeypatch, bodies, browser, pages, chosen, status
):
    monkeypatch.setattr(
        booking_browser,
        "parse_booking_options",
        lambda body: list(OFFERS[body]) if body else [],
    )
    loads = iter(bodies)

    async def loader(page, item, timeout):
        return next(loads)

    [booking] = BookingBrowser(
        SearchSettings(currency="EUR"),
        reloads=1,
        loader=loader,
        browser_factory=FakeFactory(browser()),
    ).price_many([make_item()], cancel=Event(), progress=lambda item, booking: None)

    assert booking.status == status
    assert all(isinstance(page, BookingPageObservation) for page in booking.pages)
    assert [
        (page.page_no, page.outcome, page.offers, page.error) for page in booking.pages
    ] == [
        (number, outcome, OFFERS[body], error) for number, outcome, body, error in pages
    ]
    assert all(isinstance(page.finished_at, datetime) for page in booking.pages)
    assert booking.chosen == chosen
    if chosen is not None:
        page_no, position = chosen
        picked = booking.pages[page_no - 1].offers[position]
        assert (picked.vendor, picked.price) == (booking.vendor, booking.price)
