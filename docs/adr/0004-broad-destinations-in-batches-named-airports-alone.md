# ADR 0004 · Broad destinations in batches, named airports alone

**Status:** Accepted

## Context

Destinations come from regions or countries (many airports, the user wants
the cheapest) or from airports the user named (few airports, the user wants
exactly them). A batch answer carries only the cheapest flights per
destination and can drop a named airport when the batch is full. The options:
[behaviour](../behaviour.md#destinations).

## Decision

1. **Regions and countries are fetched in batches, named airports alone**,
   per date and direction, so a named airport never vanishes behind cheaper
   neighbours. Codes of `--dest` and `--add-dest` and a region's `airports`
   count as named (ADR 0016). A successful single fetch is reused, not
   fetched again; so is a batch of exactly the airports the confirmation
   would ask of one city.
2. **`--add-dest` unites, `--dest` stands alone.** `--dest` replaces the
   selection, and an ambiguous combination is an error, not a guess, so the
   user gets the search asked for. The browser's `dest` field adds like
   `--add-dest` (ADR 0007).

## Considered options

- **Everything in batches.** A named airport could vanish behind cheaper
  batch neighbours, and confirmation needed extra fetches for it.
- **Resolve a conflict with a warning.** Silently picks one meaning of an
  ambiguous selection.

## Consequences

Each named airport costs one request per date and direction, so many named
airports cost more than a batch would. When every destination is named, the
round-trip estimate carries no confirmation allowance, and the refetch of a
failed single fetch makes it a lower bound. Every mode splits its
destinations through one planner (ADR 0005).
