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
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from flight_search import fli_api, links
from flight_search.combine import FlightOption
from flight_search.config import SearchSettings
from flight_search.markets import Market

logger = logging.getLogger(__name__)

BOOKING_RESPONSE_MARKER = "GetBookingResults"
#: Headful Chrome must be offscreen, and the automation flag is not optional:
#: without it Google only returns the airline-direct rows.
LAUNCH_ARGS = (
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
    "--window-position=-10000,-10000",
    "--window-size=800,600",
)
#: The comparison runs from Germany; a stable locale/timezone keeps Google from
#: seeing an inconsistent browser fingerprint. It does not affect the prices.
BROWSER_TIMEZONE = "Europe/Berlin"
INSTALL_HINT = "uv run playwright install chromium"


@dataclass(frozen=True, slots=True)
class BookingItem:
    """One market leg whose booking page should be opened."""

    market: Market
    option: FlightOption


@dataclass(frozen=True, slots=True)
class BookingPageObservation:
    """One evaluated load of a booking page, kept for the market history.

    ``page_no`` counts the loads of one leg from 1; ``offers`` are all parsed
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
    """The cheapest bookable vendor found for one leg.

    ``pages`` holds every load, ``chosen`` the (page_no, position) of the
    offer behind the price; the first of equally cheap offers wins.
    """

    status: str  # "full" | "partial" | "failed"
    price: float | None = None
    currency: str | None = None
    vendor: str | None = None
    airline_direct: bool | None = None
    fare_name: str | None = None
    booking_url: str | None = None
    error: str | None = None
    pages: tuple[BookingPageObservation, ...] = ()
    chosen: tuple[int, int] | None = None


class Cancellation(Protocol):
    """Anything that tells the browser phase when to stop."""

    def is_set(self) -> bool: ...


class BookingBrowserUnavailable(RuntimeError):
    """Chrome/Playwright cannot start."""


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


def choose_vendor(
    options: Sequence[fli_api.VendorOffer], currency: str
) -> BrowserBooking:
    """The cheapest priced option quoted in ``currency``.

    Options in another currency or without a price cannot be compared, so they
    are skipped. A page with no usable option still loaded, hence ``partial``.
    """
    index = _cheapest(options, currency)
    if index is None:
        return BrowserBooking("partial")
    best = options[index]
    return BrowserBooking(
        "full",
        price=best.price,
        currency=best.currency,
        vendor=best.vendor,
        airline_direct=best.airline_direct,
        fare_name=best.fare_name,
        booking_url=best.booking_url,
    )


def _cheapest(options: Sequence[fli_api.VendorOffer], currency: str) -> int | None:
    """The index of the first cheapest priced option in ``currency``."""
    usable = [
        index
        for index, option in enumerate(options)
        if option.price is not None and option.currency == currency
    ]
    if not usable:
        return None
    return min(usable, key=lambda index: options[index].price)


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
    """The market-specific booking URL for one itinerary leg."""
    return links.leg_url(item.option, replace(settings, country=item.market.code))


def _is_booking_response(response: Any) -> bool:
    return BOOKING_RESPONSE_MARKER in getattr(response, "url", "")


class _PlaywrightBrowser:
    """Launch headful Chrome offscreen, falling back to Playwright Chromium."""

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

    @property
    def _locale(self) -> str:
        return self.settings.language or "en-US"

    def price_many(
        self,
        items: Sequence[BookingItem],
        *,
        cancel: Cancellation,
        progress: Callable[[BookingItem, BrowserBooking], None],
    ) -> list[BrowserBooking]:
        """Fetch vendor prices for all items, reporting each completed leg."""
        return asyncio.run(self._price_many(items, cancel=cancel, progress=progress))

    async def _price_many(
        self,
        items: Sequence[BookingItem],
        *,
        cancel: Cancellation,
        progress: Callable[[BookingItem, BrowserBooking], None],
    ) -> list[BrowserBooking]:
        pending = list(items)
        results: list[BrowserBooking | None] = [None] * len(pending)
        if not pending or cancel.is_set():
            return []
        async with self._open_browser() as browser:
            await self._run(browser, pending, results, cancel, progress)
        return [result for result in results if result is not None]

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
        browser: Any,
        items: list[BookingItem],
        results: list[BrowserBooking | None],
        cancel: Cancellation,
        progress: Callable[[BookingItem, BrowserBooking], None],
    ) -> None:
        semaphore = asyncio.Semaphore(self.concurrency)

        async def fetch(index: int, item: BookingItem) -> None:
            if cancel.is_set():
                return
            async with semaphore:
                if cancel.is_set():
                    return
                try:
                    booking = await self._price_one(browser, item, cancel)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - one bad page, one leg
                    booking = BrowserBooking(
                        "failed", error=f"{type(exc).__name__}: {exc}"
                    )
                results[index] = booking
                progress(item, booking)

        tasks = [
            asyncio.create_task(fetch(index, item)) for index, item in enumerate(items)
        ]
        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            raise

    async def _price_one(
        self, browser: Any, item: BookingItem, cancel: Cancellation
    ) -> BrowserBooking:
        options: list[fli_api.VendorOffer] = []
        # Where each merged option came from: (page_no, position on its page).
        located: list[tuple[int, int]] = []
        pages: list[BookingPageObservation] = []
        saw_body = False
        last_error: str | None = None
        booking = BrowserBooking("failed", error="no booking response")
        for attempt in range(1 + self.reloads):
            if cancel.is_set():
                break
            page_no = attempt + 1
            try:
                context = await browser.new_context(
                    locale=self._locale,
                    timezone_id=BROWSER_TIMEZONE,
                    extra_http_headers={"Accept-Language": self._locale},
                )
            except Exception as exc:  # noqa: BLE001 - a later load keeps earlier rows
                logger.debug("Could not open booking context: %s", exc)
                last_error = f"{type(exc).__name__}: {exc}"
                pages.append(_observation(page_no, "failed", (), last_error))
                continue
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
                page = await context.new_page()
                body = await self.loader(page, item, self.timeout)
                saw_body = saw_body or bool(body)
                offers = tuple(parse_booking_options(body))
                outcome = "parsed" if body else "no_response"
                pages.append(_observation(page_no, outcome, offers, None))
                located.extend((page_no, position) for position in range(len(offers)))
                options.extend(offers)
                booking = self._choose(options, located)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - a later load keeps earlier rows
                logger.debug("Booking load %d failed: %s", attempt + 1, exc)
                last_error = f"{type(exc).__name__}: {exc}"
                pages.append(_observation(page_no, "failed", (), last_error))
            finally:
                with suppress(Exception):
                    await context.close()
            if not self._needs_reload(booking, options):
                break
        if not saw_body:
            return BrowserBooking(
                "failed",
                error=last_error or "no booking response",
                pages=tuple(pages),
            )
        return replace(booking, pages=tuple(pages))

    def _choose(
        self,
        options: Sequence[fli_api.VendorOffer],
        located: Sequence[tuple[int, int]],
    ) -> BrowserBooking:
        """The vendor choice over all loads so far, with the offer's place."""
        booking = choose_vendor(options, self.settings.currency)
        index = _cheapest(options, self.settings.currency)
        if index is None:
            return booking
        return replace(booking, chosen=located[index])

    def _needs_reload(
        self, booking: BrowserBooking, options: Sequence[fli_api.VendorOffer]
    ) -> bool:
        """Whether this load looked incomplete enough to deserve one more try."""
        if self.thorough:
            return True
        if booking.status != "full":
            return True
        ota_count = sum(
            1
            for option in options
            if option.price is not None
            and option.currency == self.settings.currency
            and not option.airline_direct
        )
        return ota_count < self.min_ota

    async def _load_page(
        self, page: Any, item: BookingItem, timeout: float
    ) -> list[str] | None:
        """Open the booking page and return all booking-response bodies.

        Google may answer in one body or refine it with later responses. The
        first response is followed by a short settle window; every body is
        returned so the caller can merge the vendor rows.
        """
        url = booking_url(item, self.settings)
        responses: list[Any] = []

        def collect(response: Any) -> None:
            if _is_booking_response(response):
                responses.append(response)

        page.on("response", collect)
        try:
            await page.goto(url, wait_until="commit", timeout=timeout * 1000)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout
            while not responses and loop.time() < deadline:
                await asyncio.sleep(0.1)
            if not responses:
                logger.debug("No booking response for %s within %.0fs", url, timeout)
                return None
            await asyncio.sleep(self.settle)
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
