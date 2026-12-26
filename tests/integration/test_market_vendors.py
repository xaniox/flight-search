"""The vendors of a market and the round-trip ticket of the market comparison
(docs/behaviour.md, Market comparison; ADR 0015)."""

from __future__ import annotations

from dataclasses import replace
from threading import Event

import pytest
from fake_flights import use_provider
from fake_markets import (
    MARKET_DE,
    NO_PRICE,
    FakeBookingBrowser,
    answered_booking_pages,
    asked_pages,
    booked,
    comparison_url,
    google,
    offer,
    opened_browsers,
    pair_card,
    searched_client,
)
from google_rows import CLICK_URL, booking_answer, booking_row
from web_client import start_comparison, wait_for_comparison

from flight_search import fli_api, market_compare
from flight_search.booking_browser import PagesUnanswered
from flight_search.markets import Market

# --- The vendors of a price --------------------------------------------------


def form(token: str) -> list[list[str]]:
    """The fields of the form behind a vendor's button."""
    return [["u", token], ["v", "1"]]


def test_a_price_names_every_vendor_that_sells_for_it_euro_first(monkeypatch):
    """The user picks among all of them, each once although its page loaded
    twice. A vendor without an original amount charges euros and comes first,
    then the name decides."""
    britain = Market("GB", "United Kingdom")
    client, path, result = searched_client(monkeypatch, markets=(MARKET_DE, britain))
    home = result["pairs"][0]["outbound"]["legs"][0]["origin"]

    def row(name, price, original=None, **fields):
        click = [CLICK_URL, form(f"token-{name}")]
        return booking_row(
            name.upper(), name, price, original=original, click=click, **fields
        )

    def answer(item):
        if len(item.options) == 2:
            return booking_answer()
        if item.market.code == "DE":
            return booking_answer(row("Kiwi", 150.0))
        if item.options[0].origin != home:
            return booking_answer(row("Opodo", 60.0, ("GBP", 51.5)))
        return booking_answer(
            row("Opodo", 100.0, ("GBP", 86)),
            row("Lufthansa", 100.0, direct=True),
            row("Kiwi", 120.0, ("GBP", 103)),
            row("Expedia", 100.0, ("GBP", 86)),
            row("Aegean", 100.0, direct=True),
        )

    answered_booking_pages(monkeypatch, answer)
    response = client.post(
        comparison_url(path), json={**pair_card(result), "thorough": True}
    )
    assert response.status_code == 202, response.get_json()
    comparison = wait_for_comparison(client, path, "done")

    [cheapest, _] = comparison["markets"]
    assert cheapest["code"] == "GB"

    def shown(vendor, amount=None):
        return {
            "vendor": vendor,
            "original": amount and {"amount": amount, "currency": "GBP"},
            "click": {"url": CLICK_URL, "fields": form(f"token-{vendor}")},
        }

    outbound, inbound = (cheapest[leg]["confirmed"] for leg in ("outbound", "return"))
    assert (outbound["price"], outbound["currency"]) == (100.0, "EUR")
    assert outbound["offers"] == [
        shown("Aegean"),
        shown("Lufthansa"),
        shown("Expedia", 86.0),
        shown("Opodo", 86.0),
    ]
    assert (inbound["price"], inbound["currency"]) == (60.0, "EUR")
    assert inbound["offers"] == [shown("Opodo", 51.5)]


# --- The finished result -----------------------------------------------------


def finished_comparison(monkeypatch, fares, round_trips=None, converted=(), unsold=()):
    """The result for the markets of ``fares``, whose vendors sell each flight for
    that price and both in one ticket for the one in ``round_trips``. A market
    with None does not answer; one in ``converted`` charges pounds; one in
    ``unsold`` has the price from the search alone."""
    client, path, result = searched_client(monkeypatch, markets=tuple(fares))
    flights = {market.code: price for market, price in fares.items()}
    click = fli_api.VendorClick(url=CLICK_URL, fields=(("u", "token"),))
    pounds = fli_api.Money(amount=70.0, currency="GBP")

    def answer(market, options):
        if flights[market] is None:
            raise RuntimeError("market unavailable")
        if market in unsold:
            return [replace(option, price=flights[market]) for option in options]
        return options

    def sold(item, prices):
        code = item.market.code
        if code not in prices or code in unsold:
            return NO_PRICE
        original = pounds if code in converted else None
        return booked(offer(price=prices[code], original=original, click=click))

    use_provider(monkeypatch, google(answer))
    opened_browsers(
        monkeypatch,
        lambda item, booking: sold(item, flights),
        lambda item: sold(item, round_trips or {}),
    )
    start_comparison(client, path, result["pairs"][0])
    return wait_for_comparison(client, path, "done")


def carries_forms(market) -> bool:
    """Whether every vendor of the market can be opened, for both flights and the
    round-trip ticket; otherwise all are only named."""
    tickets = ("outbound", "return", "roundtrip")
    legs = [market[ticket]["confirmed"] for ticket in tickets]
    clicks = [shown["click"] for leg in legs if leg for shown in leg["offers"]]
    assert all(clicks) or not any(clicks), market["code"]
    return any(clicks)


