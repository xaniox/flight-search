"""Market comparison core: physical matching, fetching and vendor ranking."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from threading import Barrier, Event

import pytest
from airport_factory import airport
from fake_flights import flight_leg, flight_option

from flight_search import links
from flight_search.airports import CityGroup
from flight_search.booking_browser import BrowserBooking
from flight_search.candidates import Candidate
from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.dates import DatePair
from flight_search.market_compare import (
    ComparisonTarget,
    ConfirmedLeg,
    MarketComparisonJob,
    MarketLeg,
    MarketResult,
    UnknownTarget,
    best_matching_result,
    compare_market,
    comparison_payload,
    departure_hour_restriction,
    fetch_market_leg,
    market_payload,
    matches_physical,
    plan_market_comparison,
    resolve_target,
    winner_code,
)
from flight_search.markets import Market
from flight_search.oneway import OnewayCity, OnewayFlight, OnewayResult
from flight_search.search import SearchRequest, SearchResult, SearchStats
from flight_search.web_results import (
    _option_id,
    confirmed_pairs,
    project_outbound_choices,
)
from flight_search.windows import DepartureWindow, HourBounds, ReturnWindow

DAY = date(2027, 3, 25)
RETURN_DAY = DAY + timedelta(days=2)
SETTINGS = SearchSettings(currency="EUR", country="DE", language="de-DE")
MARKET_DE = Market("DE", "Germany")
MARKET_US = Market("US", "United States")
LISBON = CityGroup("LIS", "Lisbon", "PT", (airport("LIS", "PT"),))


def option(
    *,
    origin="FRA",
    destination="LIS",
    hour=18,
    airline=("LH", "Lufthansa"),
    number="100",
    operating=("LH", "Lufthansa"),
    price=100.0,
    currency="EUR",
) -> FlightOption:
    leg = flight_leg(
        origin,
        destination,
        datetime(2027, 3, 25, hour, 0),
        airline=airline,
        number=number,
        operating=operating,
    )
    return replace(flight_option([leg], price=price), currency=currency)


def target(one: FlightOption | None = None) -> ComparisonTarget:
    one = one or option()
    return ComparisonTarget(
        kind="oneway",
        id="row",
        label="FRA → LIS",
        currency=one.currency,
        outbound=one,
        return_option=None,
        outbound_date=DAY,
        return_date=None,
        outbound_id="out",
        return_id=None,
        adults=SETTINGS.adults,
        search_adults=SETTINGS.adults,
    )


def test_best_match_keeps_cheapest_physical_option():
    match = best_matching_result(
        option(),
        [option(price=120.0), option(price=80.0)],
    )
    assert match.status == "priced"
    assert match.option is not None
    assert match.option.price == 80.0


def test_departure_restriction_uses_first_leg_hour():
    assert departure_hour_restriction(option(hour=18)) == HourBounds(
        earliest_departure=18, latest_departure=18
    )


def test_fetch_market_leg_uses_market_country_currency_and_adults():
    seen = []

    def transport(origins, destinations, travel_date, restrictions, settings):
        seen.append((origins, destinations, restrictions, settings))
        return [option()]

    leg = fetch_market_leg(
        option(),
        DAY,
        MARKET_US,
        replace(SETTINGS, adults=3),
        transport=transport,
    )
    assert leg.status == "priced"
    assert seen[0][3].country == "US"
    assert seen[0][3].currency == "EUR"
    assert seen[0][3].adults == 3
    assert seen[0][2].earliest_departure == 18


def test_fetch_market_leg_reports_not_seen_and_currency_mismatch():
    assert (
        fetch_market_leg(
            option(), DAY, MARKET_DE, SETTINGS, transport=lambda *args: []
        ).status
        == "not_seen"
    )
    mismatch = fetch_market_leg(
        option(),
        DAY,
        MARKET_DE,
        SETTINGS,
        transport=lambda *args: [option(currency="USD")],
    )
    assert mismatch.status == "currency_mismatch"


def test_compare_market_sums_a_pair():
    outbound = option(origin="FRA", destination="LIS")
    inbound = option(origin="LIS", destination="FRA", number="101")
    pair_target = replace(
        target(outbound),
        kind="pair",
        return_option=inbound,
        return_date=DAY,
        return_id="ret",
    )

    def transport(origins, destinations, travel_date, restrictions, settings):
        return [outbound if origins == ["FRA"] else inbound]

    result = compare_market(pair_target, MARKET_DE, SETTINGS, transport=transport)
    assert result.status == "priced"
    assert result.total == 200.0


def test_compare_market_stops_before_the_return_leg_after_cancel():
    outbound = option(origin="FRA", destination="LIS")
    inbound = option(origin="LIS", destination="FRA", number="101")
    pair_target = replace(
        target(outbound),
        kind="pair",
        return_option=inbound,
        return_date=DAY,
        return_id="ret",
    )
    cancel = Event()
    calls = []

    def transport(*args):
        calls.append(args[1])
        cancel.set()
        return [outbound]

    result = compare_market(
        pair_target, MARKET_DE, SETTINGS, transport=transport, cancel=cancel
    )

    assert len(calls) == 1
    assert result.return_leg is not None
    assert result.return_leg.status == "failed"
    assert result.status == "failed"


def test_plan_doubles_vendor_pages_in_thorough_mode():
    plan = plan_market_comparison(
        target(), markets=(MARKET_DE, MARKET_US), thorough=True
    )
    assert plan.requests == 2
    assert plan.vendor_requests == 4
    assert plan.passes == 2


class FakeProvider:
    def __init__(self, *, price=80.0, status="full") -> None:
        self.price = price
        self.status = status
        self.seen = []

    def price_many(self, items, *, cancel, progress):
        bookings = []
        for item in items:
            self.seen.append(item)
            booking = BrowserBooking(
                self.status,
                price=self.price if self.status == "full" else None,
                currency="EUR" if self.status == "full" else None,
                vendor="OTA" if self.status == "full" else None,
                airline_direct=False if self.status == "full" else None,
            )
            bookings.append(booking)
            progress(item, booking)
        return bookings


def test_job_prices_every_eligible_market_and_ranks_vendor_totals():
    target_option = option()
    plan = plan_market_comparison(target(target_option), markets=(MARKET_DE, MARKET_US))
    provider = FakeProvider(price=80.0)

    results = MarketComparisonJob(
        plan,
        SETTINGS,
        transport=lambda *args: [target_option],
        booking_provider=provider,
    ).run(cancel=Event(), progress=lambda result: None)

    assert len(provider.seen) == 2
    assert all(result.confirmation_status == "full" for result in results)
    assert winner_code(results) in {"DE", "US"}
    assert all(result.ranking_total == 80.0 for result in results)


def test_job_does_not_price_an_unseen_leg():
    target_option = option()
    plan = plan_market_comparison(target(target_option), markets=(MARKET_DE,))
    provider = FakeProvider()

    results = MarketComparisonJob(
        plan,
        SETTINGS,
        transport=lambda *args: [],
        booking_provider=provider,
    ).run(cancel=Event(), progress=lambda result: None)

    assert provider.seen == []
    assert results[0].vendor_eligible is False
    assert results[0].ranked is False


def dated_option(
    day: date,
    *,
    origin: str = "FRA",
    destination: str = "LIS",
    hour: int = 18,
    number: str = "100",
    airline: tuple[str, str] = ("LH", "Lufthansa"),
    operating: tuple[str, str] | None = ("LH", "Lufthansa"),
    price: float = 100.0,
    currency: str = "EUR",
) -> FlightOption:
    leg = flight_leg(
        origin,
        destination,
        datetime(day.year, day.month, day.day, hour, 0),
        airline=airline,
        number=number,
        operating=operating,
    )
    return replace(flight_option([leg], price=price), currency=currency)


def roundtrip_result(*, out_price=100.0, ret_price=80.0, currency="EUR"):
    outbound = dated_option(DAY, price=out_price, currency=currency)
    inbound = dated_option(
        RETURN_DAY,
        origin="LIS",
        destination="FRA",
        number="200",
        price=ret_price,
        currency=currency,
    )
    candidate = Candidate(
        LISBON, DatePair(DAY, RETURN_DAY), out_price, ret_price, out_price + ret_price
    )
    return SearchResult(
        request=SearchRequest(
            origins=("FRA",),
            destinations=LISBON.airports,
            pairs=(candidate.pair,),
            depart_window=DepartureWindow(),
            return_window=ReturnWindow(),
            settings=SETTINGS,
            batch_size=1,
            concurrency=1,
            max_candidates=10,
            per_city=3,
        ),
        shortlist=(candidate,),
        options={
            (LISBON.key, DAY, "out"): (outbound,),
            (LISBON.key, RETURN_DAY, "ret"): (inbound,),
        },
        stats=SearchStats(1, 1, 1, 1, 1, 1, 1, 1, 0),
        failures=(),
    )


def oneway_result():
    flight = OnewayFlight(DAY, dated_option(DAY, price=90.0))
    return OnewayResult(
        cities=(OnewayCity(LISBON, (flight,)),), failures=(), requests=1
    )


def test_resolve_pair_target_by_row_id():
    result = roundtrip_result()
    pair = confirmed_pairs(result, SETTINGS)[0]

    target = resolve_target(
        result, kind="pair", row=pair.id, settings=SETTINGS, adults=2
    )

    assert target.kind == "pair"
    assert target.id == pair.id
    assert target.outbound == pair.itinerary.out
    assert target.return_option == pair.itinerary.ret
    assert target.outbound_date == DAY
    assert target.return_date == RETURN_DAY
    assert target.outbound_id == _option_id(pair.itinerary.out, outbound=True)
    assert target.return_id == _option_id(pair.itinerary.ret, outbound=False)
    assert target.adults == 2
    assert target.search_adults == 1


def test_resolve_combination_target_from_projection():
    result = roundtrip_result()
    projection = project_outbound_choices(result)
    [outbound_id] = projection.outbound_groups[0]["options"]
    [entry] = projection.returns_by_outbound[outbound_id]
    return_id = entry["id"]

    target = resolve_target(
        result,
        kind="combination",
        outbound=outbound_id,
        return_id=return_id,
        settings=replace(SETTINGS, adults=3),
        outbound_projection=projection,
    )

    assert target.kind == "combination"
    assert target.outbound.destination == "LIS"
    assert target.return_option is not None
    assert target.return_option.origin == "LIS"
    assert target.outbound_id == outbound_id
    assert target.return_id == return_id
    assert target.outbound_date == DAY
    assert target.return_date == RETURN_DAY
    assert (target.outbound, target.return_option) == projection.pair(
        outbound_id, return_id
    )
    assert target.adults == 3
    assert target.search_adults == 3


def test_resolve_combination_rejects_a_pair_the_projection_does_not_list():
    result = roundtrip_result()
    projection = project_outbound_choices(result)
    [outbound_id] = projection.outbound_groups[0]["options"]

    with pytest.raises(UnknownTarget):
        resolve_target(
            result,
            kind="combination",
            outbound=outbound_id,
            return_id=outbound_id,
            settings=SETTINGS,
            outbound_projection=projection,
        )


def test_resolve_oneway_target_by_row_id():
    result = oneway_result()
    option_id = _option_id(result.cities[0].flights[0].option, outbound=True)

    target = resolve_target(
        result, kind="oneway", row=option_id, settings=replace(SETTINGS, adults=3)
    )

    assert target.kind == "oneway"
    assert target.id == option_id
    assert target.outbound == result.cities[0].flights[0].option
    assert target.return_option is None
    assert target.outbound_date == DAY
    assert target.return_date is None
    assert target.return_id is None
    assert target.adults == 3
    assert target.search_adults == 3


def test_resolve_unknown_target_raises_unknown_target():
    with pytest.raises(UnknownTarget):
        resolve_target(
            roundtrip_result(), kind="pair", row="missing", settings=SETTINGS
        )


def test_pair_target_summary_names_route_dates_legs_and_total():
    result = roundtrip_result(out_price=100.0, ret_price=80.0)
    pair = confirmed_pairs(result, SETTINGS)[0]
    summary = resolve_target(
        result, kind="pair", row=pair.id, settings=SETTINGS
    ).summary()

    assert summary["label"] == "FRA → LIS · 2027-03-25 – 2027-03-27"
    assert summary["currency"] == "EUR"
    assert summary["adults"] == 1
    assert summary["shopping_total"] == 180.0
    assert summary["outbound"]["route"] == "FRA → LIS"
    assert summary["outbound"]["date"] == "2027-03-25"
    assert summary["outbound"]["price"] == 100.0
    assert [flight["flight_number"] for flight in summary["outbound"]["flights"]] == [
        "100"
    ]
    assert summary["return"]["route"] == "LIS → FRA"
    assert summary["return"]["date"] == "2027-03-27"
    assert summary["return"]["price"] == 80.0


def test_target_summary_hides_the_total_for_another_party_size():
    summary = replace(target(), adults=2, search_adults=1).summary()

    assert summary["adults"] == 2
    assert summary["shopping_total"] is None


def test_target_settings_use_the_comparison_adults():
    comparison = replace(target(), adults=3, search_adults=1)

    settings = comparison.settings(SETTINGS)

    assert settings.adults == 3
    assert settings.currency == SETTINGS.currency


def test_market_payload_links_use_the_comparison_adults():
    target_option = option()
    comparison = replace(target(target_option), adults=2)
    result = MarketResult(
        "US",
        "United States",
        MarketLeg("priced", option=target_option),
        None,
    )
    expected = links.leg_url(target_option, replace(SETTINGS, adults=2, country="US"))

    payload = market_payload(result, comparison, SETTINGS)

    assert payload["booking_url"] == expected
    final = comparison_payload(
        comparison, [result], SETTINGS, status="done", winner="US"
    )
    assert final["markets"][0]["booking_url"] == expected


def test_target_summary_lists_each_flight_with_the_leg_fields_in_output_order():
    result = roundtrip_result(out_price=100.0, ret_price=80.0)
    pair = confirmed_pairs(result, SETTINGS)[0]
    summary = resolve_target(
        result, kind="pair", row=pair.id, settings=SETTINGS
    ).summary()

    assert list(summary["outbound"]) == [
        "route",
        "date",
        "flights",
        "departure",
        "arrival",
        "duration",
        "stops",
        "price",
        "currency",
    ]
    assert list(summary["outbound"]["flights"][0]) == [
        "airline",
        "airline_name",
        "flight_number",
        "origin",
        "destination",
        "departure",
        "arrival",
        "duration",
        "aircraft",
        "operating_airline",
        "operating_airline_reported",
        "overnight",
    ]


def test_oneway_target_summary_has_no_return_leg():
    result = oneway_result()
    option_id = _option_id(result.cities[0].flights[0].option, outbound=True)
    summary = resolve_target(
        result, kind="oneway", row=option_id, settings=SETTINGS
    ).summary()

    assert summary["label"] == "FRA → LIS · 2027-03-25"
    assert summary["return"] is None
    assert summary["shopping_total"] == 90.0


def test_comparison_payload_keeps_reference_and_target_currencies_apart():
    result = roundtrip_result(currency="USD")
    pair = confirmed_pairs(result, SETTINGS)[0]
    target = resolve_target(result, kind="pair", row=pair.id, settings=SETTINGS)
    market = MarketResult(
        "US",
        "United States",
        MarketLeg("priced", option=dated_option(DAY, price=90.0)),
        MarketLeg("priced", option=dated_option(RETURN_DAY, price=70.0)),
    )

    payload = comparison_payload(target, [market], SETTINGS, status="done", winner="US")

    assert payload["currency"] == SETTINGS.currency == "EUR"
    assert payload["target"]["currency"] == "USD"
    assert payload["markets"][0]["total"] == 160.0


def test_comparison_payload_sorts_by_price_and_measures_the_current_market_delta():
    result = roundtrip_result()
    pair = confirmed_pairs(result, SETTINGS)[0]
    target = resolve_target(result, kind="pair", row=pair.id, settings=SETTINGS)
    expensive = MarketResult(
        "DE",
        "Germany",
        MarketLeg("priced", option=dated_option(DAY, price=180.0)),
        MarketLeg("priced", option=dated_option(RETURN_DAY, price=120.0)),
    )
    cheap = MarketResult(
        "US",
        "United States",
        MarketLeg("priced", option=dated_option(DAY, price=90.0)),
        MarketLeg("priced", option=dated_option(RETURN_DAY, price=70.0)),
    )

    payload = comparison_payload(
        target, [expensive, cheap], SETTINGS, status="done", winner="US"
    )

    assert [row["code"] for row in payload["markets"]] == ["US", "DE"]
    assert payload["markets"][0]["delta_to_current"] == -140.0
    assert payload["markets"][1]["delta_to_current"] == 0.0


@pytest.mark.parametrize(
    ("target_kwargs", "candidate_kwargs", "expected"),
    [
        (
            {"airline": ("LH", "Lufthansa"), "operating": ("LH", "Lufthansa")},
            {"airline": ("UA", "United"), "number": "200"},
            True,
        ),
        ({}, {"hour": 19}, False),
        (
            {"airline": ("A3", "Aegean"), "operating": None},
            {"airline": ("A3", "Aegean"), "operating": None},
            True,
        ),
        (
            {"airline": ("A3", "Aegean"), "operating": None},
            {"airline": ("A3", "Aegean"), "number": "200", "operating": None},
            False,
        ),
        (
            {"airline": ("UA", "United"), "operating": ("LH", "Lufthansa")},
            {"airline": ("LH", "Lufthansa"), "operating": ("UA", "United")},
            False,
        ),
        (
            {"airline": ("A3", "Aegean"), "operating": None},
            {
                "airline": ("LH", "Lufthansa"),
                "number": "200",
                "operating": ("A3", "Aegean"),
            },
            True,
        ),
        (
            {"airline": ("A3", "Aegean"), "operating": None},
            {"airline": ("UA", "United"), "operating": ("LH", "Lufthansa")},
            False,
        ),
        ({}, {"destination": "FCO"}, False),
    ],
    ids=[
        "codeshare-operator",
        "different-time",
        "no-operator-same-row",
        "no-operator-different-number",
        "different-operators",
        "one-operator-matches-seller",
        "shared-number-not-operator",
        "different-route",
    ],
)
def test_physical_itinerary_matching(target_kwargs, candidate_kwargs, expected):
    target = dated_option(DAY, **target_kwargs)
    candidate = dated_option(DAY, **candidate_kwargs)

    assert matches_physical(target, candidate) is expected


def test_midnight_departure_has_no_restriction():
    assert departure_hour_restriction(dated_option(DAY, hour=0)) is None


def test_confirmation_status_and_totals_follow_the_confirmed_legs():
    shopping = MarketResult(
        "DE",
        "Germany",
        MarketLeg("priced", option=dated_option(DAY, price=100.0)),
        MarketLeg("priced", option=dated_option(RETURN_DAY, price=80.0)),
    )
    partial = replace(
        shopping,
        confirmed_outbound=ConfirmedLeg("full", price=90.0, currency="EUR"),
    )
    full = replace(
        partial,
        confirmed_return=ConfirmedLeg("full", price=70.0, currency="EUR"),
    )

    assert shopping.confirmation_status == "none"
    assert shopping.confirmed_total is None
    assert shopping.ranking_total == 180.0
    assert partial.confirmation_status == "partial"
    assert partial.confirmed_total == 170.0
    assert partial.ranking_total == 170.0
    assert full.confirmation_status == "full"
    assert full.confirmed_total == 160.0
    assert full.ranking_total == 160.0


def test_a_wrong_currency_shopping_leg_has_no_confirmed_total():
    result = MarketResult(
        "DE",
        "Germany",
        MarketLeg(
            "currency_mismatch", option=dated_option(DAY, price=100.0, currency="USD")
        ),
        MarketLeg("priced", option=dated_option(RETURN_DAY, price=80.0)),
        confirmed_return=ConfirmedLeg("full", price=70.0, currency="EUR"),
    )

    assert result.confirmation_status == "partial"
    assert result.confirmed_total is None
    assert result.ranking_total is None


def test_vendor_eligibility_needs_an_option_for_every_leg():
    assert not MarketResult(
        "DE", "Germany", MarketLeg("not_seen", option=None), None
    ).vendor_eligible
    assert MarketResult(
        "DE", "Germany", MarketLeg("priced", option=dated_option(DAY)), None
    ).vendor_eligible


def test_winner_ignores_unpriced_rows():
    cheap = MarketResult(
        "US",
        "United States",
        MarketLeg("priced", option=dated_option(DAY, price=90.0)),
        None,
    )
    dear = MarketResult(
        "DE",
        "Germany",
        MarketLeg("priced", option=dated_option(DAY, price=120.0)),
        None,
    )
    unseen = MarketResult("GB", "United Kingdom", MarketLeg("not_seen"), None)

    assert winner_code([dear, unseen, cheap]) == "US"
    assert winner_code([unseen]) is None


class FailingProvider:
    def price_many(self, items, *, cancel, progress):
        raise RuntimeError("fake browser crashed")


def test_job_vendor_failure_keeps_the_shopping_ranking_and_a_winner():
    target_option = dated_option(DAY)
    plan = plan_market_comparison(target(target_option), markets=(MARKET_DE, MARKET_US))
    job = MarketComparisonJob(
        plan,
        SETTINGS,
        transport=lambda *args: [target_option],
        booking_provider=FailingProvider(),
    )

    results = job.run(cancel=Event(), progress=lambda result: None)

    assert len(results) == 2
    assert job.vendor_error == "RuntimeError: fake browser crashed"
    assert all(result.confirmation_status == "none" for result in results)
    assert winner_code(results) in {"DE", "US"}


def test_job_returns_nothing_when_cancelled_before_it_starts():
    target_option = dated_option(DAY)
    plan = plan_market_comparison(target(target_option), markets=(MARKET_DE,))
    cancel = Event()
    cancel.set()

    results = MarketComparisonJob(
        plan,
        SETTINGS,
        transport=lambda *args: [target_option],
        booking_provider=FailingProvider(),
    ).run(cancel=cancel, progress=lambda result: None)

    assert results == []


def test_job_sends_exactly_the_planned_shopping_requests():
    target_option = dated_option(DAY)
    pair_target = replace(
        target(target_option),
        kind="pair",
        return_option=dated_option(RETURN_DAY),
        return_date=RETURN_DAY,
        return_id="ret",
    )
    plan = plan_market_comparison(pair_target, markets=(MARKET_DE, MARKET_US))
    calls = []

    def transport(*args):
        calls.append(args[4].country)
        return [target_option]

    MarketComparisonJob(
        plan,
        SETTINGS,
        transport=transport,
        booking_provider=FakeProvider(),
        workers=2,
    ).run(cancel=Event(), progress=lambda result: None)

    assert len(calls) == plan.requests


def test_shopping_phase_aborts_after_repeated_failures():
    target_option = dated_option(DAY)
    markets = tuple(
        Market(f"{chr(65 + i // 26)}{chr(65 + i % 26)}", "X") for i in range(40)
    )
    plan = plan_market_comparison(target(target_option), markets=markets)
    calls = []

    def failing_transport(*args):
        calls.append(1)
        raise RuntimeError("throttled")

    provider = FakeProvider()
    job = MarketComparisonJob(
        plan,
        SETTINGS,
        transport=failing_transport,
        booking_provider=provider,
        workers=4,
    )

    results = job.run(cancel=Event(), progress=lambda result: None)

    assert job.shopping_error is not None
    assert len(results) < len(markets)
    assert len(calls) < len(markets)
    assert provider.seen == []  # a throttled search does not open vendor pages


def test_shopping_abort_keeps_every_market_finished_in_the_same_batch():
    target_option = dated_option(DAY)
    markets = tuple(
        Market(f"{chr(65 + i // 26)}{chr(65 + i % 26)}", "X") for i in range(12)
    )
    plan = plan_market_comparison(target(target_option), markets=markets)
    barrier = Barrier(len(markets))

    def failing_transport(*args):
        barrier.wait(timeout=5)
        raise RuntimeError("throttled")

    job = MarketComparisonJob(
        plan,
        SETTINGS,
        transport=failing_transport,
        booking_provider=FakeProvider(),
        workers=len(markets),
    )

    results = job.run(cancel=Event(), progress=lambda result: None)

    assert job.shopping_error is not None
    assert len(results) == len(markets)
    assert all(result.status == "failed" for result in results)


class AbortingProvider:
    """Fails a run of pages, so the vendor abort threshold is reached."""

    def __init__(self, successes: int = 0) -> None:
        self.successes = successes
        self.seen = 0

    def price_many(self, items, *, cancel, progress):
        bookings = []
        for item in items:
            if cancel.is_set():
                break
            self.seen += 1
            ok = self.seen <= self.successes
            booking = BrowserBooking(
                "full" if ok else "failed",
                price=80.0 if ok else None,
                currency="EUR" if ok else None,
                vendor="OTA" if ok else None,
                airline_direct=False if ok else None,
                error=None if ok else "boom",
            )
            bookings.append(booking)
            progress(item, booking)
        return bookings


def test_vendor_phase_aborts_after_repeated_failures_and_keeps_rows():
    target_option = dated_option(DAY)
    markets = tuple(
        Market(f"{chr(65 + i // 26)}{chr(65 + i % 26)}", "X") for i in range(40)
    )
    plan = plan_market_comparison(target(target_option), markets=markets)
    provider = AbortingProvider(successes=2)

    job = MarketComparisonJob(
        plan,
        SETTINGS,
        transport=lambda *args: [target_option],
        booking_provider=provider,
        workers=2,
    )

    results = job.run(cancel=Event(), progress=lambda result: None)

    assert job.vendor_error is not None
    assert provider.seen == 10  # two successes, then eight failures in a row
    assert (
        sum(
            result.confirmed_outbound is not None
            and result.confirmed_outbound.status == "full"
            for result in results
        )
        == 2
    )


def test_payload_keeps_only_https_vendor_links():
    market = MarketResult(
        "DE",
        "Germany",
        MarketLeg("priced", option=dated_option(DAY)),
        None,
        confirmed_outbound=ConfirmedLeg(
            "full",
            price=90.0,
            currency="EUR",
            booking_url="http://example.test/insecure",
        ),
    )
    payload = comparison_payload(
        target(), [market], SETTINGS, status="done", winner="DE"
    )
    assert payload["markets"][0]["outbound"]["confirmed"]["booking_url"] is None

    safe = replace(
        market,
        confirmed_outbound=ConfirmedLeg(
            "full",
            price=90.0,
            currency="EUR",
            booking_url="https://example.test/vendor",
        ),
    )
    payload = comparison_payload(target(), [safe], SETTINGS, status="done", winner="DE")
    assert (
        payload["markets"][0]["outbound"]["confirmed"]["booking_url"]
        == "https://example.test/vendor"
    )
