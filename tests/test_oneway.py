"""The standalone one-way search core.

Its destinations, date windows, request budget and ranking; up to 13 origins,
regions and countries united, and the region ``weekend`` selects the airports
of the round-trip radius.

The module is imported inside each test, so each test fails on its own until
``flight_search.oneway`` exists. Every test is offline: the transport is a
recording fake behind ``fake_flights.use_provider``.
"""

from __future__ import annotations

import importlib
import threading
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

import pytest
from airport_factory import airport
from fake_flights import flight_leg, flight_option, use_provider
from gated_pool import Gate

from flight_search.cache import Cache
from flight_search.combine import FlightOption
from flight_search.config import Region, SearchSettings
from flight_search.destinations import BrowserDestinationChoice
from flight_search.fli_api import RequestBudget

TODAY = date(2027, 4, 1)
FRI, SAT, SUN, MON, TUE = (date(2027, 4, day) for day in range(16, 21))
ORIGINS = ("LCA", "PFO")

CATALOGUE = (
    airport("LCA", "CY", "AS", municipality="Larnaca", lat=34.88, lon=33.62),
    airport("PFO", "CY", "AS", municipality="Paphos", lat=34.72, lon=32.49),
    airport("ATH", "GR", "EU", municipality="Athens", lat=37.94, lon=23.94),
    airport("SKG", "GR", "EU", municipality="Thessaloniki", lat=40.52, lon=22.97),
    airport("HER", "GR", "EU", municipality="Heraklion", lat=35.34, lon=25.18),
    airport("RHO", "GR", "AS", municipality="Rhodes", lat=36.41, lon=28.09),
    airport("BEY", "LB", "AS", municipality="Beirut", lat=33.82, lon=35.49),
    airport("FCO", "IT", "EU", municipality="Rome", lat=41.80, lon=12.25),
    airport("CIA", "IT", "EU", municipality="Rome", lat=41.80, lon=12.59),
)
GREECE = ("ATH", "HER", "RHO", "SKG")


def _oneway():
    return importlib.import_module("flight_search.oneway")


def _loader(catalogue=CATALOGUE):
    def load(*, include_small: bool):
        return catalogue

    return load


def _greece(**changes) -> BrowserDestinationChoice:
    """The destination of most tests: Greece, with ``changes``."""
    return replace(BrowserDestinationChoice(countries=frozenset({"GR"})), **changes)


def _query(**changes):
    values = {
        "origins": ORIGINS,
        "start": "2027-04-16",
        "end": "2027-04-20",
        "destination": _greece(),
    }
    values.update(changes)
    return _oneway().OnewayQuery(**values)


def _prepare(catalogue=CATALOGUE, **changes):
    return _oneway().prepare_oneway(
        _query(**changes), today=TODAY, airport_loader=_loader(catalogue)
    )


def _codes(airports) -> list[str]:
    return sorted(a.iata for a in airports)


def _batched(plan) -> list[str]:
    return sorted(code for batch in plan.batches for code in batch)


# --- a recording fake transport ---------------------------------------------


@dataclass(frozen=True)
class Row:
    """One result row: price, local departure and (seller, operator) per segment."""

    price: float
    hour: int = 9
    minute: int = 0
    carriers: tuple[tuple[str, str], ...] = (("LH", "LH"),)


VIAS = ("IST", "VIE", "MUC")


def _result(origin: str, destination: str, day: date, row: Row) -> FlightOption:
    points = [origin, *VIAS[: len(row.carriers) - 1], destination]
    start = datetime(day.year, day.month, day.day, row.hour, row.minute)
    legs = []
    for index, (seller, operator) in enumerate(row.carriers):
        legs.append(
            flight_leg(
                points[index],
                points[index + 1],
                start + timedelta(hours=3 * index),
                airline=(seller, seller),
                number=f"{origin}{destination}{row.hour}{index}",
                operating=(operator, operator),
            )
        )
    return flight_option(legs, price=row.price)


