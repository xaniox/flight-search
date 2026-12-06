"""Regenerate the vendored Google Flights market snapshot.

Usage:
    uv run python scripts/refresh_markets.py [--url URL]
"""

from __future__ import annotations

import argparse
import csv
import json
import urllib.request
from pathlib import Path

DEFAULT_URL = "https://www.searchapi.io/docs/parameters/google-travel/gl.json"
FIELDS = ("code", "name")


def dataset_path() -> Path:
    return (
        Path(__file__).resolve().parents[1]
        / "src"
        / "flight_search"
        / "data"
        / "markets.csv"
    )


def fetch_markets(url: str, timeout: int = 30) -> list[dict[str, str]]:
    request = urllib.request.Request(url, headers={"User-Agent": "flight-search/0.1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def build_rows(markets: list[dict[str, str]]) -> list[dict[str, str]]:
    by_code: dict[str, str] = {}
    for market in markets:
        code = (market.get("gl") or "").strip().upper()
        name = (market.get("country") or "").strip()
        if not code or code in by_code:
            continue
        by_code[code] = name
    codes = sorted(by_code, key=lambda code: by_code[code].casefold())
    return [{"code": code, "name": by_code[code]} for code in codes]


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

    rows = build_rows(fetch_markets(args.url))
    path = write_rows(rows, dataset_path())
    print(f"Wrote {len(rows)} markets to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
