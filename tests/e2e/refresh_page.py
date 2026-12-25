"""Refreshing the stale prices of a city, a card or all cities in browser tests.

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
# When a price was cached, like ``11 Dec 17:20``.
CACHED_TIME = r"\d{1,2} [A-Z][a-z]{2} \d{2}:\d{2}"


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


def age_marks(scope: Locator) -> Locator:
    """The buttons in ``scope`` that show the age of a price and refresh its
    card, also while they are busy."""
    return scope.get_by_role(
        "button", name=re.compile("^(Price from .* )?refresh", re.IGNORECASE)
    )


def refresh_hint(page: Page, action: str, requests: int) -> Locator:
    """What an age mark says about its refresh: the time of its price, the
    ``action`` that starts it and its cost."""
    cost = f"{requests} request{'' if requests == 1 else 's'}"
    return page.get_by_text(
        re.compile(
            rf"^\s*Cached {CACHED_TIME} · {re.escape(action)} "
            rf"\(≈ {cost}\)\s*$"
        )
    )


def refresh_question(page: Page, city: str) -> Locator:
    """The question under the head of the city before its refresh starts."""
    return page.get_by_role(
        "group", name=re.compile(rf"^Refresh \d+ stale prices? of {city}\?$")
    )


def start_button(question: Locator) -> Locator:
    return question.get_by_role("button", name=re.compile("^Refresh · "))


def refresh_all_button(page: Page) -> Locator:
    """The button under the head of the results that refreshes all cities; it
    warns above ``max_requests``."""
    return page.get_by_role("button", name=re.compile("^Refresh (all|anyway) · "))


def refresh_notice(page: Page, city: str) -> Locator:
    """The notice of the refresh of a city, or of ``All cities``: its progress,
    then its outcome."""
    return page.get_by_role("group").filter(
        has_text=re.compile(rf"^\s*{city} · Refresh")
    )