class Transport:
    """Stands in for the provider (``fake_flights.use_provider``) and records every call.

    ``rows`` maps (destination, day) to its rows; every other pair has one
    direct 09:00 Lufthansa flight for 100. A destination in ``failing`` makes
    the whole request fail on that day.
    """

    def __init__(self, rows=None, *, failing=frozenset(), on_call=None):
        self.rows = rows or {}
        self.failing = failing
        self.on_call = on_call
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...], date]] = []
        self._lock = threading.Lock()

    def __call__(
        self,
        origins,
        destinations,
        travel_date,
        restrictions,
        settings,
        *,
        return_date=None,
        top_n=1,
    ):
        assert return_date is None, "one-way must not ask for a round trip"
        with self._lock:
            self.calls.append((tuple(origins), tuple(destinations), travel_date))
        if self.on_call:
            self.on_call(self)
        if any((code, travel_date) in self.failing for code in destinations):
            raise RuntimeError("fake outage")
        results = []
        for origin in origins:
            for destination in destinations:
                for row in self.rows.get((destination, travel_date), (Row(100.0),)):
                    results.append(_result(origin, destination, travel_date, row))
        return results


def _run(monkeypatch, tmp_path, plan, transport, *, cache=None, budget=None, **kw):
    use_provider(monkeypatch, transport)
    cache = cache or Cache(directory=tmp_path / "cache", ttl=timedelta(0))
    budget = budget or RequestBudget(10_000)
    return _oneway().run_oneway(plan, cache=cache, budget=budget, **kw)


def _city(result, name):
    matches = [entry for entry in result.cities if entry.city.display == name]
    assert len(matches) == 1, [entry.city.display for entry in result.cities]
    return matches[0]


# --- preparation: days ---------------------------------------------------------


def test_one_day_range_allows_exactly_that_day_without_depart_days():
    plan = _prepare(start="2027-04-18", end="2027-04-18")

    assert plan.days == (SUN,)


def test_range_allows_every_weekday_without_depart_days():
    plan = _prepare()

    assert plan.days == (FRI, SAT, SUN, MON, TUE)


def test_depart_days_narrow_the_range():
    plan = _prepare(depart_days=("fri", "sun"))

    assert plan.days == (FRI, SUN)


# --- preparation: destinations -------------------------------------------------


def test_explicit_airport_inside_a_country_is_searched_alone_not_in_batches():
    plan = _prepare(destination=_greece(codes=("SKG",)))

    assert _codes(plan.explicit) == ["SKG"]
    assert _batched(plan) == ["ATH", "HER", "RHO"]
    assert _codes(plan.destinations) == list(GREECE)


def test_explicit_airport_outside_the_countries_is_added():
    plan = _prepare(destination=_greece(codes=("BEY",)))

    assert _codes(plan.explicit) == ["BEY"]
    assert _codes(plan.destinations) == sorted([*GREECE, "BEY"])


def test_explicit_airports_alone_are_a_destination():
    plan = _prepare(destination=BrowserDestinationChoice(codes=("BEY", "SKG")))

    assert _codes(plan.explicit) == ["BEY", "SKG"]
    assert plan.batches == ()


def test_regions_and_countries_are_united():
    plan = _prepare(
        destination=BrowserDestinationChoice(
            regions=("europe",), countries=frozenset({"LB"})
        )
    )

    assert _codes(plan.destinations) == sorted([*GREECE, "BEY", "CIA", "FCO"])


def test_configured_region_resolves_to_its_countries():
    plan = _prepare(
        destination=BrowserDestinationChoice(
            regions=("levant",),
            configured_regions={"levant": Region(countries=frozenset({"LB"}))},
        )
    )

    assert _codes(plan.destinations) == ["BEY"]


def test_region_weekend_selects_the_roundtrip_radius_and_unites_with_countries():
    from flight_search.config import KARLSRUHE
    from flight_search.destinations import DestinationChoice, select_destinations

    roundtrip, _ = select_destinations(
        DestinationChoice(region="weekend", max_distance_km=1200.0),
        airports=CATALOGUE,
        center=KARLSRUHE,
    )

    alone = _prepare(
        destination=BrowserDestinationChoice(
            regions=("weekend",), max_distance_km=1200.0
        )
    )
    united = _prepare(destination=_greece(regions=("weekend",), max_distance_km=1200.0))

    assert _codes(alone.destinations) == _codes(roundtrip) == ["CIA", "FCO"]
    assert _codes(united.destinations) == sorted([*GREECE, "CIA", "FCO"])


