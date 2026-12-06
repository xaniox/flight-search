# ADR 0015 · Browser-based OTA vendor prices for one itinerary

**Status:** Proposed

## Context

The CLI and browser search Google Flights through the pinned `fli` library
(ADR 0002). Google gates the `GetBookingResults` endpoint behind a
browser-signed `x-goog-batchexecute-bgr` header; a plain client gets HTTP 200
with a payload-less error 13. `fli` therefore cannot return the OTA/reseller
fares. The exact-itinerary market comparison needs those vendor prices to rank
markets by what a user can actually book, not only by the airline-direct
shopping price.

A live check showed that a headful Chrome loading the exact `tfs` booking URL
receives the vendor list. Headless Chrome and a stealth headless browser were
both served Google's “unusual traffic” page; a headful window positioned
offscreen worked. A single page load is not always complete: it can contain
only airline-direct rows, and reloading can reveal more or cheaper vendors.

## Decision

- Add Playwright and a local **headful Chrome** transport. The window is
  positioned offscreen. Headless is not supported.
- Keep the existing shopping search for exact physical-itinerary matching and
  market availability. The browser phase only fetches vendor prices.
- For every vendor-eligible market leg, load the exact booking URL through
  `links.leg_url`, capture **all** `GetBookingResults` responses, and parse
  them in `fli_api.py` (the only module importing `fli`).
- Reload once when a page returns only airline-direct rows, a partial/failed
  result, or fewer than three OTA rows. Merge the rows from all loads and keep
  the cheapest reference-currency vendor.
- Offer an explicit **Thorough** mode: always load every eligible page a
  second time and merge both vendor lists.
- Rank by the cheapest vendor total; fall back to the shopping price for a
  failed vendor lookup and mark that row. A vendor-phase failure keeps
  completed rows, sets `vendor_error`, and still finishes `done`.
- Allow one comparison per process; a second start in any search run is a 409.
- The browser is started only by an explicitly requested comparison; normal
  searches never launch it.

## Considered options

- **Keep `get_booking_options()`.** It is unavailable behind the header gate.
- **Browser-only comparison.** It would skip the exact matching that handles
  codeshares and availability, and the browser phase dominates the time.
- **A reduced market set.** Faster, but can miss the cheapest OTA.
- **A third-party flight API.** A new paid dependency and a different
  provider; not chosen for a local single-user tool.

## Consequences

- A pair costs roughly 9–10 minutes; Thorough roughly doubles that. One-way is
  roughly half.
- The app needs Chrome or `uv run playwright install chromium`, and a desktop
  display. Headless server use is unsupported.
- Google can change the page or reject the browser traffic; failures are
  visible and fall back honestly rather than pretending the shopping price is
  an OTA price.
- The browser process is offscreen but may still show a taskbar icon on some
  platforms.
- Vendor prices can vary between page loads; reloading and Thorough improve
  the chance of seeing the cheapest offer but cannot guarantee it.
