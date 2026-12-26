"""The airports the tool ships and the cities it makes of them
(docs/behaviour.md, Airport data; ADR 0008).

The first tests run on the shipped data.
"""

from __future__ import annotations

import csv
import importlib.util
import io
from pathlib import Path

import pytest
from airport_factory import airport
from cli_runs import run_json, run_printed, weekend_args

from flight_search import cli
from flight_search.airports import load_airports


@pytest.fixture
def shipped(cache_dir, monkeypatch):
    """The offline command line over the shipped airports."""
    monkeypatch.setattr(cli, "load_airports", load_airports)
    return cache_dir


def test_europe_holds_its_neighbours_and_every_island_of_its_countries(shipped, capsys):
    """Europe is the continent EU plus whole countries: Turkey and the
    Caucasus, all of North Africa, and Greece, Cyprus, Spain and Portugal
    whatever the continent of their islands. The data knows each of its codes;
    else every search of europe would warn."""
    code, out, err = run_printed(
        capsys, "airports", "--region", "europe", "--include-small"
    )

    assert (code, err) == (0, "")
    codes = {line.split()[0] for line in out.splitlines() if line.strip()}
    continent = {"FRA", "LED"}
    turkey_and_caucasus = {"IST", "SAW", "TBS", "GYD", "EVN"}
    north_africa = {"CMN", "ALG", "TUN", "MJI", "CAI", "EUN"}
    islands = {"LCA", "ECN", "RHO", "TFS", "FNC", "PDL"}
    assert continent | turkey_and_caucasus | north_africa | islands <= codes
    outside = {"TLV", "JFK", "VVO"}
    assert outside <= {known.iata for known in load_airports()}
    assert not outside & codes


def test_airports_carry_the_common_names_of_their_cities(shipped, capsys):
    """OurAirports names the municipality of the runway, which few know. The
    small airport of Naxos counts as origin and as destination."""
    names = {"ATH": "Athens", "ZAG": "Zagreb", "GMZ": "La Gomera", "JNX": "Naxos"}
    dest = ("--dest", ",".join(names))

    code, out, err = run_printed(capsys, "airports", *dest)
    assert (code, err) == (0, "")
    rows = [line.split(maxsplit=1) for line in out.splitlines()[2:]]
    assert {iata: rest.startswith(names[iata]) for iata, rest in rows} == dict.fromkeys(
        names, True
    )

    found = run_json(capsys, shipped, *weekend_args("oneway", *dest))
    assert {
        code: hit["city"]
        for hit in found["best_per_city"]
        for code in hit["city_codes"]
    } == names

    code, _, err = run_printed(
        capsys, *weekend_args("roundtrip", *dest, "--dry-run", origin="JNX")
    )
    assert code == 0
    assert "warning" not in err


def test_airports_of_one_city_are_one_destination(cache_dir, capsys, monkeypatch):
    """The curated metros, and namesakes at most 100 km apart; Portland in
    Oregon and Portland in Maine are two cities."""
    airports = (
        airport("BCN", "ES", municipality="Barcelona"),
        airport("GRO", "ES", municipality="Girona"),
        airport("KEF", "IS", municipality="Reykjavík", lat=63.985, lon=-22.606),
        airport("RKV", "IS", municipality="Reykjavík", lat=64.129, lon=-21.938),
        airport("PDX", "US", municipality="Portland", lat=45.59, lon=-122.60),
        airport("PWM", "US", municipality="Portland", lat=43.65, lon=-70.31),
        airport("LIS", "PT", municipality=""),
    )
    monkeypatch.setattr(cli, "load_airports", lambda: airports)

    found = run_json(
        capsys, cache_dir, *weekend_args("oneway", "--countries", "ES,IS,US,PT")
    )

    assert {(hit["city"], *hit["city_codes"]) for hit in found["best_per_city"]} == {
        ("Barcelona", "BCN", "GRO"),
        ("Reykjavík", "KEF", "RKV"),
        ("Portland", "PDX"),
        ("Portland", "PWM"),
        ("LIS Airport", "LIS"),
    }


# --- scripts/refresh_airports.py ----------------------------------------------

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "refresh_airports.py"

HEADER = (
    "iata_code,name,municipality,iso_country,type,continent,"
    "latitude_deg,longitude_deg,scheduled_service"
)
TLV = "TLV,Ben Gurion,Tel Aviv,IL,large_airport,AS,32.0114,34.8867,yes"
JFK = "JFK,John F Kennedy,New York,US,large_airport,NA,40.6398,-73.7789,yes"
RHO = "RHO,Diagoras,Rodes,GR,small_airport,EU,36.4054,28.0862,yes"


def test_refresh_keeps_the_scheduled_airports_worldwide_that_google_knows(
    monkeypatch, tmp_path
):
    source = [
        HEADER,
        *(TLV, JFK, RHO),
        # Not scheduled, a heliport, no code, a code fli does not know, a repeat.
        "BCN,Prat,Barcelona,ES,large_airport,EU,41.3,2.1,no",
        "LIS,Portela,Lisbon,PT,heliport,EU,38.8,-9.1,yes",
        ",No Code Field,Nowhere,US,large_airport,NA,1.0,1.0,yes",
        "ZZZ,Nowhere,Nowhere,US,large_airport,NA,1.0,1.0,yes",
        "JFK,Second JFK,Elsewhere,US,medium_airport,NA,1.0,1.0,yes",
    ]
    target = tmp_path / "data" / "airports.csv"
    spec = importlib.util.spec_from_file_location("refresh_airports", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(script, "dataset_path", lambda: target)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_a, **_k: io.BytesIO("\n".join(source).encode()),
    )

    assert script.main([]) == 0
    with target.open(encoding="utf-8", newline="") as written:
        rows = [list(row.values()) for row in csv.DictReader(written)]
    # Sorted by code, with the columns the tool reads.
    assert rows == [
        ["JFK", "John F Kennedy", "New York", "US", "large_airport", "NA"]
        + ["40.6398", "-73.7789"],
        ["RHO", "Diagoras", "Rodes", "GR", "small_airport", "EU", "36.4054", "28.0862"],
        ["TLV", "Ben Gurion", "Tel Aviv", "IL", "large_airport", "AS"]
        + ["32.0114", "34.8867"],
    ]
