"""Destination selection without argparse: the union of regions, countries and
airports (ADR 0016)."""

from __future__ import annotations

import ast
import importlib
import inspect

import pytest
from airport_factory import airport
from search_inputs import KARLSRUHE

from flight_search.config import EUROPE, Coordinate, Region
from flight_search.destinations import (
    DestinationChoice,
    UnknownRegionError,
    resolve_regions,
    select_destinations,
)

# AMS (EU) and IST (TR/AS) lie inside europe, TLV (IL/AS) and LED (RU/AS)
# outside; all four are near Karlsruhe. LIS and MAD are inside europe but
# beyond 1200 km. SML is a small airport near Karlsruhe.
AIRPORTS = (
    airport("AMS", "NL", "EU"),
    airport("IST", "TR", "AS"),
    airport("LED", "RU", "AS"),
    airport("LIS", "PT", "EU", lat=38.77, lon=-9.13),
    airport("MAD", "ES", "EU", lat=40.47, lon=-3.56),
    airport("TLV", "IL", "AS"),
    airport("SML", "NL", "EU", type="small_airport"),
)


def _selection(**choice):
    return select_destinations(
        DestinationChoice(**choice), airports=AIRPORTS, center=KARLSRUHE
    )


def _codes(**choice):
    return {a.iata for a in _selection(**choice).destinations}


def test_regions_countries_and_codes_unite():
    selection = _selection(
        regions={"near": Region(within_km=1200.0)},
        countries=frozenset({"PT"}),
        codes=("TLV", "XXX"),
    )

    assert [a.iata for a in selection.destinations] == [
        "AMS",
        "IST",
        "LED",
        "LIS",
        "TLV",
    ]
    assert selection.explicit == frozenset({"TLV"})
    assert selection.warnings == ("Unknown or unsupported destination code: XXX",)


def test_an_empty_choice_selects_nothing():
    assert _codes() == set()


def test_europe_takes_its_continent_and_its_countries():
    assert _codes(regions={"europe": EUROPE}) == {"AMS", "IST", "LIS", "MAD"}


@pytest.mark.parametrize(
    ("broad", "expected"),
    [
        ({"countries": frozenset({"NL", "RU"})}, {"AMS", "LED"}),
        (
            {"regions": {"own": Region(countries=frozenset({"NL", "RU"}))}},
            {"AMS", "LED"},
        ),
        (
            {"regions": {"near": Region(within_km=500.0)}},
            {"AMS", "IST", "LED", "TLV"},
        ),
        (
            {"regions": {"own": Region(continents=frozenset({"EU"}))}},
            {"AMS", "LIS", "MAD"},
        ),
    ],
    ids=["countries", "region-countries", "within-km", "region-continents"],
)
def test_broad_choices_draw_from_the_pool(broad, expected):
    """Small airports count only with include_small, excluded countries never;
    airports named by code, directly or by a region, come from the whole
    snapshot."""
    everywhere = frozenset({"NL", "RU", "TR", "IL", "PT", "ES"})
    named_by_region = {
        **broad.get("regions", {}),
        "named": Region(airports=("SML", "LED")),
    }

    assert _codes(**broad) == expected
    assert _codes(**broad, include_small=True) == expected | {"SML"}
    assert _codes(**broad, exclude_countries=everywhere) == set()
    assert _codes(**broad, codes=("SML", "LED"), exclude_countries=everywhere) == {
        "SML",
        "LED",
    }
    assert _codes(
        **{**broad, "regions": named_by_region}, exclude_countries=everywhere
    ) == {"SML", "LED"}


def test_within_km_is_measured_from_the_centre():
    lisbon = Coordinate(38.77, -9.13)
    selection = select_destinations(
        DestinationChoice(regions={"near": Region(within_km=100.0)}),
        airports=AIRPORTS,
        center=lisbon,
    )

    assert [a.iata for a in selection.destinations] == ["LIS"]


def test_exclude_codes_are_removed_from_every_part():
    selection = _selection(
        regions={"europe": EUROPE},
        countries=frozenset({"IL"}),
        codes=("LED", "AMS"),
        exclude_codes=frozenset({"AMS", "LIS", "TLV"}),
    )

    assert [a.iata for a in selection.destinations] == ["IST", "LED", "MAD"]
    assert selection.explicit == frozenset({"LED"})


def test_resolve_regions_keeps_the_order_and_names_the_known_regions():
    known = {"europe": EUROPE, "near": Region(within_km=1200.0)}

    assert list(resolve_regions(["near", "europe"], known)) == ["near", "europe"]
    with pytest.raises(UnknownRegionError) as error:
        resolve_regions(["europe", "nowhere"], known)
    assert str(error.value) == "Unknown region nowhere. Known regions: europe, near."


def test_destinations_module_imports_no_argparse():
    destinations = importlib.import_module("flight_search.destinations")

    tree = ast.parse(inspect.getsource(destinations))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported.add(node.module.split(".")[0])
    assert "argparse" not in imported
