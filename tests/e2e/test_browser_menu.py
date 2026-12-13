"""The menu of the header: the request status of the paid fallbacks, the
read-only settings and the version, in a side panel from the right.

Only what a browser shows is held here: the header at every width, the
modal panel with its focus, the request of the status after a job ends, and
one status from the local server rendered in place, with its colours. The
texts and levels are the node tests' (``tests/js/menu-status.test.js``,
``tests/js/format.test.js``); a test that needs one asks the module in the
page for it. Most tests answer ``GET /api/status`` from the page's route;
the rendered one lets the server answer it with the account endpoints
replaced by ``fake_paid.FakeHttp``.
"""

from __future__ import annotations

import json
import re
import urllib.request
from threading import Lock
from typing import Any

import pytest
from fake_paid import (
    KEY,
    OTHER_KEY,
    SEARCHAPI_HOST,
    SERPAPI_HOST,
    FakeHttp,
    serpapi_account,
)
from geometry import bounds
from outbound_first_page import search
from playwright.sync_api import Locator, Page, expect

from flight_search.settings_file import ProviderSettings

CHECKED_AT = "2026-12-13T11:04:00+00:00"


def provider(name: str, **changes: Any) -> dict[str, Any]:
    label = {"serpapi": "SerpApi", "searchapi": "SearchApi"}[name]
    return {
        "name": name,
        "label": label,
        "state": "on",
        "off_reason": None,
        "max_requests": 10,
        "balance": 238 if name == "serpapi" else 96,
        "balance_error": None,
        "checked_at": CHECKED_AT,
        **changes,
    }


def off(name: str, reason: str) -> dict[str, Any]:
    return provider(name, state="off", off_reason=reason, balance=None, checked_at=None)


def status(*providers: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": "9.8.7",
        "settings": {
            "cache_enabled": True,
            "cache_ttl_seconds": 30 * 24 * 3600,
            "stale_after_seconds": 24 * 3600,
            "config_file": "~/.config/flight-search/config.toml",
        },
        "providers": list(providers or (provider("serpapi"), provider("searchapi"))),
    }


class StatusRoute:
    """Answers the page's ``GET /api/status``, the first call with ``first``
    and every later one with ``later``; counts the calls."""

    def __init__(self, page: Page, first: dict[str, Any], later=None) -> None:
        self.answers = (first, later or first)
        self.calls = 0
        self._lock = Lock()
        page.route(re.compile(r".*/api/status$"), self._fulfill)

    def _fulfill(self, route) -> None:
        with self._lock:
            self.calls += 1
            answer = self.answers[min(self.calls, 2) - 1]
        route.fulfill(json=answer)


def menu_button(page: Page) -> Locator:
    return page.locator("header").get_by_role("button", name="Menu", exact=True)


def menu_dot(page: Page) -> Locator:
    return menu_button(page).locator(".menu-dot")


def open_menu(page: Page) -> Locator:
    menu_button(page).click()
    panel = page.get_by_role("dialog", name="Menu", exact=True)
    expect(panel).to_be_visible(timeout=2000)
    return panel


def loaded(page: Page, url: str, answer: dict[str, Any]) -> StatusRoute:
    """Open the page with ``answer`` as its status; wait for the first call."""
    route = StatusRoute(page, answer)
    with page.expect_response(re.compile(r".*/api/status$"), timeout=5000):
        page.goto(url)
    return route


def module(page: Page, function: str, *args: Any, source: str = "menu-status") -> Any:
    """What ``function`` of ``<source>.js`` returns for ``args`` in this page."""
    return page.evaluate(
        "async ([source, name, args]) =>"
        " (await import(`/assets/${source}.js`))[name](...args)",
        [source, function, list(args)],
    )


def token_color(page: Page, token: str) -> str:
    """The computed colour of a CSS custom property of the page's theme."""
    return page.evaluate(
        """token => {
            const probe = document.createElement('span');
            probe.style.color = `var(${token})`;
            document.body.append(probe);
            const color = getComputedStyle(probe).color;
            probe.remove();
            return color;
        }""",
        token,
    )


def scrolls_sideways(page: Page) -> bool:
    return page.evaluate(
        "document.documentElement.scrollWidth > document.documentElement.clientWidth"
    )


def provider_items(panel: Locator) -> Locator:
    return panel.get_by_role("listitem").filter(
        has_text=re.compile(r"\b(SerpApi|SearchApi)\b")
    )


@pytest.mark.parametrize("width", [390, 1280])
def test_the_header_shows_brand_theme_switch_and_menu_button_at_every_width(
    page: Page, app_url: str, width: int
):
    page.set_viewport_size({"width": width, "height": 800})
    loaded(page, app_url, status())
    header = page.locator("header")
    button = menu_button(page)

    expect(header.get_by_text("flight-search", exact=True)).to_be_visible()
    expect(header.get_by_role("switch", name="Light mode")).to_be_visible()
    expect(button).to_be_visible()
    expect(button).to_have_attribute("aria-haspopup", "dialog")
    expect(button).to_have_attribute("aria-expanded", "false")
    assert button.evaluate("element => element.tagName") == "BUTTON"
    # The balance stays behind the menu; all is well, so no dot shows.
    expect(header).not_to_contain_text("238")
    expect(header).not_to_contain_text("96")
    expect(menu_dot(page)).to_be_hidden()
    assert not scrolls_sideways(page)

    open_menu(page)
    assert not scrolls_sideways(page)


