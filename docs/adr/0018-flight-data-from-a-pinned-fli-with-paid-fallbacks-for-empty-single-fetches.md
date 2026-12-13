# ADR 0018 · Flight data from a pinned fli, with paid fallbacks for empty single fetches

**Status:** Proposed

**Supersedes:** [ADR 0002](0002-google-flights-through-a-pinned-fli-wrapped-by-fli-api.md)

## Context

Google Flights has no public API. The `fli` library (PyPI `flights`)
scrapes the search page; its request limits were measured, not documented
(comment at the limit constants in `src/flight_search/fli_api.py`). For
some small airports `fli` answers a single fetch with no flights although
Google Flights lists them. SerpApi and SearchApi return Google Flights
data through a keyed API at one credit per search; SerpApi charges an
empty answer too.

## Decision

1. **Search through `fli`, pinned to one exact version and imported only
   in `fli_api.py`**, which returns and raises project types only. Deep
   links are built offline from its encoder. An update is its own commit
   that re-checks limits, link encoder and booking parser (ADR 0015) live.
2. **At most 10 destinations and 14 airports per request; origins are
   never split.** Round trip keeps at most 8 origins, so a batch still
   holds 6 destinations; one-way keeps 10, as 13 origins with one
   destination answered no data in a live check.
3. **SerpApi, then SearchApi, are asked only when `fli` left a single
   fetch empty**; batches, their remainders and the comparisons never buy.
   A provider error passes to the next provider.
4. **A paid answer is cached without a time window and read by every
   fetch and the estimate, whether its provider is active or not**
   (ADR 0017); only a new purchase needs it active.
5. **Fallbacks are opt-in per provider, capped per run or deep search and
   off without the cache.** Credits are not Google requests: the estimate
   ignores them, the run reports them.

Why: limits, links and the booking parser rest on undocumented Google
behaviour; a batch may lack an airport only because cheaper ones crowded
it out; one credit should serve every window and every later search.

## Considered options

- **Pin `fli` to a git commit.** A PyPI release pins the same code.
- **An abstract provider port.** All providers fill one plain request
  seam; a port adds a layer without a second use.
- **Fall back for every airport missing from a batch.** Costs credits for
  airports that were only crowded out.
- **Count credits against the Google budget.** The quotas are separate.

## Consequences

Scraping can break without notice, also for the pinned version; Ruff rule
`TID251` bans importing `fli` elsewhere. The tool depends on two paid
third-party APIs whose keys sit in the plain-text config file. A race
between CLI and browser spends at most one extra credit per provider and
airport.
