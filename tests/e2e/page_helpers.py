"""Opening the app, its search form and measuring what the page shows.

Shared by the browser tests. ``results_page.py`` reads the results,
``outbound_first_page.py`` the tab ``Outbound first`` and
``picker_controls.py`` operates the pickers. The helpers find elements by
role, name, id or test id, not by CSS class.
"""

from __future__ import annotations

import re
import weakref

from playwright.sync_api import (
    Error,
    FloatRect,
    Locator,
    Page,
    Request,
    Response,
    expect,
)

NETWORK_CHANGED = "net::ERR_NETWORK_CHANGED"
# A request the browser itself gave up, such as one of a page it leaves.
GIVEN_UP = "net::ERR_ABORTED"
# Without one of these, or the catalogs, the app does not start.
APP_FILES = frozenset({"document", "script", "stylesheet"})
CATALOGS = "/api/catalogs"
ESTIMATE = re.compile(r"≈ \d+")
# The search states each page polled, oldest first.
STATES: weakref.WeakKeyDictionary[Page, list[Response]] = weakref.WeakKeyDictionary()


# Opening the app.


def open_app(page: Page, url: str, *, retry: bool = True) -> None:
    """Load the app and wait until its search can be started.

    A change of the computer's network, such as a VPN that connects, makes
    Chromium drop open requests, those to this computer too. That says nothing
    about the app, so the page then loads once more. Every other failure of a
    file, an error status too, and an error of a script fails the test and
    names its cause.

    ``retry=False`` is for a test that counts the requests of the page load.
    """
    watch_states(page)
    failures, errors = _load(page, url)
    if retry and failures and {text for _, text in failures} == {NETWORK_CHANGED}:
        failures, errors = _load(page, url)
    assert not failures, "the app could not load " + ", ".join(
        f"{file}: {text}" for file, text in failures
    )
    assert not errors, f"a script of the app failed: {errors}"
    expect(submit_button(page)).to_be_enabled()


def _load(page: Page, url: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Load ``url``: the files that failed, each with the error text, and the
    errors of scripts."""
    failures: list[tuple[str, str]] = []
    errors: list[str] = []

    def needed(request: Request) -> bool:
        return request.resource_type in APP_FILES or request.url.endswith(CATALOGS)

    def on_failure(request: Request) -> None:
        if needed(request) and request.failure != GIVEN_UP:
            failures.append((request.url, request.failure or "no error text"))

    def on_response(response: Response) -> None:
        if response.status >= 400 and needed(response.request):
            failures.append((response.url, f"status {response.status}"))

    def on_error(error: Error) -> None:
        errors.append(str(error))

    page.on("requestfailed", on_failure)
    page.on("response", on_response)
    page.on("pageerror", on_error)
    try:
        page.goto(url)
        if not failures and not errors:
            ready = page.locator("#search [type=submit]:enabled")
            without_catalogs = page.get_by_text("Catalogues could not be loaded")
            expect(ready.or_(without_catalogs)).to_be_visible()
    except AssertionError:
        if not failures and not errors:
            raise
    except Error:
        if not failures:
            raise
        if failures[0][1] == NETWORK_CHANGED:
            # The page itself failed: Chromium moves on to its error page,
            # which would interrupt a second load.
            page.wait_for_url("chrome-error://**")
    finally:
        page.remove_listener("requestfailed", on_failure)
        page.remove_listener("response", on_response)
        page.remove_listener("pageerror", on_error)
    return failures, errors


# The search form.


def submit_button(page: Page) -> Locator:
    return page.get_by_role("button", name="Search flights")


def edit_search(page: Page) -> None:
    """Open the form again, which folds away after a search with results."""
    edit = page.get_by_role("button", name="Edit search", exact=True)
    expect(edit.or_(submit_button(page))).to_be_visible()
    if edit.is_visible():
        edit.click()
    expect(submit_button(page)).to_be_visible()


def open_form(page: Page, url: str) -> None:
    """Open the app and wait for the first estimate of its form; every search
    gets a stub answer, none runs."""
    page.route(
        "**/api/searches",
        lambda route: route.fulfill(status=500, json={"error": "Search stub"}),
    )
    open_app(page, url)
    expect(request_estimate(page)).to_have_text(ESTIMATE)


def request_estimate(page: Page) -> Locator:
    """The request count beside the search button."""
    return page.get_by_test_id("request-estimate")


def filters_summary(page: Page) -> Locator:
    """The line that opens and closes the search filters."""
    return page.locator("summary", has_text="More search filters")


def open_filters(page: Page, url: str) -> None:
    """Open the app and its search filters."""
    open_app(page, url)
    filters_summary(page).click()


# The requests of the page.


def watch_search_requests(page: Page) -> list[Request]:
    """The requests to ``/api/searches`` and below, kept from this call on."""
    requests: list[Request] = []
    page.on(
        "request",
        lambda request: (
            requests.append(request) if "/api/searches" in request.url else None
        ),
    )
    return requests


def live_searches(requests: list[Request]) -> list[Request]:
    """The started searches that may ask a provider, without cache restores."""
    return [
        request
        for request in requests
        if request.method == "POST" and request.url.endswith("/api/searches")
    ]


def watch_states(page: Page) -> list[Response]:
    """The answers to the page's polls of ``/api/searches/<id>``, kept from
    the first call on; ``open_app`` makes that call."""
    if page in STATES:
        return STATES[page]
    responses: list[Response] = []
    page.on(
        "response",
        lambda r: (
            responses.append(r)
            if r.request.method == "GET"
            and re.search(r"/api/searches/[0-9a-f]+$", r.url)
            else None
        ),
    )
    STATES[page] = responses
    return responses


# Reading and measuring elements.


def attribute(element: Locator, name: str) -> str:
    """The attribute's value; fails the test when the element lacks it."""
    value = element.get_attribute(name)
    assert value is not None, f"{element} has no {name}"
    return value


def bounds(locator: Locator) -> FloatRect:
    """The bounding box of the element; fails the test when it is not visible."""
    box = locator.bounding_box()
    assert box is not None, f"{locator} is not visible"
    return box


def token_colour(page: Page, token: str) -> str:
    """The colour token, like ``--red``, of the current theme as ``rgb(…)``;
    fails the test when the stylesheet does not define it."""
    colour = page.evaluate(
        """token => {
            const root = getComputedStyle(document.documentElement);
            if (!root.getPropertyValue(token).trim()) return null;
            const probe = document.createElement('span');
            probe.style.color = `var(${token})`;
            document.body.append(probe);
            const colour = getComputedStyle(probe).color;
            probe.remove();
            return colour;
        }""",
        token,
    )
    assert colour, f"the stylesheet defines no colour {token}"
    return colour


def text_outside_its_card(cards: Locator) -> list[str]:
    """Texts inside ``cards`` whose box leaves their card."""
    return cards.evaluate_all(
        """cards => cards.flatMap(card => {
            const outer = card.getBoundingClientRect();
            const walker = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
            const out = [];
            for (let text = walker.nextNode(); text; text = walker.nextNode()) {
                if (!text.textContent.trim()) continue;
                const range = document.createRange();
                range.selectNodeContents(text);
                for (const box of range.getClientRects()) {
                    if (box.left < outer.left - 0.5 || box.right > outer.right + 0.5)
                        out.push(text.textContent.trim());
                }
            }
            return out;
        })"""
    )
