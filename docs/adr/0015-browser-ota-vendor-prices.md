# ADR 0015 · Browser-based OTA vendor prices for one itinerary

**Status:** Proposed

## Context

The CLI and browser search Google Flights through the pinned `fli` library
(ADR 0018). Google gates the `GetBookingResults` endpoint behind a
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
- The shopping phase calls `fli_api.detail_results` directly and **never
  reads the cache** (ADR 0005): fresh prices are the purpose of the
  comparison, so a restart inside the cache TTL sends the shopping requests
  again. The estimate names that cost; a comparison still starts above
  `max_requests`, because the user asked for it explicitly. With the cache on,
  each comparison with at least one finished market is appended to the
  history (ADR 0017).
- For every vendor-eligible market leg, load the exact booking URL through
  `links.leg_url`, capture **all** `GetBookingResults` responses, and parse
  them in `fli_api.py` (the only module importing `fli`).
- Reload once when a page returns only airline-direct rows, a partial/failed
  result, or fewer than three OTA rows. Merge the rows from all loads and keep
  the cheapest reference-currency vendor. A failed later load keeps the rows
  of an earlier one.
- Offer an explicit **Thorough** mode: always load every eligible page a
  second time and merge both vendor lists. The estimate shows the page count
  as a range up to twice the legs, because the normal mode may reload too.
- Rank by the cheapest vendor total; fall back to the shopping price for a
  failed vendor lookup and mark that row. A vendor-phase failure keeps
  completed rows, sets `vendor_error`, and still finishes `done`.
- Stop spending requests when Google throttles: the shopping phase uses the
  discovery thresholds ([ADR 0003](0003-two-phase-search-for-separate-one-way-tickets.md)),
  the vendor phase stops after eight failed pages in a row or more than a
  quarter. Completed rows stay; a shopping abort drains the requests already in
  flight and skips the vendor phase. Both phases use the search run's
  `--concurrency`.
- Allow one comparison per process; a second start in any search run is a 409.
- The browser is started only by an explicitly requested comparison; normal
  searches never launch it.
- Keep the browser fingerprint stable: a locale from the search settings and a
  fixed `Europe/Berlin` timezone, independent of the compared market. It does
  not change the prices.

## Considered options

- **Keep `get_booking_options()`.** It is unavailable behind the header gate.
- **Browser-only comparison.** It would skip the exact matching that handles
  codeshares and availability, and the browser phase dominates the time.
- **A reduced market set.** Faster, but can miss the cheapest OTA.
- **A third-party flight API.** A new paid dependency and a different
  provider; not chosen for a local single-user tool.
- **Playwright versus Selenium or Puppeteer.** Playwright was already the
  project's browser-test dependency (ADR 0019), so it adds no second browser
  stack and reuses the Chrome/Chromium install; Selenium and Puppeteer would
  each add another tool. Playwright is a runtime dependency only because the
  feature is requested explicitly.

## Consequences

- A pair costs 378 shopping requests and up to 756 vendor pages; a one-way
  costs 189 and up to 378. A pair takes roughly 9–10 minutes; Thorough
  roughly doubles that. One-way is roughly half.
- The comparison sends more traffic from the user's IP than a normal search.
  Google may answer with an "unusual traffic" page or a temporary block that
  also affects the normal Google use of that address; the abort thresholds
  limit the damage, and the dialog warns about the risk.
- The app needs Chrome or `uv run playwright install chromium`, and a desktop
  display. Headless server use is unsupported.
- Google can change the page or reject the browser traffic; failures are
  visible and fall back honestly rather than pretending the shopping price is
  an OTA price. The parser also uses private `fli` modules
  (`fli.search._decoders`, `fli.search._wire` and `SOCS_COOKIE`); a `fli`
  update must re-check them live together with the search limits and the link
  encoder ([ADR 0018](0018-flight-data-from-a-pinned-fli-with-paid-fallbacks-for-empty-single-fetches.md)).
- The browser process is offscreen but may still show a taskbar icon on some
  platforms.
- Vendor prices can vary between page loads; reloading and Thorough improve
  the chance of seeing the cheapest offer but cannot guarantee it.
