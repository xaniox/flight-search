# ADR 0005 · Requests are the scarce resource

**Status:** Accepted

## Context

Every Google Flights request costs time and risks throttling of a scraped
source (ADR 0018). A broad search easily plans thousands of requests. The
user can judge whether a search is worth it only if the estimate before the
run is right and the progress during it matches. Options and warning:
[behaviour](../behaviour.md#requests-failures-and-diagnostics).

## Decision

1. **One batch planning for estimate, progress and run.** Every mode splits
   its destinations through one shared planner, and the estimate expands the
   same batches into the fetches the run executes, so the three cannot drift.
2. **The CLI enforces a budget, the browser warns, a deep search and a price
   refresh have none.**
   The CLI refuses a run whose estimate exceeds `--max-requests` and caps a
   running one. The browser marks an estimate above `max_requests` and lets
   the user start anyway, as the estimate is shown before the start. A deep
   search and a refresh of stale prices are unbudgeted: the user starts them on
   purpose, after the browser named their requests.
3. **Cached work costs nothing, and the estimate knows it.** A fetch fresh in
   the cache sends no request, and CLI and browser estimate only the fetches
   the cache cannot answer, by the same rule as the run (ADR 0017). The
   round-trip confirmation allowance stays an upper bound regardless of the
   cache.

## Considered options

- **A blocking "Max requests" field in the browser.** Adds a field but no
  information, as the estimate is shown before the start.
- **Estimates that ignore the cache.** Overstate repeated searches and scare
  the user off searches that are almost free.
- **Separate estimate formulas per mode.** Drift from the run as soon as the
  fetch strategy changes.

## Consequences

Any change to the fetch strategy goes through the shared planner, or
estimate and run disagree. The estimate approximates the cache state at its
time: an entry it counts as cached can still cost a request (ADR 0017), and
it leaves out the round-trip fare comparison and, when every destination is
named, refetches of failed single fetches (ADR 0004). The budget counts
requests, not transport retries.
