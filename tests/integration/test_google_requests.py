"""What the user asks for is what Google is asked.

The command line runs down to the search of fli's client, which a mock
replaces: the tests read the filters fli would send (ADR 0018). How an answer is
read is guarded in ``test_provider_requests``.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from cli_runs import run_quiet
from google_rows import provider_row
from search_inputs import next_friday

from flight_search import cli, fli_api

# The real provider functions, which the fixture ``cache_dir`` replaces.
DETAIL_RESULTS = fli_api.detail_results
ROUNDTRIP_PRICE = fli_api.roundtrip_price

# fli rejects a day in the past, so the days follow the real today.
FRIDAY = next_friday()
SUNDAY = FRIDAY + timedelta(days=2)
DAYS = ("--start", FRIDAY.isoformat(), "--end", SUNDAY.isoformat())
WEEKEND = ("roundtrip", "--origin", "FRA,STR", *DAYS)


def route(segment) -> tuple[list[str], list[str], str]:
    """The origins, the destinations and the day of one requested flight."""
    origins, destinations = (
        [airport.name for airport, _ in side]
        for side in (segment.departure_airport, segment.arrival_airport)
    )
    return origins, destinations, segment.travel_date


def window(segment) -> dict[str, int] | None:
    """The whole hours one requested flight is limited to."""
    bounds = segment.time_restrictions
    return bounds and bounds.model_dump(exclude_none=True)


def google_rows(filters, **_kwargs) -> list[Any]:
    """One flight for 50 per destination; for a round trip three pairs, of which
    the cheapest costs 80 in all.

    Google puts the price of the whole trip on the outbound flight; the return
    flight's price and a pair without a price do not count.
    """
    flights = []
    for segment in filters.flight_segments:
        (origin, *_), destinations, day = route(segment)
        when = datetime.combine(date.fromisoformat(day), time(18))
        flights.append([(origin, code, when) for code in destinations])
    if len(flights) == 1:
        return [provider_row(*flight) for flight in flights[0]]
    (out, *_), (back, *_) = flights
    return [
        (provider_row(*out, price=whole_trip), provider_row(*back, price=other))
        for whole_trip, other in ((95.0, 40.0), (None, 30.0), (80.0, 60.0))
    ]


@pytest.fixture
def google(cache_dir, monkeypatch) -> Mock:
    """The search of fli's client behind the offline command line."""
    search = Mock(side_effect=google_rows)
    monkeypatch.setattr(
        fli_api, "SearchFlights", lambda: SimpleNamespace(search=search)
    )
    monkeypatch.setattr(fli_api, "detail_results", DETAIL_RESULTS)
    monkeypatch.setattr(fli_api, "roundtrip_price", ROUNDTRIP_PRICE)
    monkeypatch.setattr(cli, "date", date)
    return search


def test_a_round_trip_reaches_google_with_its_airports_days_windows_and_settings(
    cache_dir, google, capsys
):
    """Each flight is asked with whole hours, the price of one ticket for both
    without them."""
    code = run_quiet(
        cache_dir,
        *("--dest", "PMI", "--compare-roundtrip", "--format", "json"),
        *("--depart-after", "15:30", "--return-arrive-before", "22"),
        *("--cabin", "business", "--max-stops", "1", "--adults", "3"),
        *("--currency", "chf", "--country", "ch", "--language", "fr-CH"),
        base=WEEKEND,
    )

    assert code == 0
    for (filters,), locale in google.call_args_list:
        assert filters.seat_type.name == "BUSINESS"
        assert filters.stops.name == "ONE_STOP_OR_FEWER"
        assert filters.passenger_info.adults == 3
        names = ("currency", "country", "language")
        assert [locale[name] for name in names] == ["CHF", "CH", "fr-CH"]
    out = (["FRA", "STR"], ["PMI"], FRIDAY.isoformat())
    back = (["PMI"], ["FRA", "STR"], SUNDAY.isoformat())
    asked = [
        [(route(flight), window(flight)) for flight in filters.flight_segments]
        for (filters,), _ in google.call_args_list
    ]
    assert sorted(asked, key=lambda flights: (len(flights), flights[0][0][2])) == [
        [(out, {"earliest_departure": 15})],
        [(back, {"latest_arrival": 22})],
        [(out, None), (back, None)],
    ]
    # ``--compare-roundtrip`` shows whether separate tickets are cheaper.
    trips = json.loads(capsys.readouterr().out)["results"]
    assert {(trip["total"], trip["roundtrip_price"]) for trip in trips} == {
        (100.0, 80.0)
    }


@pytest.mark.parametrize(
    ("spelling", "same", "limit"),
    [
        ("NON_STOP", "0", "NON_STOP"),
        ("ONE_STOP", "1", "ONE_STOP_OR_FEWER"),
        ("2+", "2", "TWO_OR_FEWER_STOPS"),
    ],
)
def test_two_spellings_of_a_stop_limit_are_one_search_and_share_the_cache(
    cache_dir, google, spelling, same, limit
):
    """fli knows no ``2+``, which means two or fewer."""
    search = (cache_dir, "--dest", "PMI", "--max-stops")
    assert run_quiet(*search, spelling, base=WEEKEND) == 0

    sent = [filters.stops.name for (filters,), _ in google.call_args_list]
    assert set(sent) == {limit}

    google.reset_mock()
    assert run_quiet(*search, same, base=WEEKEND) == 0
    google.assert_not_called()


# The core checks the settings, the CLI reports its error.
@pytest.mark.parametrize("mode", ["roundtrip", "oneway"])
@pytest.mark.parametrize(
    ("flag", "value", "name"),
    [
        ("--max-stops", "many", "max_stops"),
        ("--cabin", "sleeper", "cabin"),
        ("--adults", "10", "adults"),
    ],
    ids=["stops", "cabin", "adults"],
)
def test_an_invalid_setting_fails_before_any_request(
    cache_dir, google, capsys, mode, flag, value, name
):
    """A dry run names it too, as it checks what the run would send."""
    base = (mode, *WEEKEND[1:])
    for extra in ((), ("--dry-run",)):
        code = run_quiet(cache_dir, "--dest", "PMI", flag, value, *extra, base=base)

        printed = capsys.readouterr()
        assert code == 2
        assert printed.err.startswith(f"Error: {name}: ")
        assert printed.out == ""
    google.assert_not_called()
