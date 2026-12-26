"""The vendors of a market and the round-trip ticket of the market comparison
(docs/behaviour.md, Market comparison; ADR 0015)."""

from __future__ import annotations

from fake_flights import use_provider
from fake_markets import (
    MARKET_DE,
    answered_booking_pages,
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

from flight_search import fli_api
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
        if item.market.code == "DE":
            return booking_answer(row("Kiwi", 150.0))
        if item.option.origin != home:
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


def finished_comparison(monkeypatch, markets, flights):
    """The result for ``markets``, whose vendors sell each flight for the price in
    ``flights``; a market without one does not answer."""
    client, path, result = searched_client(monkeypatch, markets=markets)
    click = fli_api.VendorClick(url=CLICK_URL, fields=(("u", "token"),))

    def answer(market, options):
        if market not in flights:
            raise RuntimeError("market unavailable")
        return options

    def book(item, booking):
        return booked(offer(price=flights[item.market.code], click=click))

    use_provider(monkeypatch, google(answer))
    opened_browsers(monkeypatch, book)
    start_comparison(client, path, result["pairs"][0])
    return wait_for_comparison(client, path, "done")


def carries_forms(market) -> bool:
    """Whether every vendor of the market can be opened; otherwise all are only
    named."""
    legs = [market[leg]["confirmed"] for leg in ("outbound", "return")]
    clicks = [shown["click"] for leg in legs if leg for shown in leg["offers"]]
    assert all(clicks) or not any(clicks), market["code"]
    return any(clicks)


def test_the_result_ranks_the_markets_and_opens_vendors_up_to_the_own_price(
    monkeypatch,
):
    """A form is about 6 KB per vendor, so only the own and the cheaper markets
    carry theirs."""
    flights = {"DE": 85.0, "ES": 85.0, "FR": 90.0, "IT": 75.0}
    markets = tuple(Market(code, code) for code in flights)

    comparison = finished_comparison(monkeypatch, markets, flights)

    assert [
        (row["code"], row["ranking_total"], carries_forms(row))
        for row in comparison["markets"]
    ] == [
        ("IT", 150.0, True),
        ("DE", 170.0, True),
        ("ES", 170.0, False),
        ("FR", 180.0, False),
    ]
    assert comparison["winner"] == "IT"


def test_without_an_own_price_the_cheapest_markets_open_their_vendors(monkeypatch):
    flights = {"CH": 90.0, "GB": 70.0, "US": 70.0}
    markets = tuple(Market(code, code) for code in ("DE", *flights))

    comparison = finished_comparison(monkeypatch, markets, flights)

    assert [
        (row["code"], row["ranking_total"], carries_forms(row))
        for row in comparison["markets"]
    ] == [
        ("GB", 140.0, True),
        ("US", 140.0, True),
        ("CH", 180.0, False),
        ("DE", None, False),
    ]
    assert comparison["winner"] == "GB"
