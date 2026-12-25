# ADR 0015 · Browser-based OTA vendor prices for one itinerary

**Status:** Proposed

## Context

The exact-itinerary market comparison ranks markets by what a user can
actually book, which needs the OTA and reseller fares. Google gates its
booking response, which lists them, behind a header only a browser signs, so
`fli` (ADR 0018) cannot return them. A live check: a headful Chrome loading
the booking URL receives the vendor list, also when positioned offscreen;
headless and stealth headless Chrome got Google's "unusual traffic" page. A
single page load can miss vendors that a reload reveals.

## Decision

- **A headful, offscreen Chrome through Playwright fetches vendor prices**,
  as only headful passed; headless is not supported. Only an explicitly
  requested comparison starts it, one per process.
- **The shopping search stays** for exact physical-itinerary matching and
  market availability; the browser only fetches vendor prices, parsed where
  `fli` is wrapped (ADR 0018).
- **The shopping phase never reads the cache**, as fresh prices are the
  purpose (ADR 0005). The estimate names the cost, and a comparison starts
  above `max_requests`, because the user asked for it. With the cache on, a
  comparison with a finished market is appended to the history (ADR 0017).
- **The own market goes first;** a flight missing there stops the comparison.
- **Booking pages open one by one at random intervals**, slower after pages
  without an answer. These and sparse ones load once more after all first loads;
  the rows of all loads are merged; a Thorough mode loads every page twice.
- **Rank by the cheapest vendor total**, falling back to the shopping
  price, marked as no vendor price, where no vendor sells the flight.
- **One ticket for both flights is priced last**, only for the own market and
  the ten cheapest below it, as each costs one more page. A market ranks by
  the better of this and separate tickets.
- **Stop spending requests when Google throttles.** The shopping phase uses
  the discovery thresholds (ADR 0003), the vendor phase its own; completed
  rows stay, and a shopping abort skips the vendor phase.
- **A stable browser fingerprint:** the locale follows the search settings
  and the time zone is fixed, whatever the market; it does not change prices.

User view: [Market comparison](../behaviour.md#market-comparison).

## Considered options

- **Keep `get_booking_options()`.** Unavailable behind the header gate.
- **Browser-only comparison.** Skips the exact matching of codeshares.
- **A reduced market set.** Can miss the cheapest OTA.
- **A third-party flight API.** A new paid dependency and provider.
- **Selenium or Puppeteer.** Playwright is already the browser-test
  dependency (ADR 0019).

## Consequences

- A comparison sends more traffic from the user's IP than a normal search;
  Google may block that address for a while, also for its normal Google use.
  The abort thresholds limit the damage, and the dialog warns.
- The app needs Chrome or Playwright's Chromium and a desktop display.
- The parser uses private `fli` modules; a `fli` update re-checks them live
  (ADR 0018).
