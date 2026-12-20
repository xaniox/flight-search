"""An unknown airport, country or continent code warns and selects nothing.

One rule for every source (ADR 0016): a code the snapshot does not know,
small airports included, gives a warning per run and the rest of the choice
is searched. Only unknown codes select no airport, not every airport.
"""

from __future__ import annotations

from datetime import date

import pytest
from airport_factory import airport
from search_inputs import KARLSRUHE

from flight_search import cli
from flight_search.config import Region
from flight_search.destinations import DestinationChoice, select_destinations

AIRPORTS = (
    airport("FRA", "DE", "EU"),
    airport("AMS", "NL", "EU"),
    airport("LIS", "PT", "EU", lat=38.77, lon=-9.13),
    # The only airport of LU and of OC is small.
    airport("SML", "LU", "OC", type="small_airport"),
)


@pytest.fixture(autouse=True)
def fake_airports(monkeypatch):
    monkeypatch.setattr(cli, "load_airports", lambda include_small=False: AIRPORTS)


# A code that looks like Rich markup is printed as it is, not parsed.
@pytest.mark.parametrize(
    ("option", "code", "warning"),
    [
        ("--dest", "ZZZ", "Unknown or unsupported destination code: ZZZ"),
        ("--countries", "[/x]", "Unknown country code: [/X]"),
    ],
    ids=["dest", "markup-like-country"],
)
def test_roundtrip_unknown_code_ends_with_exit_2_and_no_destination_message(
    capsys, monkeypatch, option, code, warning
):
    start = date(2026, 12, 4)

    class FixedDate(date):
        @classmethod
        def today(cls):
            return start

    monkeypatch.setattr(cli, "date", FixedDate)
    exit_code = cli.main(
        [
            "roundtrip",
            "--start",
            start.isoformat(),
            "--end",
            "2026-12-20",
            "--origin",
            "FRA",
            option,
            code,
        ]
    )
    err = " ".join(capsys.readouterr().err.split())
    assert exit_code == 2
    assert warning in err
    assert "No destination airports selected." in err


@pytest.mark.parametrize(
    ("option", "warning"),
    [
        ("--dest", "Unknown or unsupported destination code: UK"),
        ("--countries", "Unknown country code: UK"),
    ],
)
def test_airports_lists_no_airport_for_an_unknown_code_and_warns(
    capsys, option, warning
):
    assert cli.main(["airports", option, "UK"]) == 0
    captured = capsys.readouterr()
    assert "0 airports" in captured.out
    assert not {a.iata for a in AIRPORTS} & set(captured.out.split())
    assert warning in captured.err


ONLY_PT = frozenset({"PT"})


@pytest.mark.parametrize(
    ("choice", "warnings"),
    [
        (
            DestinationChoice(countries=ONLY_PT, codes=("ZZZ", "YYY")),
            (
                "Unknown or unsupported destination code: ZZZ",
                "Unknown or unsupported destination code: YYY",
            ),
        ),
        (
            DestinationChoice(countries=frozenset({"UK", "PT"})),
            ("Unknown country code: UK",),
        ),
        (
            DestinationChoice(regions={"x": Region(countries=frozenset({"UK", "PT"}))}),
            ("Unknown country code: UK",),
        ),
        (
            DestinationChoice(
                regions={"x": Region(continents=frozenset({"EUR"}), countries=ONLY_PT)}
            ),
            ("Unknown continent code: EUR",),
        ),
        (
            DestinationChoice(
                regions={"x": Region(countries=ONLY_PT, airports=("ZZZ",))}
            ),
            ("Unknown or unsupported destination code: ZZZ",),
        ),
        (
            DestinationChoice(countries=ONLY_PT, exclude_countries=frozenset({"UK"})),
            ("Unknown country code: UK",),
        ),
        (
            DestinationChoice(countries=ONLY_PT, exclude_codes=frozenset({"ZZZ"})),
            ("Unknown or unsupported destination code: ZZZ",),
        ),
    ],
    ids=[
        "codes",
        "country",
        "region-country",
        "region-continent",
        "region-airport",
        "excluded-country",
        "excluded-airport",
    ],
)
def test_an_unknown_code_warns_and_the_rest_is_selected(choice, warnings):
    selection = select_destinations(choice, airports=AIRPORTS, center=KARLSRUHE)
    assert [a.iata for a in selection.destinations] == ["LIS"]
    assert selection.warnings == warnings


def test_a_code_known_only_through_a_small_airport_does_not_warn():
    choice = DestinationChoice(
        countries=frozenset({"LU"}),
        regions={"x": Region(continents=frozenset({"OC"}))},
    )
    selection = select_destinations(choice, airports=AIRPORTS, center=KARLSRUHE)
    assert selection.destinations == ()
    assert selection.warnings == ()
