# ADR 0002 · Google Flights through a pinned fli, wrapped by fli_api

**Status:** Proposed

## Context

Flight Search needs prices for many destinations and dates without an API
key. Google Flights offers no public API. The `fli` library (PyPI package
`flights`) requests the Google Flights search page and parses its answer.
Its scraping depends on Google's undocumented page format, so a new `fli`
release can change request limits, result parsing and the private token
encoder used for deep links.

The request limits were measured, not documented: the search page returned
flight data for 4 home airports + 10 destinations but not for 4 + 11, and a
single home airport worked with 10 destinations and failed with 11–13
(comment at `src/flight_search/fli_api.py`, constants
`MAX_AIRPORTS_PER_REQUEST = 14`, `MAX_DESTINATIONS_PER_BATCH = 10`).

## Decision

1. **Search through `fli`, pinned to one exact version** in `pyproject.toml`.
   Updating it is its own commit that re-checks the measured limits and the
   link encoder live, because both rest on undocumented Google behaviour.
2. **At most 10 destinations and 14 airports per request.**
   `fli_api.max_destinations(home_count)` returns
   `min(10, 14 - home_count)`, at least 1. Origins are never split across
   requests: every request carries all home airports, so one answer covers
   every origin of a date.
3. **Round trip keeps at most 8 home airports, one-way at most 13.** With
   8, a batch still holds 6 destinations; with 13 it would hold 1, so a
   round-trip discovery would need about six times the requests of 8 home
   airports and ten times those of a full 10-destination batch. One-way
   allows 13 origins (`oneway.MAX_ONEWAY_ORIGINS`) because it usually
   searches few, explicitly named destinations, which are fetched alone
   anyway (ADR 0004). Enforced in `roundtrip.py` (`len(home) > 8`) and
   `oneway.py`.
4. **Deep links are built offline** from `fli`'s token encoder in
   `fli_api.booking_token`; `links.py` falls back to a plain search URL
   (`fli_api.search_url`) when building the token fails. No request is
   spent on a link ([behaviour](../behaviour.md#google-flights-links)).
5. **`fli` objects never leave `fli_api.py`.** It is the only module that
   imports `fli`; Ruff rule `TID251` (banned-api) in `pyproject.toml` bans
   `fli` everywhere else. `fli_api` returns project types: `FlightOption`
   and `LegInfo` for flights, an own airport value instead of `fli`'s
   airport enum, an hour-window type instead of `fli`'s time restrictions,
   and project exceptions (an own HTTP error with `status_code`) for
   provider failures. Other modules call `fli_api.validate_settings(settings)`,
   `fli_api.airlines()`, `fli_api.known_airports()` and
   `fli_api.booking_token(...)`. That no `fli` object is returned is not
   checked by a tool yet; a type checker is planned for it. The reason: the provider becomes
   swappable in one module, and a planned fallback to a paid search API
   needs the same boundary.

## Considered options

- **Google's calendar and shopping RPC endpoints.** They answered with an
  empty payload; only the search page returns flights.
- **Pin `fli` to a git commit.** Was used while the page transport was
  unreleased; a PyPI release pins the same code with less friction.
- **Only re-export `fli` names from `fli_api`.** The types would still
  leak into every module, so a provider swap would still touch them.
- **An abstract provider port with a deep core behind it.** Premature with
  one provider; a single wrapper module gives the swap point at lower cost.

## Consequences

Each discovery request is one page fetch per date and batch, so request
counts grow with destinations and dates (ADR 0005). Scraping can break
without notice when Google changes its page, also for an installed, pinned
version; the pin only prevents an unreviewed library upgrade at install
time. More home airports shrink the batches. `fli_api.booking_token`
depends on a private encoder of `fli`; when it breaks, `links.py` degrades
to a search URL. Every new use of a provider feature must be added to
`fli_api.py`, which the Ruff ban enforces.
