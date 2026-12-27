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

- **A headful, offscreen Chrome through Playwright fetches the vendor prices**,
  as Google answers only that. Only an explicitly requested comparison starts
  it, one at a time.
- **The shopping search finds the flight, the browser only its prices.** The
  search matches the exact physical itinerary in each market; the booking
  response is parsed where `fli` is wrapped (ADR 0018).
- **Prices are fresh, never from the cache**, as that is the purpose. The
  comparison names its cost. Above `max_requests` the browser lets the user
  start it anyway, the CLI refuses it (ADR 0005).
- **Ask Google as little and as gently as possible.** The own market goes
  first, and a flight missing there ends the comparison. Booking pages open one
  by one at random intervals, slower while answers fail to come, and the
  comparison stops when Google throttles. Only the own and the cheapest markets
  get the extra page for one round-trip ticket.
- **Rank by what the user can book:** the cheapest vendor total, as separate
  tickets or as one. Where no vendor sells a flight, the price of the search
  counts and is marked.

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
- The app needs Chrome or Playwright's Chromium and a desktop display.
- The parser uses private `fli` modules; a `fli` update re-checks them live
  (ADR 0018).
