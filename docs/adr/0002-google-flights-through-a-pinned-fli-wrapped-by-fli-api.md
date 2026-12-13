# ADR 0002 · Google Flights through a pinned fli, wrapped by fli_api

**Status:** Superseded

**Superseded by:** [ADR 0018](0018-flight-data-from-a-pinned-fli-with-paid-fallbacks-for-empty-single-fetches.md)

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
(comment at the limit constants in `src/flight_search/fli_api.py`).

## Decision

1. **Search through `fli`, pinned to one exact version** in `pyproject.toml`.
   Updating it is its own commit that re-checks the measured limits, the link
   encoder and the booking-response parser live, because all three rest on
   undocumented Google behaviour. The parser is the private
   `fli.search._decoders`/`_wire` path used by the vendor phase of a market
   comparison (ADR 0015).
2. **At most 10 destinations and 14 airports per request.** A batch holds
   `min(10, 14 - origins)` destinations, at least 1. Origins are never
   split across requests: every request carries all origins, so one
   answer covers every origin of a date.
3. **Round trip keeps at most 8 origins, one-way at most 13.** With
   8, a batch still holds 6 destinations; with 13 it would hold 1, so a
   round-trip discovery would need about six times the requests of 8
   origins and ten times those of a full 10-destination batch. One-way
   allows 13 origins because it usually searches few, explicitly named
   destinations, which are fetched alone anyway (ADR 0004).
4. **Deep links are built offline** from `fli`'s token encoder; when
   building the token fails, the link falls back to a plain search URL. No
   request is spent on a link
   ([behaviour](../behaviour.md#google-flights-links)).
5. **`fli` objects never leave `fli_api.py`.** It is the only module that
   imports `fli`, and it returns and raises project types only: flight
   options, airports, hour windows and provider errors. The reason: the
   provider becomes swappable in one module.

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
time. More origins shrink the batches. Deep links depend on a
private encoder of `fli` and degrade to a search URL when it breaks. Every
new use of a provider feature must be added to `fli_api.py`; Ruff rule
`TID251` in `pyproject.toml` bans importing `fli` anywhere else. That no
`fli` object is returned is not checked by a tool.
