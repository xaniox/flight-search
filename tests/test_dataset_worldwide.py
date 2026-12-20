"""The shipped dataset is worldwide; the region europe within it."""

from search_inputs import KARLSRUHE

from flight_search.airports import build_city_groups, load_airports
from flight_search.config import EUROPE
from flight_search.destinations import DestinationChoice, in_region, select_destinations


def _codes(airports) -> set[str]:
    return {a.iata for a in airports}


def test_shipped_dataset_contains_the_aegean_and_tel_aviv_codes():
    codes = _codes(load_airports(include_small=True))
    assert {"RHO", "KGS", "LCA", "PFO", "TFS", "TLV"} <= codes


def test_europe_contains_the_missing_aegean_destinations():
    region = _codes(
        a
        for a in load_airports(include_small=True)
        if in_region(a, EUROPE, center=KARLSRUHE)
    )
    assert {"RHO", "KGS", "LCA", "PFO", "TFS"} <= region


def test_europe_excludes_tel_aviv_and_new_york():
    airports = load_airports(include_small=True)
    codes = _codes(airports)
    assert {"TLV", "JFK"} <= codes
    region = _codes(a for a in airports if in_region(a, EUROPE, center=KARLSRUHE))
    assert "TLV" not in region
    assert "JFK" not in region


def test_the_shipped_dataset_knows_every_code_of_europe():
    """Else every search of europe warns about an unknown code (ADR 0016)."""
    selection = select_destinations(
        DestinationChoice(regions={"europe": EUROPE}),
        airports=load_airports(include_small=True),
        center=KARLSRUHE,
    )
    assert selection.warnings == ()


def test_tenerife_metro_group_holds_tfs():
    groups = {g.key: g for g in build_city_groups(load_airports(include_small=True))}
    assert "TFS" in groups["metro:tenerife"].codes
