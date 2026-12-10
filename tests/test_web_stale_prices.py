"""The browser's view model dates every price and marks the stale ones (ADR 0010).

Each flight option and each confirmed pair carries ``fetched_at``, the time of
the fetch behind it (a pair the older of its two flights), and ``stale``,
whether that is longer ago than the ``stale_after`` that ``create_app`` takes
(default 24 hours). The rule lives in Python; the browser only shows it. The
fetches are moved back in the test's cache database instead of faking a clock:
13 hours, more than half a day and within the default cache lifetime of 30
days, so the second run reads them all.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from airport_factory import airport
from cache_db import age, query
from fake_flights import fake_detail_results, use_provider
from test_web import start_search, wait_for_final_state

from flight_search.config import BUILT_IN_REGIONS, EUROPE, KARLSRUHE, SearchSettings
from flight_search.destinations import DestinationChoice
from flight_search.roundtrip import RoundtripQuery
from flight_search.web import create_app

AIRPORTS = (
    airport("FRA", municipality="Frankfurt"),
    airport("LIS", "PT", municipality="Lisbon"),
)


def client_for(cache_dir, **options):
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
        defaults,
        known_regions=BUILT_IN_REGIONS,
        airport_loader=lambda *, include_small: AIRPORTS,
        cache_dir=cache_dir,
        **options,
    )
    return app.test_client()


def finished_result(client, search_type):
    state = wait_for_final_state(client, start_search(client, type=search_type))
    assert state["status"] == "done", state
    return state["result"]


def fetch_times(cache_dir) -> set[datetime]:
    return {
        datetime.fromtimestamp(seconds, UTC)
        for (seconds,) in query(cache_dir, "SELECT fetched_at FROM leg_fetch")
    }


def moment(value: str) -> datetime:
    return datetime.fromisoformat(value)


def dated_rows(result, search_type) -> list[dict]:
    """The options, and for a round trip also the pairs, of a result."""
    if search_type == "oneway":
        return list(result["options"].values())
    return [*result["outbound_choices"]["options"].values(), *result["pairs"]]


@pytest.mark.parametrize("search_type", ["oneway", "roundtrip"])
@pytest.mark.parametrize(
    ("options", "stale"),
    [({"stale_after": "1h"}, True), ({}, False)],
    ids=["stale-after-1h", "default-24h"],
)
def test_each_price_in_the_view_model_carries_its_fetch_time_and_stale_mark(
    monkeypatch, tmp_path, search_type, options, stale
):
    use_provider(monkeypatch, fake_detail_results)
    cache_dir = tmp_path / "cache"
    finished_result(client_for(cache_dir), search_type)
    age(cache_dir, by=timedelta(hours=13))
    fetched = fetch_times(cache_dir)

    result = finished_result(client_for(cache_dir, **options), search_type)

    rows = dated_rows(result, search_type)
    assert rows
    for row in rows:
        assert moment(row["fetched_at"]) in fetched, row
        assert row["stale"] is stale, row
    for pair in result.get("pairs", []):
        assert moment(pair["fetched_at"]) == min(
            moment(pair["outbound"]["fetched_at"]),
            moment(pair["return"]["fetched_at"]),
        )