def test_region_weekend_follows_the_centre_and_the_radius():
    from flight_search.config import Coordinate

    plan = _prepare(
        destination=BrowserDestinationChoice(
            regions=("weekend",), max_distance_km=400.0
        ),
        center=Coordinate(37.94, 23.94),
    )

    # Athens and its neighbours; the origins LCA and PFO stay out.
    assert _codes(plan.destinations) == ["ATH", "HER", "SKG"]


def test_origins_are_never_destinations():
    plan = _prepare(
        destination=BrowserDestinationChoice(countries=frozenset({"CY", "GR"}))
    )

    assert "LCA" not in _codes(plan.destinations)
    assert "PFO" not in _codes(plan.destinations)


def test_excluded_countries_leave_broad_choices_but_not_explicit_airports():
    plan = _prepare(
        destination=BrowserDestinationChoice(
            regions=("europe",), codes=("SKG",), exclude_countries=frozenset({"GR"})
        )
    )

    assert _codes(plan.destinations) == ["CIA", "FCO", "SKG"]


def test_unknown_explicit_airport_gives_a_warning():
    plan = _prepare(destination=_greece(codes=("XXQ",)))

    assert any("XXQ" in warning for warning in plan.warnings)
    assert _codes(plan.destinations) == list(GREECE)


def test_invalid_query_raises_the_shared_search_input_error_with_field_and_warnings():
    """Callers handle input errors of round trip and one-way through one type."""
    from flight_search.search_setup import SearchInputError

    with pytest.raises(SearchInputError) as exc:
        _prepare(destination=BrowserDestinationChoice(codes=("XXQ",)))

    assert exc.value.field == "destination"
    assert any("XXQ" in warning for warning in exc.value.warnings)


# --- preparation: origins and the airports per request -------------------------

THIRTEEN = (
    "LCA",
    "PFO",
    "FRA",
    "STR",
    "MUC",
    "BER",
    "HAM",
    "CGN",
    "DUS",
    "LHR",
    "CDG",
    "AMS",
    "FCO",
)


def test_thirteen_distinct_origins_leave_one_destination_per_request():
    plan = _prepare(origins=(*THIRTEEN, "LCA", "PFO"))

    assert plan.origins == THIRTEEN
    assert all(len(batch) == 1 for batch in plan.batches)


def test_fourteen_distinct_origins_are_rejected():
    with pytest.raises(_oneway().OnewayError, match="13"):
        _prepare(origins=(*THIRTEEN, "CIA"))


def _many(count: int):
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return tuple(
        airport(f"Z{letters[i // 26]}{letters[i % 26]}", "GR", "EU")
        for i in range(count)
    )


def test_batches_hold_at_most_fourteen_airports_with_the_origins():
    plan = _prepare(_many(50), origins=("LCA", "PFO", "FRA", "STR"))

    assert len(plan.batches) == 5
    assert all(len(batch) <= 10 for batch in plan.batches)
    assert all(len(batch) + len(plan.origins) <= 14 for batch in plan.batches)


def test_thirteen_origins_keep_every_recorded_request_within_fourteen_airports(
    monkeypatch, tmp_path
):
    plan = _prepare(
        (*CATALOGUE, *_many(30)), origins=THIRTEEN, destination=_greece(codes=("BEY",))
    )
    transport = Transport()
    _run(monkeypatch, tmp_path, plan, transport)

    assert transport.calls
    assert all(len(o) + len(d) <= 14 for o, d, _ in transport.calls)


def test_estimate_is_days_times_batches_plus_single_airports():
    # Two origins, 50 destinations in five batches, five days and two
    # destinations chosen explicitly, each a request of its own per day:
    # 5 days * (5 batches + 2 single airports) = 35 requests.
    catalogue = _many(50)
    plan = _prepare(
        catalogue, destination=_greece(codes=(catalogue[0].iata, catalogue[1].iata))
    )

    assert len(plan.batches) == 5
    assert len(plan.explicit) == 2
    assert plan.estimated_requests == 35


# --- preparation: invalid input --------------------------------------------------


def test_origins_are_required():
    with pytest.raises(_oneway().OnewayError):
        _prepare(origins=())


def test_a_destination_is_required():
    with pytest.raises(_oneway().OnewayError):
        _prepare(destination=BrowserDestinationChoice())


