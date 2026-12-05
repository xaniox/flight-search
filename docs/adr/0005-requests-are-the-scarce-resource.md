# ADR 0005 · Requests are the scarce resource

**Status:** Proposed

## Context

Every Google Flights request costs time and risks throttling of a scraped
source (ADR 0002). A broad search easily plans thousands of requests. The
user decides whether a search is worth it only if the estimate is right
before the run and the progress matches it during the run. The options
`--max-requests` and the browser's warning are described in
[behaviour](../behaviour.md#requests-failures-and-diagnostics).

## Decision

1. **One planner for estimate, progress and run.** Every mode splits its
   destinations through `discover.plan_batches`. Round trip expands the
   batches into jobs with `discover.discovery_jobs`; one-way expands them
   into `OnewayPlan.fetches` (days times destination groups).
   `roundtrip.prepare_roundtrip` and `oneway.prepare_oneway` derive the
   estimate from the same plan the run executes.
2. **The CLI enforces a budget, the browser warns, deep search has none.**
   The CLI refuses a run whose estimate exceeds `--max-requests` and stops
   a running one through `fli_api.RequestBudget` (`cli._request_limit_exceeded`).
   The browser runs with `request_limit=None` and marks an estimate above
   `max_requests` with `over_limit`, so the user can still start it after
   the warning (`web.py`). A deep search is unbudgeted: the user started it
   for one city on purpose.
3. **Cached work costs nothing in the run, and the estimate knows it.**
   Pairs already in the cache are confirmed without requests and
   loaded into a new search. CLI and browser estimate the same way and
   count uncached fetches:
   for one-way every planned fetch not fresh in the cache
   (`oneway.uncached_requests`), for round trip the uncached discovery
   fetches plus the confirmation allowance as an upper bound, which stays
   even when the cache would answer it (`roundtrip.uncached_requests`).
   The CLI opens the cache before its budget check and checks
   `--max-requests` against this uncached estimate, which `--dry-run` also
   prints; with `--no-cache` the full estimate applies.

## Considered options

- **A blocking "Max requests" field in the browser.** The browser shows the
  estimate before the start, so a hard stop adds a field without adding
  information.
- **Estimates that ignore the cache.** Overstate repeated searches and
  scare the user off searches that are almost free; kept only for the
  CLI's pre-run budget check.
- **Separate estimate formulas per mode.** Drift from the run as soon as
  the fetch strategy changes.

## Consequences

Any change to the fetch strategy must go through the shared planner, or
estimate and run disagree. In the browser a user can start an arbitrarily
large search after the warning. The browser estimate depends on the cache state at
the time of the estimate.