@pytest.mark.parametrize("closing", ["Escape", "close button", "backdrop"])
def test_the_menu_is_a_modal_panel_from_the_right_that_returns_focus_on_close(
    page: Page, app_url: str, closing: str
):
    page.set_viewport_size({"width": 1280, "height": 800})
    # Without any key the section names the config keys instead of a time.
    answer = status(off("serpapi", "no_key"), off("searchapi", "no_key"))
    loaded(page, app_url, answer)
    button = menu_button(page)

    panel = open_menu(page)

    expect(button).to_have_attribute("aria-expanded", "true")
    expect(panel).to_contain_text(module(page, "noKeyHint", answer["providers"]))
    box = bounds(panel)
    assert abs(box["x"] + box["width"] - 1280) <= 1, box
    assert box["x"] > 1280 / 2, box
    # The focus stays inside the modal panel.
    for _ in range(12):
        page.keyboard.press("Tab")
        assert panel.evaluate("element => element.contains(document.activeElement)")

    if closing == "Escape":
        page.keyboard.press("Escape")
    elif closing == "close button":
        panel.get_by_role("button", name=re.compile("close", re.IGNORECASE)).click()
    else:
        page.mouse.click(20, 400)

    expect(panel).to_be_hidden(timeout=2000)
    expect(button).to_have_attribute("aria-expanded", "false")
    expect(button).to_be_focused()


@pytest.mark.parametrize("app_url", [{"per_city": 1}], indirect=True)
def test_the_status_is_asked_on_load_and_again_after_a_job_ends(
    page: Page, app_url: str
):
    # Which job ends count is the node tests' (store.test.js); this case
    # guards that the page asks for the status again after one and shows it.
    StatusRoute(page, status(), status(provider("serpapi", balance=6)))
    asked = []

    def second_status_call(request) -> bool:
        if re.search(r"/api/status$", request.url):
            asked.append(request)
        return len(asked) == 2

    with page.expect_request(second_status_call, timeout=15_000):
        search(page, app_url)

    expect(menu_dot(page)).to_have_css(
        "background-color", token_color(page, "--amber"), timeout=2000
    )


@pytest.mark.parametrize(
    "app_options",
    [
        {
            "cache_enabled": True,
            "providers": {
                "serpapi": ProviderSettings(api_key=KEY, max_requests=10),
                "searchapi": ProviderSettings(api_key=OTHER_KEY),
            },
        }
    ],
)
def test_the_menu_renders_the_status_the_server_reports(
    page: Page, app_url: str, monkeypatch
):
    # SerpApi has fewer credits than its limit (a warning), SearchApi rejects
    # its key (an error).
    accounts = FakeHttp(
        outcomes={
            SERPAPI_HOST: serpapi_account(KEY, 6),
            SEARCHAPI_HOST: (401, {"error": "Invalid API key."}),
        }
    )
    monkeypatch.setattr(urllib.request, "urlopen", accounts)
    with page.expect_response(re.compile(r".*/api/status$"), timeout=5000) as answered:
        page.goto(app_url)
    reported = answered.value.json()
    amber, red = token_color(page, "--amber"), token_color(page, "--red")

    # The dot takes the worst level.
    expect(menu_dot(page)).to_have_css("background-color", red)
    panel = open_menu(page)

    # Paid fallbacks, then the read-only settings, then the version.
    headings = [
        panel.get_by_role("heading", name="Paid fallbacks"),
        panel.get_by_role("heading", name="Settings"),
        panel.get_by_text(re.compile(rf"flight-search\s+{reported['version']}")),
    ]
    assert [bounds(h)["y"] for h in headings] == sorted(
        bounds(h)["y"] for h in headings
    )
    settings = reported["settings"]
    for text in (
        module(page, "cacheText", settings),
        module(page, "configFileText", settings),
        module(page, "durationText", settings["stale_after_seconds"], source="format"),
        module(
            page, "checkedTime", reported["providers"][0]["checked_at"], source="format"
        ),
    ):
        expect(panel).to_contain_text(text)
    # Read only: nothing to edit, no help link.
    expect(panel.locator("input, select, textarea")).to_have_count(0)
    expect(
        panel.get_by_role("link", name=re.compile("help", re.IGNORECASE))
    ).to_have_count(0)

    # Each provider in chain order with its lines; the line that causes its
    # level takes the level's colour.
    items = provider_items(panel)
    expect(items).to_have_count(2)
    for index, (data, line, color) in enumerate(
        zip(reported["providers"], ("note", "balance"), (amber, red), strict=True)
    ):
        lines = module(page, "providerLines", data)
        item = items.nth(index)
        expect(item).to_contain_text(data["label"])
        for text in filter(None, lines.values()):
            expect(item).to_contain_text(text)
        expect(item.get_by_text(lines[line], exact=True)).to_have_css("color", color)
    assert set(accounts.hosts()) == {SERPAPI_HOST, SEARCHAPI_HOST}
    page_text = page.content() + json.dumps(reported)
    assert KEY not in page_text
    assert OTHER_KEY not in page_text