@pytest.mark.parametrize(
    "changes",
    [
        {"start": "2027-03-31", "end": "2027-04-02"},
        {"start": "2027-04-20", "end": "2027-04-16"},
        {"start": "2027-04-16", "end": "2027-04-16", "depart_days": ("mon",)},
        {"depart_days": ("someday",)},
        {"start": "16.04.2027"},
        {"airline_codes": ("AEGEAN",)},
        {"depart_after": "25:00"},
        {"origins": ("LCA", "XXQ")},
    ],
    ids=[
        "start-in-the-past",
        "start-after-end",
        "no-day-left",
        "unknown-weekday",
        "bad-date",
        "bad-airline",
        "bad-time",
        "unknown-origin",
    ],
)
def test_invalid_input_raises(changes):
    with pytest.raises(_oneway().OnewayError):
        _prepare(**changes)


def test_preparation_sends_no_request(monkeypatch):
    transport = Transport()
    use_provider(monkeypatch, transport)

    _prepare(destination=_greece(codes=("BEY",)))

    assert transport.calls == []


# --- search: hits ------------------------------------------------------------------


def test_later_but_cheaper_flight_is_the_city_best(monkeypatch, tmp_path):
    rows = {("ATH", FRI): (Row(120.0),), ("ATH", MON): (Row(80.0),)}
    result = _run(monkeypatch, tmp_path, _prepare(), Transport(rows))

    athens = _city(result, "Athens")
    assert athens.best.day == MON
    assert athens.best.option.price == 80.0
    assert isinstance(athens.best.option, FlightOption)


def test_city_keeps_every_matching_flight_in_core_rank_order(monkeypatch, tmp_path):
    rows = {
        ("ATH", FRI): (
            Row(90.0, hour=6),
            Row(80.0, hour=18),
            Row(80.0, hour=10, carriers=(("LH", "LH"), ("LH", "LH"))),
            Row(80.0, hour=7),
        )
    }
    plan = _prepare(start="2027-04-16", end="2027-04-16", origins=("LCA",))
    result = _run(monkeypatch, tmp_path, plan, Transport(rows))

    flights = _city(result, "Athens").flights
    # Price, then stops, then duration, then departure.
    assert [
        (f.option.price, f.option.stops, f.option.departure[11:16]) for f in flights
    ] == [
        (80.0, 0, "07:00"),
        (80.0, 0, "18:00"),
        (80.0, 1, "10:00"),
        (90.0, 0, "06:00"),
    ]
    assert all(f.day == FRI for f in flights)


def test_flights_of_every_origin_and_day_are_kept(monkeypatch, tmp_path):
    result = _run(monkeypatch, tmp_path, _prepare(), Transport())

    flights = _city(result, "Athens").flights
    assert {(f.option.origin, f.day) for f in flights} == {
        (origin, day) for origin in ORIGINS for day in (FRI, SAT, SUN, MON, TUE)
    }


def test_cities_are_ordered_by_their_best_flight(monkeypatch, tmp_path):
    rows = {
        ("ATH", FRI): (Row(70.0),),
        ("HER", FRI): (Row(50.0),),
        ("RHO", FRI): (Row(60.0),),
        ("SKG", FRI): (Row(90.0),),
    }
    result = _run(monkeypatch, tmp_path, _prepare(), Transport(rows))

    assert [entry.city.display for entry in result.cities] == [
        "Heraklion",
        "Rhodes",
        "Athens",
        "Thessaloniki",
    ]


def test_airports_of_one_metro_form_one_city(monkeypatch, tmp_path):
    rows = {("CIA", SAT): (Row(40.0),)}
    plan = _prepare(destination=BrowserDestinationChoice(countries=frozenset({"IT"})))
    result = _run(monkeypatch, tmp_path, plan, Transport(rows))

    rome = _city(result, "Rome")
    assert set(rome.city.codes) == {"CIA", "FCO"}
    assert {f.option.destination for f in rome.flights} == {"CIA", "FCO"}
    assert rome.best.option.destination == "CIA"


# --- search: filters -----------------------------------------------------------------


def test_airline_filter_checks_every_segment(monkeypatch, tmp_path):
    rows = {
        ("ATH", FRI): (
            Row(60.0, carriers=(("A3", "A3"), ("LH", "LH"))),
            Row(70.0, carriers=(("A3", "A3"), ("A3", "A3"))),
        )
    }
    plan = _prepare(start="2027-04-16", end="2027-04-16", airline_codes=("A3",))
    result = _run(monkeypatch, tmp_path, plan, Transport(rows))

    assert [f.option.price for f in _city(result, "Athens").flights] == [70.0, 70.0]


