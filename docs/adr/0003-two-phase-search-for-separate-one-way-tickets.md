# ADR 0003 · Two-phase search for separate one-way tickets

**Status:** Accepted

## Context

A round-trip search over a region spans hundreds of destinations and many
date pairs. A
detailed fetch of every destination, date and direction would cost far
more requests than Google tolerates (ADR 0005). A discovery request with a
batch of destinations is cheap but returns only the cheapest flights per
destination. The search runs for minutes against an unreliable scraped
source (ADR 0002), so single fetches fail.

How the search works for the user is in [behaviour](../behaviour.md#how-it-works).

## Decision

1. **Two phases.** Phase 1 (`discover.py`) fetches outbound and return
   one-way prices in batches. `candidates.py` ranks the combinations and
   keeps a shortlist that requests are spent on, by default at most 60, at
   most 3 per city. Phase 2 (`detail.py`) confirms the shortlist with
   detailed fetches; pairs already known without a fetch are added on top.
   The result is the best of these, not a proven optimum.
2. **Deep search is a follow-up, not a third phase.** In the browser the
   user can deepen one city of a finished search: it starts from that
   search's result and plan, fetches only that city, merges its flights
   into the result and keeps what it fetched before a failure or cancel.
   Its cost is in ADR 0005, its jobs in ADR 0009.
3. **Two separate one-way tickets.** The price of a trip is the sum of two
   one-way prices; an open jaw combines any outbound and return airport
   within one city or metro area (`combine.py`). Real round-trip fares
   are fetched only for comparison (`--compare-roundtrip`).
4. **Tolerate single failures in discovery and one-way, abort on many.**
   There one failed fetch never ends a run: below the abort thresholds the
   run keeps going and reports its result with a warning about the
   failures. Discovery and one-way abort after 8 consecutive failures, or
   when more than 10 % of at least 20 finished fetches failed; serial
   discovery checks only the consecutive failures. An abort discards the
   partial result and reports the failure causes. Round-trip confirmation
   has no such tolerance: a fetch that still fails there ends the run with
   an error.
5. **Threads where requests are independent.** Discovery and one-way use
   a thread pool (`fli` is synchronous); confirmation runs sequentially.
6. **Cancelling stops new requests, not running ones.** Ctrl-C in the CLI
   cancels every queued request and lets running fetches finish; the
   browser cancels through a cancel event (ADR 0009).

## Considered options

- **Exhaustive pair search.** Confirms every destination and date pair in
  detail; the request count makes it impractical for broad regions.
- **Real round-trip fares as the product.** Hides cheaper open-jaw and
  mixed-airline combinations; kept as a comparison only.
- **Fail fast on the first error.** Throws away minutes of fetched data
  for one failed page.

## Consequences

The estimate holds an upper-bound term for confirmation. A result can miss
a cheaper trip that discovery ranked outside the shortlist. Booking needs
two tickets, and the stay between legs needs airport time zones (ADR 0013).
Results can be incomplete below the thresholds; the CLI and the browser
show the warning. Many failures in discovery or one-way, or one persistent
failure in confirmation, cost the whole result. Shared objects (request
budget, cache statistics) must be thread-safe. The thresholds are defaults
of `discover.run_discovery` and `oneway.run_oneway`.
