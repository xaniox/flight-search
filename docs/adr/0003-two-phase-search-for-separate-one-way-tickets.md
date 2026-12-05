# ADR 0003 · Two-phase search for separate one-way tickets

**Status:** Proposed

## Context

A weekend search spans hundreds of destinations and many date pairs. A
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
   most 3 per city (`max_candidates`, `per_city` of the query). Phase 2
   (`detail.py`) confirms the shortlist with detailed fetches; pairs already
   known without a fetch are added on top (`search.load_known`). The result
   is the best of these, not a proven optimum; the deep search in the browser exists
   to confirm more of one city.
2. **Two separate one-way tickets.** The price of a trip is the sum of two
   one-way prices; an open jaw combines any outbound and return airport
   within one city or metro area (`combine.py`). Real round-trip fares
   are fetched only for comparison (`--compare-roundtrip`, `detail.py`).
3. **Tolerate single failures, abort on many.** One failed fetch never
   ends a run: below the abort thresholds the run keeps going and reports
   its result with a warning about the failures. Discovery and one-way abort
   after 8 consecutive failures, or when more than 10 % of at least 20
   finished fetches failed; serial discovery (`--concurrency 1`) checks
   only the consecutive failures (`discover.run_discovery`,
   `oneway.run_oneway`). An abort raises `DiscoveryAborted` or
   `OnewayAborted`, discards the partial result and reports the failure
   causes; the CLI exits 2.
4. **Threads where requests are independent.** Discovery and one-way use
   a thread pool (`--concurrency`, default 6; `fli` is synchronous).
   Confirmation runs sequentially.
5. **Ctrl-C cancels queued requests.** In the CLI, a `KeyboardInterrupt`
   during submission, collection or the round-trip comparison cancels every
   queued request and is re-raised; running fetches finish, and `cli.py`
   prints "Cancelled." and exits 130 for round trip and one-way alike. The
   CLI passes no cancel event. The browser cancels through a cancel event
   instead (ADR 0009), which stops new fetches with
   `leg_options.SearchCancelled`.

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
two tickets, and combining legs needs airport time zones (ADR 0008).
Results can be incomplete below the thresholds; the CLI and the browser
show the warning. Many failures cost the whole result. Shared
objects (request budget, cache statistics) must be thread-safe. The
thresholds are defaults of `run_discovery` and `run_oneway`.
