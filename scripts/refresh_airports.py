"""Regenerate the vendored airport snapshot from OurAirports.

The snapshot keeps scheduled-service airports worldwide; regions are applied
at runtime (``destinations.in_region``).

Usage:
    uv run python scripts/refresh_airports.py [--url URL]
"""

from __future__ import annotations

import argparse
import csv
import io
import urllib.request
from pathlib import Path

from flight_search import fli_api
from flight_search.config import MEDIUM_LARGE

DEFAULT_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"

FIELDS = (
    "iata",
    "name",
    "municipality",
    "iso_country",
    "type",
    "continent",
    "latitude_deg",
    "longitude_deg",
)


def dataset_path() -> Path:
    return (
        Path(__file__).resolve().parents[1]
        / "src"
        / "flight_search"
        / "data"
        / "airports.csv"
    )


def fetch_ourairports(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "flight-search/0.1"})
    with urllib.request.urlopen(request, timeout=90) as response:
        return response.read().decode("utf-8")


def build_rows(text: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    known = fli_api.known_airports()
    reader = csv.DictReader(io.StringIO(text))
    for record in reader:
        if record.get("scheduled_service") != "yes":
            continue
        if record.get("type") not in {
            "large_airport",
            "medium_airport",
            "small_airport",
        }:
            continue
        code = (record.get("iata_code") or "").strip().upper()
        if not code or code in seen:
            continue
        if code not in known:
            # fli cannot query airports missing from its enum.
            continue
        seen.add(code)
        rows.append(
            {
                "iata": code,
                "name": record.get("name", ""),
                "municipality": record.get("municipality", ""),
                "iso_country": (record.get("iso_country") or "").upper(),
                "type": record.get("type", ""),
                "continent": record.get("continent", ""),
                "latitude_deg": record.get("latitude_deg", ""),
                "longitude_deg": record.get("longitude_deg", ""),
            }
        )
    rows.sort(key=lambda row: row["iata"])
    return rows


def write_rows(rows: list[dict[str, str]], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    args = parser.parse_args(argv)

    rows = build_rows(fetch_ourairports(args.url))
    path = write_rows(rows, dataset_path())
    medium_large = sum(1 for row in rows if row["type"] in MEDIUM_LARGE)
    small = sum(1 for row in rows if row["type"] == "small_airport")
    print(
        f"Wrote {len(rows)} airports ({medium_large} medium/large, {small} small) "
        f"to {path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
