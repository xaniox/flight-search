"""Google Flights market (country) codes and names.

The vendored CSV is generated from SearchApi's ``gl`` parameter documentation by
``scripts/refresh_markets.py``. Each row is a two-letter market code and its
English country name.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

DATA_PACKAGE = "flight_search.data"
MARKETS_FILE = "markets.csv"
MARKETS_SOURCE = "https://www.searchapi.io/docs/parameters/google-travel/gl.json"
MARKETS_RETRIEVED = "2026-12-04"


@dataclass(frozen=True, slots=True)
class Market:
    code: str
    name: str


def _malformed(detail: str) -> ValueError:
    return ValueError(f"Malformed market row in {MARKETS_FILE}: {detail}")


@lru_cache(maxsize=1)
def load_markets() -> tuple[Market, ...]:
    """Read the vendored Google Flights market snapshot."""
    text = (
        resources.files(DATA_PACKAGE).joinpath(MARKETS_FILE).read_text(encoding="utf-8")
    )
    markets: list[Market] = []
    seen: set[str] = set()
    for row in csv.DictReader(text.splitlines()):
        code = row.get("code") or ""
        name = row.get("name") or ""
        if len(code) != 2 or not code.isalpha() or not code.isupper():
            raise _malformed(f"invalid code {code!r}")
        if code in seen:
            raise _malformed(f"duplicate code {code!r}")
        if not name.strip():
            raise _malformed(f"missing name for {code!r}")
        seen.add(code)
        markets.append(Market(code=code, name=name))
    markets.sort(key=lambda market: market.name.casefold())
    return tuple(markets)
