"""Fetch OTA vendor prices for an itinerary with an offscreen browser.

Google gates ``GetBookingResults`` behind a browser-signed request, so the only
way to see the real OTA prices is to load the booking page in a headful Chrome
and read the response it fires. This module owns that one browser; normal
searches never touch it.

The browser is headful but positioned offscreen. Headless is not supported:
Google serves it the "unusual traffic" page instead of the vendor list.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from flight_search import fli_api, links
from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.markets import Market

logger = logging.getLogger(__name__)

BOOKING_RESPONSE_MARKER = "GetBookingResults"
#: The automation flag is not optional: without it Google only returns the
#: airline-direct rows.
LAUNCH_ARGS = (
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
)
#: Where each page gets its window, in the background. Launch flags cannot do this:
#: Chrome ignores --window-position for the windows of a new context. Measured on
#: macOS 27: the window ends up in the lower left corner with a strip of about
#: 40 x 116 pixels visible, and never takes the focus.
WINDOW_BOUNDS = {"left": -10000, "top": 10000, "width": 800, "height": 600}
#: A placed window that has not appeared by then is replaced by a normal one.
WINDOW_SECONDS = 5.0
#: The comparison runs from Germany; a stable locale/timezone keeps Google from
#: seeing an inconsistent browser fingerprint. It does not affect the prices.
BROWSER_TIMEZONE = "Europe/Berlin"
INSTALL_HINT = "uv run playwright install chromium"

#: The range of the random pause before each page start. Pages that open together
#: or at a fixed beat make Google answer with its blank start page.
PAUSE_SECONDS = (0.5, 5.0)
MEAN_PAUSE_SECONDS = sum(PAUSE_SECONDS) / 2
#: A page that loaded and asked for no vendors this long after is blank; the
#: request, unlike the text of the page, depends on no language or layout.
BLANK_SECONDS = 3.0
#: How long all starts wait after a page without an answer (blank, failed or timed
#: out), doubled while the next ones get none either.
FIRST_BRAKE_SECONDS = 10.0
LONGEST_BRAKE_SECONDS = 80.0
#: After this many in a row Google holds back every page or the network is gone.
MAX_UNANSWERED_PAGES = 8
#: How often a loading page is checked for its answer.
POLL_SECONDS = 0.1
#: A cancel takes effect within this time, also during a long brake.
CANCEL_CHECK_SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class BookingItem:
    """One booking page to open in one market: for a flight, or for the
    round-trip ticket of an outbound and a return flight."""

    market: Market
    options: tuple[FlightOption] | tuple[FlightOption, FlightOption]


@dataclass(frozen=True, slots=True)
class BookingPageObservation:
    """One evaluated load of a booking page, kept for the market history.

    ``page_no`` counts the loads of one item from 1; ``offers`` are all parsed
    vendor rows of this load in page order. ``outcome`` is ``parsed`` (also
    without an offer), ``no_response`` or ``failed`` with ``error``.
    """

    page_no: int
    finished_at: datetime
    outcome: Literal["parsed", "no_response", "failed"]
    offers: tuple[fli_api.VendorOffer, ...]
    error: str | None


@dataclass(frozen=True, slots=True)
class BrowserBooking:
    """The cheapest bookable vendor found for one item.

    ``pages`` holds every load, ``chosen`` the (page_no, position) of the
    offer behind the price, the first of ``best_offers``.
    """

    status: str  # "full" | "partial" | "failed"
    price: float | None = None
    currency: str | None = None
    error: str | None = None
    pages: tuple[BookingPageObservation, ...] = ()
    chosen: tuple[int, int] | None = None


class Cancellation(Protocol):
    """Anything that tells the browser phase when to stop."""

    def is_set(self) -> bool: ...


class BookingBrowserUnavailable(RuntimeError):
    """Chrome/Playwright cannot start."""


class PagesUnanswered(RuntimeError):
    """Page after page got no answer, so the remaining ones stay closed."""


Pause = Callable[[float], Awaitable[None]]
Loader = Callable[
    [Any, BookingItem, float],
    Awaitable[str | bytes | Sequence[str | bytes] | None],
]
BrowserFactory = Callable[[], AbstractAsyncContextManager[Any]]


def parse_booking_options(
    body: str | bytes | Sequence[str | bytes] | None,
) -> list[fli_api.VendorOffer]:
    """Parse one or more ``GetBookingResults`` bodies into vendor rows."""
    return fli_api.parse_booking_offers(body)


def _unavailable_message(exc: BaseException | None = None) -> str:
    detail = f" ({type(exc).__name__}: {exc})" if exc is not None else ""
    return (
        f"Chrome/Chromium could not start{detail}. Install Chrome or run "
        f"`{INSTALL_HINT}`."
    )


def vendor_label(offer: fli_api.VendorOffer) -> str:
    """The name the user sees, also for an offer without a vendor name."""
    return offer.vendor or ("Airline direct" if offer.airline_direct else "Vendor")


def best_offers(
    pages: Iterable[BookingPageObservation], currency: str | None
) -> list[tuple[tuple[int, int], fli_api.VendorOffer]]:
    """The offers at the lowest price in ``currency`` over all loads, one per
    vendor, each with its (page_no, position).

    An offer in another currency cannot be compared and is skipped. A vendor
    that charges ``currency`` itself, so without an original amount, comes before
    one that converts; then the name decides.
    """
    usable = [
        ((page.page_no, position), offer)
        for page in pages
        for position, offer in enumerate(page.offers)
        if offer.currency == currency
    ]
    lowest = min((offer.price for _, offer in usable), default=None)
    ordered = sorted(
        (entry for entry in usable if entry[1].price == lowest),
        key=lambda entry: (
            entry[1].original is not None,
            vendor_label(entry[1]).casefold(),
        ),
    )
    by_vendor: dict[str, tuple[tuple[int, int], fli_api.VendorOffer]] = {}
    for entry in ordered:
        by_vendor.setdefault(vendor_label(entry[1]), entry)
    return list(by_vendor.values())


def _observation(
    page_no: int,
    outcome: Literal["parsed", "no_response", "failed"],
    offers: tuple[fli_api.VendorOffer, ...],
    error: str | None,
) -> BookingPageObservation:
    return BookingPageObservation(
        page_no=page_no,
        finished_at=datetime.now(UTC),
        outcome=outcome,
        offers=offers,
        error=error,
    )


def booking_url(item: BookingItem, settings: SearchSettings) -> str:
    """The market-specific booking URL for one flight or one round-trip ticket."""
    in_market = replace(settings, country=item.market.code)
    if len(item.options) == 2:
        outbound, inbound = item.options
        return links.itinerary_url(outbound, inbound, in_market)
    return links.leg_url(item.options[0], in_market)


def _is_booking_call(message: Any) -> bool:
    """Whether a request or response of the page is the one for the vendors."""
    return BOOKING_RESPONSE_MARKER in getattr(message, "url", "")


class _PlaywrightBrowser:
    """Launch headful Chrome, falling back to Playwright Chromium."""

    def __init__(self) -> None:
        self._playwright: Any | None = None
        self._browser: Any | None = None

    async def __aenter__(self) -> Any:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover - dependency is required
            raise BookingBrowserUnavailable(_unavailable_message(exc)) from exc

        self._playwright = await async_playwright().start()
        try:
            self._browser = await self._playwright.chromium.launch(
                headless=False, channel="chrome", args=list(LAUNCH_ARGS)
            )
            return self._browser
        except Exception as exc:  # noqa: BLE001 - fall back to Playwright's Chromium
            logger.debug("Chrome launch failed, trying Chromium: %s", exc)
        try:
            self._browser = await self._playwright.chromium.launch(
                headless=False, args=list(LAUNCH_ARGS)
            )
        except Exception as exc:
            await self._stop()
            raise BookingBrowserUnavailable(_unavailable_message(exc)) from exc
        return self._browser

    async def __aexit__(self, *exc_info: object) -> None:
        if self._browser is not None:
            with suppress(Exception):
                await self._browser.close()
            self._browser = None
        await self._stop()

    async def _stop(self) -> None:
        if self._playwright is not None:
            with suppress(Exception):
                await self._playwright.stop()
            self._playwright = None


class _Windows:
    """Opens each page in a context and an offscreen window of its own."""

    def __init__(self, browser: Any, locale: str) -> None:
        self._browser = browser
        self._locale = locale
        self._creating = asyncio.Lock()

    @asynccontextmanager
    async def open_page(self):
        context, context_id = await self._new_context()
        try:
            socs = fli_api.socs_cookie()
            if socs:
                await context.add_cookies(
                    [
                        {
                            "name": "SOCS",
                            "value": socs,
                            "domain": ".google.com",
                            "path": "/",
                        }
                    ]
                )
            try:
                page = await self._placed_page(context, context_id)
            except Exception as exc:  # noqa: BLE001 - the prices matter more than the place
                logger.debug("Window not placed, opening a normal one: %s", exc)
                page = await context.new_page()
            yield page
        finally:
            with suppress(Exception):
                await context.close()

    async def _new_context(self) -> tuple[Any, str | None]:
        """A new context and its DevTools id, None where that is not certain.

        Playwright does not tell the id, so it is the one that appears meanwhile;
        contexts are therefore created one at a time.
        """
        async with self._creating:
            before = await self._context_ids()
            context = await self._browser.new_context(
                locale=self._locale,
                timezone_id=BROWSER_TIMEZONE,
                extra_http_headers={"Accept-Language": self._locale},
                # A viewport would resize the window back into view.
                no_viewport=True,
            )
            added = await self._context_ids() - before
        return context, added.pop() if len(added) == 1 else None

    async def _context_ids(self) -> set[str]:
        """The ids of the open contexts, empty where Chrome does not tell them."""
        try:
            answer = await self._devtools("Target.getBrowserContexts")
            return set(answer["browserContextIds"])
        except Exception as exc:  # noqa: BLE001 - only the place of a window needs them
            logger.debug("Contexts not listed: %s", exc)
            return set()

    async def _placed_page(self, context: Any, context_id: str | None) -> Any:
        if context_id is None:
            raise RuntimeError("the DevTools id of the context is unknown")
        async with context.expect_page(timeout=WINDOW_SECONDS * 1000) as opened:
            await self._devtools(
                "Target.createTarget",
                {
                    "url": "about:blank",
                    "browserContextId": context_id,
                    "newWindow": True,
                    "background": True,
                    **WINDOW_BOUNDS,
                },
            )
        return await opened.value

    async def _devtools(self, method: str, params: dict[str, Any] | None = None) -> Any:
        session = await self._browser.new_browser_cdp_session()
        try:
            return await session.send(method, params)
        finally:
            with suppress(Exception):
                await session.detach()


class _Pacer:
    """Gives out the page starts one at a time, slower while they get no answer."""

    def __init__(self, pause: Pause, cancel: Cancellation) -> None:
        self._pause = pause
        self._cancel = cancel
        self._turn = asyncio.Lock()
        self._brake = 0.0  # what the next start still has to wait
        self._next_brake = FIRST_BRAKE_SECONDS
        self._brakes = 0
        self._unanswered = 0
        self.gave_up = False

    @property
    def stopped(self) -> bool:
        """Whether no further page may start."""
        return self.gave_up or self._cancel.is_set()

    async def wait_turn(self) -> int:
        """Wait for the next start; gives its brake count for ``unanswered``."""
        async with self._turn:
            while not self.stopped:
                brake, self._brake = self._brake, 0.0
                await self._rest(brake)
                await self._rest(random.uniform(*PAUSE_SECONDS))
                if not self._brake:  # no page went unanswered meanwhile
                    break
            return self._brakes

    def unanswered(self, brakes_at_start: int) -> None:
        """Brake, unless the page started before the last brake: only a later
        page tells whether that one was too short."""
        self._unanswered += 1
        if self._unanswered >= MAX_UNANSWERED_PAGES:
            self.gave_up = True
        if brakes_at_start == self._brakes:
            self._brakes += 1
            self._brake = self._next_brake
            self._next_brake = min(2 * self._next_brake, LONGEST_BRAKE_SECONDS)

    def answered(self) -> None:
        self._unanswered = 0
        self._next_brake = FIRST_BRAKE_SECONDS

    async def _rest(self, seconds: float) -> None:
        while seconds > 0 and not self.stopped:
            step = min(seconds, CANCEL_CHECK_SECONDS)
            await self._pause(step)
            seconds -= step


@dataclass(slots=True)
class _ItemLoads:
    """One item with the loads of its booking page so far."""

    item: BookingItem
    pages: list[BookingPageObservation] = field(default_factory=list)
    reported: BrowserBooking | None = None

    @property
    def offers(self) -> list[fli_api.VendorOffer]:
        return [offer for page in self.pages for offer in page.offers]

    def booking(self, currency: str) -> BrowserBooking:
        """The vendor choice over all loads, with the offer's place."""
        pages = tuple(self.pages)
        if not any(page.outcome == "parsed" for page in pages):
            errors = [page.error for page in pages if page.error]
            error = errors[-1] if errors else "no booking response"
            return BrowserBooking("failed", error=error, pages=pages)
        best = best_offers(pages, currency)
        if not best:
            # The page loaded, but nothing on it can be compared.
            return BrowserBooking("partial", pages=pages)
        chosen, offer = best[0]
        return BrowserBooking(
            "full",
            price=offer.price,
            currency=offer.currency,
            pages=pages,
            chosen=chosen,
        )


