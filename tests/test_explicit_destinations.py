"""Round trips fetch explicitly chosen destination airports alone (K4).

LOG-DECISION-41: explicit airports are fetched one by one per date and
direction, broad destinations stay in batches without them. Confirmation
reuses the successful single fetches of discovery, also with the cache off,
and fetches only the still needed airports of a mixed city.
LOG-DECISION-99: codes given with ``--dest`` count as explicit.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from airport_factory import airport
from fake_flights import fake_detail_results
from test_search import DESTINATIONS, HOME, PAIRS, _count_leg_fetches, _request

from flight_search import fli_api
from flight_search.airports import AirportInfo
from flight_search.cache import Cache
from flight_search.candidates import request_estimate
from flight_search.destinations import BrowserDestinationChoice, DestinationChoice
from flight_search.fli_api import RequestBudget

# DESTINATIONS: Barcelona metro (BCN, GRO, REU), Lisbon (LIS), Palma (PMI);
# PAIRS: two depart and two return dates; batches of three.
DATES = 4  # distinct departure plus return dates of PAIRS


def _search(monkeypatch, tmp_path, *, progress=None, **changes):
    from flight_search.search import run_search

    monkeypatch.setattr(fli_api, "_search_results", fake_detail_results)
    budget = RequestBudget(1000)
    # ttl 0: the disk cache is off, every fetch costs one request.
    cache = Cache(directory=tmp_path, ttl=timedelta(0))
    result = run_search(
        _request(**changes), cache=cache, budget=budget, progress=progress
    )
    return result, budget, cache


def _by_day(fetches):
    grouped: dict[tuple[date, str], list[tuple[str, ...]]] = {}
    for codes, day, direction in fetches:
        grouped.setdefault((day, direction), []).append(codes)
    return grouped


# --- LOG-DECISION-41: discovery ------------------------------------------------


def test_discovery_fetches_explicit_airports_alone_and_batches_the_rest(
    monkeypatch, tmp_path
):
    fetches = _count_leg_fetches(monkeypatch)

    _search(monkeypatch, tmp_path, explicit=frozenset({"LIS", "PMI"}), max_candidates=0)

    grouped = _by_day(fetches)
    assert len(grouped) == DATES
    for codes in grouped.values():
        assert sorted(codes) == [("BCN", "GRO", "REU"), ("LIS",), ("PMI",)]


def test_explicit_airports_leave_the_batches_so_they_shrink(monkeypatch, tmp_path):
    fetches = _count_leg_fetches(monkeypatch)

    _search(monkeypatch, tmp_path, explicit=frozenset({"GRO"}), max_candidates=0)

    for codes in _by_day(fetches).values():
        assert sorted(codes) == [("BCN", "LIS", "PMI"), ("GRO",), ("REU",)]


def test_discovery_progress_counts_batches_and_single_fetches(monkeypatch, tmp_path):
    totals = {}

    class Progress:
        def start(self, description, total):
            totals[description] = total
            return lambda done: None

        def stop(self):
            pass

        def discovered(self, failures):
            pass

    _search(
        monkeypatch,
        tmp_path,
        progress=Progress(),
        explicit=frozenset({"LIS", "PMI"}),
        max_candidates=0,
    )

    assert totals["Pricing destinations"] == DATES * (1 + 2)


# --- LOG-DECISION-41: confirmation ---------------------------------------------


def test_confirmation_reuses_single_fetches_with_the_cache_off(monkeypatch, tmp_path):
    fetches = _count_leg_fetches(monkeypatch)
    explicit = frozenset(a.iata for a in DESTINATIONS)

    result, budget, _ = _search(monkeypatch, tmp_path, explicit=explicit)

    assert result.shortlist
    assert all(len(codes) == 1 for codes, _, _ in fetches)
    assert len(fetches) == DATES * len(DESTINATIONS)
    assert budget.used == DATES * len(DESTINATIONS)
    for candidate in result.shortlist:
        for key in (
            (candidate.city.key, candidate.pair.depart, "out"),
            (candidate.city.key, candidate.pair.ret, "ret"),
        ):
            assert result.options[key]
    assert result.itineraries()


def test_confirmation_fetches_only_the_broad_airports_of_a_mixed_city(
    monkeypatch, tmp_path
):
    fetches = _count_leg_fetches(monkeypatch)

    result, _, _ = _search(monkeypatch, tmp_path, explicit=frozenset({"GRO", "LIS"}))

    singles = [codes for codes, _, _ in fetches if codes == ("GRO",)]
    assert len(singles) == DATES
    discovery = DATES * 3
    confirmation = fetches[discovery:]
    assert confirmation
    assert all(
        "GRO" not in codes and "LIS" not in codes for codes, _, _ in confirmation
    )
    barcelona = [c for c in result.shortlist if "GRO" in c.city.codes]
    assert barcelona
    for candidate in barcelona:
        day = candidate.pair.depart
        assert (("BCN", "REU"), day, "out") in [
            (tuple(sorted(codes)), d, direction) for codes, d, direction in confirmation
        ]
        merged = result.options[(candidate.city.key, day, "out")]
        assert {option.destination for option in merged} >= {"BCN", "GRO", "REU"}


def test_confirmation_fetches_an_explicit_airport_whose_single_fetch_failed(
    monkeypatch, tmp_path
):
    failing_day = PAIRS[0].depart

    def detail_results(origins, destinations, travel_date, *args, **kwargs):
        if list(destinations) == ["GRO"] and travel_date == failing_day:
            raise RuntimeError("fake outage of the GRO single fetch")
        return fake_detail_results(origins, destinations, travel_date, *args, **kwargs)

    fetches = _count_leg_fetches(monkeypatch)
    from flight_search.search import run_search

    monkeypatch.setattr(fli_api, "_search_results", detail_results)
    result = run_search(
        _request(explicit=frozenset({"GRO"})),
        cache=Cache(directory=tmp_path, ttl=timedelta(0)),
        budget=RequestBudget(1000),
    )

    assert result.failures
    barcelona = [
        c
        for c in result.shortlist
        if "GRO" in c.city.codes and c.pair.depart == failing_day
    ]
    assert barcelona
    confirmation = fetches[DATES * 3 :]
    out_codes = [
        set(codes)
        for codes, day, direction in confirmation
        if day == failing_day and direction == "out" and "BCN" in codes
    ]
    assert {"BCN", "GRO", "REU"} in out_codes


def test_fetch_unconfirmed_reuses_single_fetches_without_a_request(
    monkeypatch, tmp_path
):
    from flight_search.search import add_confirmed, fetch_unconfirmed, missing_fetches

    fetches = _count_leg_fetches(monkeypatch)
    searched, _, cache = _search(
        monkeypatch, tmp_path, explicit=frozenset({"LIS"}), per_city=1
    )
    lisbon = next(c.city.key for c in searched.candidates if c.city.codes == ("LIS",))
    # A search confirms every pair of a city of explicit airports by itself
    # (load_known); without its keys the result asks fetch_unconfirmed for them.
    result = replace(
        searched,
        options={key: v for key, v in searched.options.items() if key[0] != lisbon},
    )
    following = [c for c in result.candidates if c.city.key == lisbon][:1]
    assert following

    assert missing_fetches(result, following) == []
    fetches.clear()
    fetched = fetch_unconfirmed(
        result, following, cache=cache, budget=RequestBudget(1000)
    )
    more = add_confirmed(result, following, fetched)

    assert fetches == []
    candidate = following[0]
    assert set(fetched) == {
        (lisbon, candidate.pair.depart, "out"),
        (lisbon, candidate.pair.ret, "ret"),
    }
    assert more.options[(lisbon, candidate.pair.depart, "out")]
    assert more.options[(lisbon, candidate.pair.ret, "ret")]


# --- LOG-DECISION-41: estimate -------------------------------------------------


def test_estimate_counts_single_fetches_and_confirmations_of_broad_cities():
    # 4 home airports: batches of 10; 7 broad airports form one batch.
    assert (
        request_estimate(
            tuple("ABCDEFGHIJ"),
            2,
            2,
            home_airports=4,
            max_candidates=5,
            explicit=tuple("HIJ"),
        )
        == 4 * (1 + 3) + 2 * 5
    )


def test_estimate_of_only_explicit_airports_has_no_confirmation_fetches():
    assert (
        request_estimate(
            tuple("HIJ"), 2, 2, home_airports=4, max_candidates=5, explicit=tuple("HIJ")
        )
        == 4 * 3
    )


def test_estimate_matches_the_requests_of_an_all_explicit_cold_run(
    monkeypatch, tmp_path
):
    explicit = frozenset(a.iata for a in DESTINATIONS)

    _, budget, _ = _search(monkeypatch, tmp_path, explicit=explicit)

    assert budget.used == request_estimate(
        explicit,
        2,
        2,
        home_airports=len(HOME),
        batch_size=3,
        max_candidates=60,
        explicit=explicit,
    )


def test_estimate_without_explicit_airports_is_unchanged():
    # Parent formula: (8 + 16) * ceil(639 / 10) + 2 * 60 = 1656.
    codes = [f"D{index:03d}" for index in range(639)]
    assert request_estimate(codes, 8, 16, home_airports=4, max_candidates=60) == 1656


# --- LOG-DECISION-42 / LOG-DECISION-99: which airports are explicit ------------

TODAY = date(2026, 12, 1)
LISBON = AirportInfo(
    "LIS", "Lisbon Airport", "Lisbon", "PT", "large_airport", "EU", 38.77, -9.13
)
PORTO = airport("OPO", "PT", "EU", municipality="Porto", lat=41.24, lon=-8.68)
MADRID = airport("MAD", "ES", "EU", municipality="Madrid", lat=40.47, lon=-3.56)
CATALOGUE = (LISBON, PORTO, MADRID)


def _plan(destination, **changes):
    from test_roundtrip import roundtrip_query

    from flight_search.roundtrip import prepare_roundtrip

    query = replace(
        roundtrip_query(max_requests=1000), destination=destination, **changes
    )
    return prepare_roundtrip(query, today=TODAY, airport_loader=lambda **_: CATALOGUE)


def test_added_codes_join_the_countries_and_are_explicit():
    plan = _plan(DestinationChoice(countries=frozenset({"PT"}), added_codes=("MAD",)))

    assert {a.iata for a in plan.request.destinations} == {"LIS", "OPO", "MAD"}
    assert plan.request.explicit == frozenset({"MAD"})
    # 1 home: batches of 10; 2 depart + 2 return dates; 3 candidates.
    assert plan.estimated_requests == 4 * (1 + 1) + 2 * 3


def test_an_added_code_inside_a_country_is_kept_once_and_fetched_alone():
    plan = _plan(DestinationChoice(countries=frozenset({"PT"}), added_codes=("LIS",)))

    assert sorted(a.iata for a in plan.request.destinations) == ["LIS", "OPO"]
    assert plan.request.explicit == frozenset({"LIS"})


def test_unknown_and_excluded_added_codes_are_not_explicit():
    plan = _plan(
        DestinationChoice(
            countries=frozenset({"PT"}),
            added_codes=("MAD", "ZZZ"),
            exclude_codes=frozenset({"MAD"}),
        )
    )

    assert "MAD" not in {a.iata for a in plan.request.destinations}
    assert plan.request.explicit == frozenset()
    assert "Unknown or unsupported destination code: ZZZ" in plan.warnings


def test_added_codes_survive_excluded_countries():
    plan = _plan(
        DestinationChoice(
            countries=frozenset({"PT"}),
            added_codes=("MAD",),
            exclude_countries=frozenset({"ES"}),
        )
    )

    assert "MAD" in {a.iata for a in plan.request.destinations}


def test_dest_codes_are_explicit():
    # LOG-DECISION-99: existing --dest calls are fetched one by one as well.
    plan = _plan(DestinationChoice(codes=("LIS", "OPO")))

    assert plan.request.explicit == frozenset({"LIS", "OPO"})
    assert plan.estimated_requests == 4 * 2


def test_broad_choices_have_no_explicit_airports():
    plan = _plan(DestinationChoice(countries=frozenset({"PT", "ES"})))
    browser = _plan(BrowserDestinationChoice(countries=frozenset({"PT"})))

    assert plan.request.explicit == frozenset()
    assert browser.request.explicit == frozenset()
    assert plan.estimated_requests == request_estimate(
        tuple("ABC"), 2, 2, home_airports=1, max_candidates=3
    )