def test_the_better_ticket_ranks_a_market_and_only_cheaper_ones_open_vendors(
    monkeypatch,
):
    """A round-trip ticket counts only where it is lower than separate tickets. At
    the same total, vendors that charge euros come first, then the name decides.
    A form is about 6 KB per vendor, so only the own and the cheaper markets carry
    theirs. A market without vendor prices is not fully checked, also at the own
    total."""
    fares = {
        Market("BE", "Belgium"): 80.0,
        Market("DE", "Germany"): 100.0,
        Market("ES", "Spain"): 85.0,
        Market("FR", "France"): 90.0,
        Market("GB", "United Kingdom"): 80.0,
        Market("HR", "Croatia"): 80.0,
        Market("IT", "Italy"): 82.0,
        Market("PT", "Portugal"): 85.0,
        Market("US", "United States"): 110.0,
    }
    # France sells it for the price of separate tickets.
    round_trips = {"DE": 170.0, "FR": 180.0, "IT": 140.0}

    comparison = finished_comparison(
        monkeypatch, fares, round_trips, converted={"BE"}, unsold={"PT"}
    )

    assert [
        (
            *(row["code"], row["best_total"], row["one_ticket"]),
            *(row["section"], carries_forms(row)),
        )
        for row in comparison["markets"]
    ] == [
        ("IT", 140.0, True, "cheaper", True),
        ("HR", 160.0, False, "cheaper", True),
        ("GB", 160.0, False, "cheaper", True),
        ("BE", 160.0, False, "cheaper", True),
        ("DE", 170.0, True, "own", True),
        ("ES", 170.0, False, "same", False),
        ("PT", 170.0, False, "unchecked", False),
        ("FR", 180.0, False, "more", False),
        ("US", 220.0, False, "more", False),
    ]
    assert comparison["winner"] == "IT"


def test_without_an_own_price_only_the_cheapest_markets_open_vendors(monkeypatch):
    prices = {"DE": None, "CH": 90.0, "GB": 70.0, "PT": None, "US": 70.0}
    fares = {Market(code, code): price for code, price in prices.items()}

    comparison = finished_comparison(monkeypatch, fares)

    assert [
        (row["code"], row["best_total"], row["section"], carries_forms(row))
        for row in comparison["markets"]
    ] == [
        ("GB", 140.0, "cheaper", True),
        ("US", 140.0, "cheaper", True),
        ("CH", 180.0, "more", False),
        ("DE", None, "own", False),
        ("PT", None, "unchecked", False),
    ]
    assert comparison["winner"] == "GB"


# --- The round-trip ticket ---------------------------------------------------


TWELVE = tuple(f"M{number:02}" for number in range(12))


@pytest.mark.parametrize(
    ("own", "expected"),
    [
        (200.0, {"DE", *TWELVE[:10]}),
        (None, {*TWELVE[:10]}),
        (105.0, {"DE", *TWELVE[:5]}),
        (90.0, {"DE"}),
    ],
    ids=["own-dearest", "own-without-a-price", "own-in-between", "own-cheapest"],
)
def test_the_own_market_and_at_most_ten_cheaper_ones_get_a_round_trip_price(
    own, expected, monkeypatch
):
    """Each one is a page more at Google (ADR 0005)."""
    prices = {code: 100.0 + place for place, code in enumerate(TWELVE)}
    if own is not None:
        prices["DE"] = own
    # The dearest first: not the place in the list decides, but the price.
    markets = tuple(Market(code, code) for code in ("DE", *reversed(TWELVE)))
    client, path, result = searched_client(monkeypatch, markets=markets)

    def answer(market, options):
        if market not in prices:
            raise RuntimeError("market unavailable")
        return options

    use_provider(monkeypatch, google(answer))
    browsers = opened_browsers(
        monkeypatch,
        lambda item, booking: booked(offer(price=prices[item.market.code])),
    )

    start_comparison(client, path, result["pairs"][0])
    wait_for_comparison(client, path, "done")

    asked = [i.market.code for i in asked_pages(browsers) if len(i.options) == 2]
    assert sorted(asked) == sorted(expected)


@pytest.mark.parametrize("end", ["cancelled", "done"], ids=["cancel", "no-answers"])
def test_round_trips_that_end_early_keep_every_price_found(end, monkeypatch):
    """The user cancels, or Google answers no page any more. The dialog shows how
    many round trips are checked."""
    client, path, result = searched_client(monkeypatch)
    first_priced, release = Event(), Event()
    unanswered = PagesUnanswered("8 booking pages in a row got no vendor list")
    asked = []

    class EndsEarly(FakeBookingBrowser):
        def price_many(self, items, *, cancel, progress):
            if len(items[0].options) == 1:
                for item in items:
                    price = {"DE": 80.0, "US": 70.0}[item.market.code]
                    progress(item, booked(offer(price=price)))
                return
            asked.extend(item.market.code for item in items)
            progress(items[0], booked(offer(price=100.0)))
            first_priced.set()
            assert release.wait(5)
            if end == "done":
                raise unanswered

    monkeypatch.setattr(market_compare, "BookingBrowser", EndsEarly)
    start_comparison(client, path, result["pairs"][0])
    try:
        assert first_priced.wait(5)
        running = client.get(path).get_json()["comparison"]
        if end == "cancelled":
            assert client.post(f"{comparison_url(path)}/cancel").status_code == 202
    finally:
        release.set()
    comparison = wait_for_comparison(client, path, end)

    assert running["phase"] == "roundtrip"
    assert running["roundtrips"] == {"done": 1, "total": 2}
    assert comparison["vendor_error"] == (str(unanswered) if end == "done" else None)
    totals = {row["code"]: row["best_total"] for row in comparison["markets"]}
    assert totals == {"DE": 160.0, "US": 140.0, asked[0]: 100.0}