class BookingBrowser:
    """Open every booking page in one offscreen browser and pick a vendor."""

    def __init__(
        self,
        settings: SearchSettings,
        *,
        concurrency: int = 8,
        timeout: float = 20.0,
        reloads: int = 1,
        settle: float = 1.0,
        min_ota: int = 3,
        thorough: bool = False,
        loader: Loader | None = None,
        browser_factory: BrowserFactory | None = None,
        pause: Pause = asyncio.sleep,
    ) -> None:
        if concurrency < 1:
            raise ValueError("the booking browser needs at least one worker.")
        if timeout <= 0:
            raise ValueError("the booking browser needs a positive timeout.")
        if reloads < 0:
            raise ValueError(
                "the booking browser cannot reload a negative number of times."
            )
        if settle < 0:
            raise ValueError("the booking browser needs a non-negative settle time.")
        if min_ota < 0:
            raise ValueError("the booking browser needs a non-negative OTA minimum.")
        self.settings = settings
        self.concurrency = concurrency
        self.timeout = timeout
        self.reloads = max(reloads, 1 if thorough else 0)
        self.settle = settle
        self.min_ota = min_ota
        self.thorough = thorough
        self.loader = loader if loader is not None else self._load_page
        self.browser_factory = (
            browser_factory if browser_factory is not None else _PlaywrightBrowser
        )
        self.pause = pause

    def price_many(
        self,
        items: Sequence[BookingItem],
        *,
        cancel: Cancellation,
        progress: Callable[[BookingItem, BrowserBooking], None],
    ) -> list[BrowserBooking]:
        """Fetch vendor prices for all items, reporting each completed one.

        A run that ends early, by ``cancel`` or with ``PagesUnanswered``, still
        reports every item that had a page, with the offers found so far.
        """
        return asyncio.run(self._price_many(items, cancel=cancel, progress=progress))

    async def _price_many(
        self,
        items: Sequence[BookingItem],
        *,
        cancel: Cancellation,
        progress: Callable[[BookingItem, BrowserBooking], None],
    ) -> list[BrowserBooking]:
        loads = [_ItemLoads(item) for item in items]
        if not loads or cancel.is_set():
            return []
        async with self._open_browser() as browser:
            windows = _Windows(browser, self.settings.language or "en-US")
            await self._run(windows, loads, _Pacer(self.pause, cancel), progress)
        return [entry.reported for entry in loads if entry.reported is not None]

    @asynccontextmanager
    async def _open_browser(self):
        """Wrap any launch failure in the install hint, keeping cleanup exact."""
        try:
            factory = self.browser_factory()
            browser = await factory.__aenter__()
        except BookingBrowserUnavailable:
            raise
        except Exception as exc:
            raise BookingBrowserUnavailable(_unavailable_message(exc)) from exc
        try:
            yield browser
        finally:
            with suppress(Exception):
                await factory.__aexit__(None, None, None)

    async def _run(
        self,
        windows: _Windows,
        loads: list[_ItemLoads],
        pacer: _Pacer,
        progress: Callable[[BookingItem, BrowserBooking], None],
    ) -> None:
        semaphore = asyncio.Semaphore(self.concurrency)

        def report(entry: _ItemLoads) -> None:
            entry.reported = entry.booking(self.settings.currency)
            progress(entry.item, entry.reported)

        async def load(entry: _ItemLoads) -> None:
            async with semaphore:
                brakes = await pacer.wait_turn()
                if pacer.stopped:
                    return
                page = await self._load(windows, entry.item, len(entry.pages) + 1)
                if page.outcome == "parsed":
                    pacer.answered()
                else:
                    pacer.unanswered(brakes)
                entry.pages.append(page)
                if not self._needs_load(entry):
                    report(entry)

        # A page is loaded again only after every item had its turn: at once,
        # Google would still hold it back.
        due = loads
        while due and not pacer.stopped:
            await asyncio.gather(*(load(entry) for entry in due))
            due = [entry for entry in loads if self._needs_load(entry)]
        for entry in loads:
            if entry.pages and entry.reported is None:
                report(entry)
        if pacer.gave_up:
            raise PagesUnanswered(
                f"{MAX_UNANSWERED_PAGES} booking pages in a row got no vendor list"
            )

    async def _load(
        self, windows: _Windows, item: BookingItem, page_no: int
    ) -> BookingPageObservation:
        """Load the booking page once in a window of its own."""
        try:
            async with windows.open_page() as page:
                body = await self.loader(page, item, self.timeout)
            offers = tuple(parse_booking_options(body))
        except Exception as exc:  # noqa: BLE001 - one bad page, one load
            logger.debug("Booking load %d failed: %s", page_no, exc)
            return _observation(page_no, "failed", (), f"{type(exc).__name__}: {exc}")
        return _observation(page_no, "parsed" if body else "no_response", offers, None)

    def _needs_load(self, entry: _ItemLoads) -> bool:
        """Whether the item had no load yet or looks incomplete enough for another."""
        if not entry.pages:
            return True
        if len(entry.pages) > self.reloads:
            return False
        if self.thorough:
            return True
        ota_count = sum(
            1
            for option in entry.offers
            if option.currency == self.settings.currency and not option.airline_direct
        )
        return ota_count < self.min_ota or (
            entry.booking(self.settings.currency).status != "full"
        )

    async def _load_page(
        self, page: Any, item: BookingItem, timeout: float
    ) -> list[str] | None:
        """Open the booking page and return all booking-response bodies.

        Google may answer in one body or refine it with later responses. The
        first response is followed by a short settle window; every body is
        returned so the caller can merge the vendor rows. A page that loaded but
        asks for no vendors is given up before the timeout.
        """
        url = booking_url(item, self.settings)
        loaded = asyncio.Event()
        asked = asyncio.Event()
        responses: list[Any] = []

        def note_request(request: Any) -> None:
            if _is_booking_call(request):
                asked.set()

        def collect(response: Any) -> None:
            if _is_booking_call(response):
                responses.append(response)

        page.on("load", lambda _: loaded.set())
        page.on("request", note_request)
        page.on("response", collect)
        try:
            await page.goto(url, wait_until="commit", timeout=timeout * 1000)
            silent_polls = 0
            for _ in range(round(timeout / POLL_SECONDS)):
                if responses:
                    break
                if loaded.is_set() and not asked.is_set():
                    if silent_polls >= round(BLANK_SECONDS / POLL_SECONDS):
                        break
                    silent_polls += 1
                await self.pause(POLL_SECONDS)
            if not responses:
                logger.debug("No booking response for %s", url)
                return None
            await self.pause(self.settle)
            bodies: list[str] = []
            for response in responses:
                try:
                    bodies.append(await response.text())
                except Exception as exc:  # noqa: BLE001 - one unreadable chunk is not fatal
                    logger.debug("Ignoring unreadable booking response: %s", exc)
            return bodies or None
        except Exception as exc:  # noqa: BLE001 - timeout, consent or bot check
            logger.debug("Booking page %s failed: %s: %s", url, type(exc).__name__, exc)
            return None
