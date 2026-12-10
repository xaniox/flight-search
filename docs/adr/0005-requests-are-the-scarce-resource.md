# ADR 0005 · Requests are the scarce resource

**Status:** Accepted

## Context

Every Google Flights request costs time and risks throttling of a scraped
source (ADR 0002). A broad search easily plans thousands of requests. The
user decides whether a search is worth it only if the estimate is right
before the run and the progress matches it during the run. The options
`--max-requests` and the browser's warning are described in
[behaviour](../behaviour.md#requests-failures-and-diagnostics).

## Decision

1. **One batch planning for estimate, progress and run.** Every mode
   splits its destinations through `discover.plan_batches`, and the
   estimate of `roundtrip.prepare_roundtrip` and `oneway.prepare_oneway`
   expands the same batches into fetches that the run executes.
2. **The CLI enforces a budget, the browser warns, deep search has none.**
   The CLI refuses a run whose estimate exceeds `--max-requests` and caps
   a running one through its request budget. The browser runs without a
   budget and marks an estimate above `max_requests`, so the user can still
   start it after the warning. A deep search is unbudgeted: the user
   started it for one city on purpose.
3. **Cached work costs nothing in the run, and the estimate knows it.**
   A fetch fresh in the cache is answered without a request. A new search
   also loads cached pairs, but only for cities it already has: round trip
   for cities with a discovery candidate, one-way for cities in its
   result. CLI and browser estimate the same way and count uncached
   fetches: for one-way every planned fetch for which the cache, by the
   same rule as the run, still has destinations open, for round trip such
   discovery fetches plus the confirmation
   allowance as an upper bound, which stays even when the cache would
   answer it. The CLI checks `--max-requests` against this uncached
   estimate, which `--dry-run` also prints; with `--no-cache` the full
   estimate applies.

## Considered options

- **A blocking "Max requests" field in the browser.** The browser shows the
  estimate before the start, so a hard stop adds a field without adding
  information.
- **Estimates that ignore the cache.** Overstate repeated searches and
  scare the user off searches that are almost free.
- **Separate estimate formulas per mode.** Drift from the run as soon as
  the fetch strategy changes.

## Consequences

Any change to the fetch strategy must go through the shared planner, or
estimate and run disagree. The estimate stays an approximation: it judges
freshness in the cache database without reading the stored flights, so an
entry counted as cached can still miss when its flights cannot be read
(ADR 0017); it leaves out the round-trip fare comparison, and
when every destination is named the refetch of failed single fetches
(ADR 0004). The budget counts requests, not transport retries. In the
browser a user can start an arbitrarily large search after the warning.
The estimate depends on the cache state at the time of the estimate.
