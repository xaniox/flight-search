# ADR 0003 · Two-phase search for separate one-way tickets

**Status:** Accepted

## Context

A round-trip search over a region spans hundreds of destinations and many
date pairs; a detailed fetch of each would cost far more requests than Google
tolerates (ADR 0005). A discovery request with a batch of destinations is
cheap but returns only the cheapest flights per destination. A search runs
for minutes against an unreliable scraped source (ADR 0018), so single
fetches fail. How it works for the user:
[behaviour](../behaviour.md#how-it-works).

## Decision

1. **Two phases.** Discovery fetches one-way prices in batches and ranks
   their combinations into a capped shortlist; confirmation checks the
   shortlist with detailed fetches. Requests go where a cheap trip is likely,
   so the result is the best found, not a proven optimum.
2. **Deep search is a follow-up, not a third phase.** The browser can deepen
   one city of a finished search from its result and plan; the user starts
   that cost on purpose (ADR 0005, ADR 0009).
3. **Two separate one-way tickets.** A trip's price is the sum of two one-way
   prices, and an open jaw combines any airports of one city or metro area,
   because that finds combinations round-trip fares hide. Real round-trip
   fares are fetched only for comparison.
4. **Discovery and one-way tolerate single failures, confirmation does not.**
   A failed fetch there adds a warning, so one page does not cost minutes of
   data; beyond the abort thresholds the run aborts and discards its partial
   result. A fetch that still fails in
   confirmation ends the run with an error.
5. **Threads where requests are independent.** Discovery and one-way fetch in
   a thread pool, as `fli` is synchronous; confirmation runs sequentially.
6. **Cancelling stops new requests, not running ones**, in CLI and browser.

## Considered options

- **Exhaustive pair search.** Its request count is impractical for broad
  regions.
- **Real round-trip fares as the product.** Hides cheaper open-jaw and
  mixed-airline combinations.
- **Fail fast on the first error.** Throws away minutes of fetched data for
  one failed page.

## Consequences

The estimate holds an upper bound for confirmation. A result can miss a
cheaper trip that discovery ranked outside the shortlist. Booking needs two
tickets, and the stay between legs needs airport time zones (ADR 0013).
Shared objects such as the request budget must be thread-safe.