def test_codeshare_admits_a_segment_operated_by_another_airline(monkeypatch, tmp_path):
    rows = {("ATH", FRI): (Row(60.0, carriers=(("A3", "A3"), ("A3", "OA"))),)}

    def plan(**changes):
        return _prepare(
            start="2027-04-16",
            end="2027-04-16",
            origins=("LCA",),
            airline_codes=("A3",),
            **changes,
        )

    strict = _run(monkeypatch, tmp_path, plan(), Transport(rows))
    lenient = _run(monkeypatch, tmp_path, plan(allow_codeshare=True), Transport(rows))

    assert [entry.city.display for entry in strict.cities] == []
    assert [f.option.price for f in _city(lenient, "Athens").flights] == [60.0]


def test_departure_window_is_checked_locally(monkeypatch, tmp_path):
    rows = {("ATH", FRI): (Row(50.0, hour=9), Row(70.0, hour=18, minute=30))}
    plan = _prepare(start="2027-04-16", end="2027-04-16", depart_after="12:15")
    result = _run(monkeypatch, tmp_path, plan, Transport(rows))

    assert {f.option.price for f in _city(result, "Athens").flights} == {70.0}


# --- search: requests, cache and budget ------------------------------------------------


def test_cold_cache_sends_exactly_the_estimate(monkeypatch, tmp_path):
    plan = _prepare(destination=_greece(codes=("SKG", "BEY")))
    transport = Transport()
    budget = RequestBudget(10_000)
    result = _run(monkeypatch, tmp_path, plan, transport, budget=budget)

    assert plan.estimated_requests == 5 * (1 + 2)
    assert len(transport.calls) == plan.estimated_requests
    assert budget.used == plan.estimated_requests
    assert result.requests == plan.estimated_requests


def test_explicit_airport_is_fetched_alone_once_per_day(monkeypatch, tmp_path):
    plan = _prepare(destination=_greece(codes=("SKG",)))
    transport = Transport()
    _run(monkeypatch, tmp_path, plan, transport)

    alone = sorted(day for _, codes, day in transport.calls if codes == ("SKG",))
    assert alone == [FRI, SAT, SUN, MON, TUE]
    assert all(
        "SKG" not in codes for _, codes, _ in transport.calls if codes != ("SKG",)
    )


def test_every_request_holds_at_most_fourteen_airports(monkeypatch, tmp_path):
    plan = _prepare(_many(30), origins=("LCA", "PFO", "FRA", "STR"))
    transport = Transport()
    _run(monkeypatch, tmp_path, plan, transport)

    assert transport.calls
    assert all(len(o) + len(d) <= 14 and len(d) <= 10 for o, d, _ in transport.calls)
    assert all(o == ("LCA", "PFO", "FRA", "STR") for o, _, _ in transport.calls)


def test_warm_cache_sends_no_request(monkeypatch, tmp_path):
    plan = _prepare(destination=_greece(codes=("BEY",)))
    cache = Cache(directory=tmp_path / "cache", ttl=timedelta(hours=1))
    cold = _run(monkeypatch, tmp_path, plan, Transport(), cache=cache)
    transport = Transport()
    budget = RequestBudget(10_000)
    warm = _run(monkeypatch, tmp_path, plan, transport, cache=cache, budget=budget)

    assert transport.calls == []
    assert budget.used == 0
    assert warm.requests == 0
    assert [
        (entry.city.key, [(f.day, f.option) for f in entry.flights])
        for entry in warm.cities
    ] == [
        (entry.city.key, [(f.day, f.option) for f in entry.flights])
        for entry in cold.cities
    ]


def test_partly_warm_cache_sends_the_estimate_minus_its_hits(monkeypatch, tmp_path):
    cache = Cache(directory=tmp_path / "cache", ttl=timedelta(hours=1))
    first = _prepare(destination=_greece(codes=("SKG",)), end="2027-04-17")
    _run(monkeypatch, tmp_path, first, Transport(), cache=cache)
    full = _prepare(destination=_greece(codes=("SKG",)))
    transport = Transport()
    _run(monkeypatch, tmp_path, full, transport, cache=cache)

    assert len(transport.calls) == full.estimated_requests - first.estimated_requests


