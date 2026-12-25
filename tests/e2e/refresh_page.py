"""Refreshing the stale prices of a city in browser tests.

The cache must be on (fixture ``app_options`` of ``conftest.py``).
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import replace
from datetime import date
from pathlib import Path

from cache_db import age
from fake_flights import fake_detail_results
from local_test_server import FlightGates
from playwright.sync_api import Locator, Page
from results_page import search

# What each flight out costs less once ``changed_flights`` answers.
DISCOUNT = 6


def stale_search(
    page: Page, app_url: str, cache_dir: Path, *, oneway: bool = False
) -> None:
    """Show results whose prices are all two days old."""
    search(page, app_url, oneway=oneway)
    age(cache_dir)
    search(page, app_url, oneway=oneway)


def changed_flights(gone: Collection[date], gates: FlightGates, asked: list):
    """Google's answer after the search, for ``use_provider``: every flight out
    is cheaper, those of the days ``gone`` are missing. ``asked`` collects the
    days of the requests, and ``gates`` can hold them."""

    def answer(origins, destinations, day, *args, **kwargs):
        asked.append(day)
        gates.wait_for_fetch(destinations)
        options = fake_detail_results(origins, destinations, day, *args, **kwargs)
        if "FRA" not in origins:
            return options
        if day in gone:
            return []
        return [replace(option, price=option.price - DISCOUNT) for option in options]

    return answer


def stale_mark(group: Locator) -> Locator:
    """The button in the head of a city that counts its stale prices."""
    return group.get_by_role("button", name=re.compile(r"^\d+ stale prices? of "))


def refresh_question(page: Page, city: str) -> Locator:
    """The question under the head of the city before its refresh starts."""
    return page.get_by_role(
        "group", name=re.compile(rf"^Refresh \d+ stale prices? of {city}\?$")
    )


def start_button(question: Locator) -> Locator:
    return question.get_by_role("button", name=re.compile("^Refresh · "))


def refresh_notice(page: Page, city: str) -> Locator:
    """The notice of the city's refresh: its progress, then its outcome."""
    return page.get_by_role("group").filter(
        has_text=re.compile(rf"^\s*{city} · Refresh")
    )
