"""The browser's view model dates every price and marks the stale ones (ADR 0010).

Each flight option and each confirmed pair carries ``fetched_at``, the time of
the fetch behind it (a pair the older of its two flights), and ``stale``,
whether that is longer ago than the ``stale_after`` that ``create_app`` takes
(default 24 hours). In ``Outbound first`` each return of an outbound carries
the older time of the two flights, and the outbound the age of its cheapest
round trip. The rule lives in Python; the browser only shows it. The fetches
of one direction are moved back two days in the test's cache database instead
of faking a clock, within the default cache lifetime of 30 days, so the second
run reads them all: a round trip then joins a fresh outbound and a stale
return, or a stale and a fresh return when only one airport is aged.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from airport_factory import airport
from cache_db import age, query
from fake_flights import fake_detail_results, use_provider
from search_inputs import KARLSRUHE
from test_web import start_search, wait_for_final_state

from flight_search.config import BUILT_IN_REGIONS, EUROPE, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.roundtrip import RoundtripQuery
from flight_search.web import create_app

AIRPORTS = (
    airport("FRA", municipality="Frankfurt"),
    airport("LIS", "PT", municipality="Lisbon"),
)


def client_for(cache_dir, query=None, airports=AIRPORTS, **options):
    start = date.today() + timedelta(days=14)
    start += timedelta(days=(4 - start.weekday()) % 7)
    defaults = RoundtripQuery(
        start=start.isoformat(),
        end=(start + timedelta(days=2)).isoformat(),
        depart_days=("fri",),
        return_days=("sun",),
        min_nights=2,
        max_nights=2,
        origins=("FRA",),
        destination=DestinationChoice(regions={"europe": EUROPE}),
        center=KARLSRUHE,
        settings=SearchSettings(currency="EUR"),
        max_requests=50,
    )
    app = create_app(
        replace(defaults, **(query or {})),
        known_regions=BUILT_IN_REGIONS,
        airport_loader=lambda *, include_small: airports,
        cache_dir=cache_dir,
        **options,
    )
    return app.test_client()


def finished_result(client, search_type):
    state = wait_for_final_state(client, start_search(client, mode=search_type))
    assert state["status"] == "done", state
    return state["result"]


def fetch_times(cache_dir) -> set[datetime]:
    return {
        datetime.fromtimestamp(seconds, UTC)
        for (seconds,) in query(cache_dir, "SELECT fetched_at FROM leg_fetch")
    }


def moment(value: str) -> datetime:
    return datetime.fromisoformat(value)


def returns_by_outbound(result) -> list[tuple[dict, list[dict]]]:
    choices = result["outbound_choices"]
    return [
        (choices["options"][outbound_id], entries)
        for outbound_id, entries in choices["returns_by_outbound"].items()
    ]


@pytest.mark.parametrize(
    ("search_type", "aged"), [("oneway", "out"), ("roundtrip", "ret")]
)
@pytest.mark.parametrize(
    ("options", "stale"),
    [({}, True), ({"stale_after": "72h"}, False)],
    ids=["default-24h", "stale-after-72h"],
)
def test_each_price_in_the_view_model_carries_its_fetch_time_and_stale_mark(
    monkeypatch, tmp_path, search_type, aged, options, stale
):
    use_provider(monkeypatch, fake_detail_results)
    cache_dir = tmp_path / "cache"
    finished_result(client_for(cache_dir), search_type)
    age(cache_dir, "direction = ?", (aged,), by=timedelta(days=2))
    fetched = fetch_times(cache_dir)
    old = min(fetched)

    result = finished_result(client_for(cache_dir, **options), search_type)

    def check(row) -> datetime:
        when = moment(row["fetched_at"])
        assert when in fetched, row
        assert row["stale"] is (stale and when == old), row
        return when

    if search_type == "oneway":
        rows = list(result["options"].values())
        assert rows
        for row in rows:
            check(row)
        return
    options_by_id = result["outbound_choices"]["options"]
    assert {check(row) for row in options_by_id.values()} == fetched
    assert result["pairs"]
    for pair in result["pairs"]:
        assert check(pair) == min(
            moment(pair["outbound"]["fetched_at"]), moment(pair["return"]["fetched_at"])
        )
    trips = returns_by_outbound(result)
    assert any(entries for _, entries in trips)
    for outbound, entries in trips:
        for entry in entries:
            older = min(
                moment(outbound["fetched_at"]),
                moment(options_by_id[entry["id"]]["fetched_at"]),
            )
            assert check(entry) == older == old, entry
        assert outbound["trip_stale"] is stale


def test_an_outbound_first_carries_the_age_of_its_cheapest_round_trip(
    monkeypatch, tmp_path
):
    """Lisbon has two airports, each fetched alone. The returns from the
    second are the cheaper and fresh, those from LIS come first and are aged,
    so the cheapest round trip of an outbound is neither its first entry nor
    its oldest."""

    def search(origins, destinations, day, restrictions, settings, **kw):
        rows = fake_detail_results(
            origins, destinations, day, restrictions, settings, **kw
        )
        if "LSX" in origins:
            rows = [replace(row, price=row.price - 50) for row in rows]
        return rows

    use_provider(monkeypatch, search)
    cache_dir = tmp_path / "cache"
    airports = (*AIRPORTS, airport("LSX", "PT", municipality="Lisbon"))
    query = {"destination": DestinationChoice(codes=("LIS", "LSX"))}
    finished_result(client_for(cache_dir, query, airports), "roundtrip")
    age(cache_dir, "direction = ? AND origins = ?", ("ret", "LIS"))

    result = finished_result(client_for(cache_dir, query, airports), "roundtrip")

    trips = returns_by_outbound(result)
    assert trips
    for outbound, entries in trips:
        cheapest = min(entries, key=lambda entry: entry["keys"]["price"])
        assert not cheapest["stale"]
        assert entries[0]["stale"], entries
        assert outbound["trip_fetched_at"] == cheapest["fetched_at"]
        assert outbound["trip_stale"] is False