def test_failed_fetch_is_reported_and_the_others_are_kept(monkeypatch, tmp_path):
    plan = _prepare(destination=_greece(codes=("BEY",)))
    transport = Transport(failing=frozenset({("BEY", SAT)}))
    result = _run(monkeypatch, tmp_path, plan, transport)

    assert [(f.day, f.codes) for f in result.failures] == [(SAT, ("BEY",))]
    assert "fake outage" in result.failures[0].message
    beirut = _city(result, "Beirut")
    assert {f.day for f in beirut.flights} == {FRI, SUN, MON, TUE}
    assert _city(result, "Athens").flights


def test_budget_limit_stops_the_transport(monkeypatch, tmp_path):
    plan = _prepare(destination=_greece(codes=("BEY",)), concurrency=1)
    transport = Transport()
    result = _run(monkeypatch, tmp_path, plan, transport, budget=RequestBudget(3))

    assert len(transport.calls) == 3
    assert len(result.failures) == plan.estimated_requests - 3


# --- search: cancellation and progress --------------------------------------------------


def test_cancel_before_the_start_sends_nothing(monkeypatch, tmp_path):
    cancel = threading.Event()
    cancel.set()
    transport = Transport()

    with pytest.raises(_oneway().OnewayCancelled):
        _run(monkeypatch, tmp_path, _prepare(), transport, cancel=cancel)
    assert transport.calls == []


@pytest.mark.parametrize("concurrency", [1, 3])
def test_cancel_lets_running_fetches_end_and_starts_no_other(
    monkeypatch, tmp_path, concurrency
):
    cancel = threading.Event()
    transport = Transport(on_call=lambda _: cancel.set())
    plan = _prepare(destination=_greece(codes=("BEY", "SKG")), concurrency=concurrency)

    with pytest.raises(_oneway().OnewayCancelled):
        _run(monkeypatch, tmp_path, plan, transport, cancel=cancel)
    assert 1 <= len(transport.calls) <= concurrency
    assert len(transport.calls) < plan.estimated_requests


def test_ctrl_c_while_the_jobs_are_submitted_drops_the_queued_ones(
    monkeypatch, tmp_path
):
    """Ctrl-C before every fetch is submitted still drops the queued fetches.

    Two workers hold the first two requests, the third waits in the queue,
    and Ctrl-C arrives at the fourth submit: only the two running requests run.
    """
    gate = Gate(interrupt_at=4, running=2)
    monkeypatch.setattr(_oneway(), "ThreadPoolExecutor", gate.pool())
    transport = Transport(on_call=lambda _: gate.hold())
    plan = _prepare(destination=_greece(codes=("BEY", "SKG")), concurrency=2)

    with pytest.raises(KeyboardInterrupt):
        _run(monkeypatch, tmp_path, plan, transport)
    assert len(transport.calls) == 2


def test_cancel_with_concurrency_one_sends_exactly_one_request(monkeypatch, tmp_path):
    cancel = threading.Event()
    transport = Transport(on_call=lambda _: cancel.set())
    plan = _prepare(destination=_greece(codes=("BEY", "SKG")), concurrency=1)

    with pytest.raises(_oneway().OnewayCancelled):
        _run(monkeypatch, tmp_path, plan, transport, cancel=cancel)
    assert len(transport.calls) == 1


class Progress:
    def __init__(self):
        self.started: list[tuple[str, int]] = []
        self.updates: list[int] = []
        self.stopped = 0

    def start(self, description, total):
        self.started.append((description, total))
        return self.updates.append

    def stop(self):
        self.stopped += 1

    def discovered(self, failures):
        pass


def test_progress_counts_every_planned_fetch(monkeypatch, tmp_path):
    plan = _prepare(destination=_greece(codes=("BEY",)))
    progress = Progress()
    _run(monkeypatch, tmp_path, plan, Transport(), progress=progress)

    assert [total for _, total in progress.started] == [plan.estimated_requests]
    assert sorted(progress.updates) == list(range(1, plan.estimated_requests + 1))
    assert progress.stopped == 1


