# ADR 0004 · Broad destinations in batches, named airports alone

**Status:** Accepted

## Context

Destinations come from regions or countries (many airports, the user
wants the cheapest ones) or from airports the user named (few airports, the
user wants exactly them). A batch answer of the search page carries only
the cheapest flights per destination and can drop a named airport's
options when the batch is full. The options are described in
[behaviour](../behaviour.md#destinations).

## Decision

1. **Regions and countries are fetched in batches; explicitly named
   airports alone,** per date and direction. `discover.plan_batches`
   splits the codes into sorted batches and single fetches. In a round
   trip, a successful single fetch is reused in confirmation instead of a
   second fetch; a failed one is fetched again only when its city is
   shortlisted for that date, together with the city's other airports.
   One-way has no confirmation; its deep search reuses the successful
   single fetches of the search. Codes of `--dest` count as named like
   those of `--add-dest`, and so do the `airports` of a region (ADR 0016).
2. **`--add-dest` unites, `--dest` stands alone.** `--add-dest` adds
   airports to regions and countries (ADR 0016); `--dest` replaces the
   selection, and
   an ambiguous combination is an error, not a guess. The browser has no
   replacing mode: its `dest` field adds like `--add-dest` (ADR 0007). The
   rules are in behaviour, [Destinations](../behaviour.md#destinations) and
   [Configuration](../behaviour.md#configuration).

## Considered options

- **Everything in batches.** The earlier behaviour; a named airport could
  vanish behind cheaper batch neighbours, and confirmation needed extra
  fetches for it.
- **Resolve a conflict with a warning.** Silently picks one meaning of an
  ambiguous selection; the user does not get the search they asked for.

## Consequences

Named cities need fewer confirmation fetches and reuse cache entries
exactly. Each named airport costs one request per date and direction, so
many named airports cost more than a batch would. When every destination
is named, the round-trip estimate carries no confirmation allowance, so the
refetch of a failed single fetch makes it a lower bound. Every search mode plans through `plan_batches`, so the
estimate, the progress and the run split the destinations alike
(ADR 0005).