# --- Settings, failure series, origin order ----------------------------------


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("max_stops", "many", "Invalid max_stops"),
        ("cabin", "sleeper", "Invalid cabin_class"),
        ("adults", -1, "greater than or equal to 0"),
        ("adults", 0, "Total passengers must be between 1 and 9"),
        ("adults", 10, "Total passengers must be between 1 and 9"),
    ],
)
def test_invalid_settings_raise_before_any_request(monkeypatch, name, value, message):
    transport = Transport()
    use_provider(monkeypatch, transport)

    with pytest.raises(_oneway().OnewayError) as exc:
        _prepare(settings=SearchSettings(**{name: value}))

    assert name in str(exc.value)
    assert message in str(exc.value)
    assert transport.calls == []


def test_max_stops_two_plus_is_planned_as_two():
    plan = _prepare(settings=SearchSettings(max_stops="2+"))

    assert plan.settings.max_stops == "2"


def _outage(_transport):
    raise RuntimeError("offline")


def test_a_series_of_failures_aborts_and_starts_no_further_fetch(monkeypatch, tmp_path):
    plan = _prepare(
        destination=_greece(codes=("BEY",)), end="2027-04-30", concurrency=1
    )
    transport = Transport(on_call=_outage)

    with pytest.raises(_oneway().OnewayAborted, match="offline"):
        _run(monkeypatch, tmp_path, plan, transport)
    assert len(transport.calls) < plan.estimated_requests


def test_a_failure_share_above_a_tenth_aborts_after_twenty_fetches(
    monkeypatch, tmp_path
):
    plan = _prepare(
        destination=_greece(codes=("BEY",)), end="2027-04-30", concurrency=1
    )
    failing = frozenset(("BEY", day) for day in {d for d, _ in plan.fetches})
    transport = Transport(failing=failing)

    with pytest.raises(_oneway().OnewayAborted):
        _run(monkeypatch, tmp_path, plan, transport)
    assert len(transport.calls) == 20 < plan.estimated_requests


def test_the_order_of_the_origins_shares_the_cache(monkeypatch, tmp_path):
    cache = Cache(directory=tmp_path / "cache", ttl=timedelta(hours=1))
    _run(
        monkeypatch,
        tmp_path,
        _prepare(destination=_greece(codes=("BEY",))),
        Transport(),
        cache=cache,
    )
    transport = Transport()
    reversed_plan = _prepare(
        destination=_greece(codes=("BEY",)), origins=("PFO", "LCA")
    )

    _run(monkeypatch, tmp_path, reversed_plan, transport, cache=cache)

    assert transport.calls == []


@pytest.mark.parametrize(
    ("preset", "batches", "singles"),
    [
        ({"codes": ("ATH", "SKG")}, (), (("ATH",), ("SKG",))),
        (
            {"region": "weekend", "max_distance_km": 1000, "added_codes": ("BEY",)},
            (("CIA", "FCO"),),
            (("BEY",),),
        ),
    ],
)
def test_configured_destination_fetches_preset_codes_separately(
    tmp_path, preset, batches, singles
):
    from flight_search.destinations import DestinationChoice

    plan = _prepare(
        start=FRI.isoformat(),
        end=FRI.isoformat(),
        destination=BrowserDestinationChoice(
            configured_default=DestinationChoice(**preset)
        ),
        concurrency=1,
    )
    calls = []

    def transport(origins, destinations, day, restrictions, settings):
        calls.append((day, destinations))
        return []

    _oneway().run_oneway(
        plan,
        cache=Cache(tmp_path, timedelta(0)),
        budget=RequestBudget(None),
        transport=transport,
    )

    assert plan.batches == batches
    assert calls == [(FRI, codes) for codes in (*batches, *singles)]


def test_a_deep_search_refetches_only_the_days_no_single_fetch_brought(
    monkeypatch, tmp_path
):
    # A successful single fetch of the search counts; a failed one and a
    # batched one do not.
    from flight_search.airports import build_city_groups
    from flight_search.deep_search import OnewayDeepSearch, plan_deep_search

    plan = _prepare(destination=_greece(codes=("SKG",)))
    result = _run(monkeypatch, tmp_path, plan, Transport(failing={("SKG", SAT)}))
    city = {c.display: c.key for c in build_city_groups(plan.destinations)}

    alone = plan_deep_search(result, plan, city["Thessaloniki"], "all")
    batched = plan_deep_search(result, plan, city["Athens"], "all")
    assert isinstance(alone, OnewayDeepSearch)
    assert isinstance(batched, OnewayDeepSearch)

    assert alone.fetches == ((SAT, "SKG"),)
    assert batched.fetches == tuple((day, "ATH") for day in plan.days)
