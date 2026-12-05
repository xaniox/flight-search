# ADR 0004 · Broad destinations in batches, named airports alone

**Status:** Proposed

## Context

Destinations come from a region or countries (many airports, the user
wants the cheapest ones) or from airports the user named (few airports, the
user wants exactly them). A batch answer of the search page carries only
the cheapest flights per destination and can drop a named airport's
options when the batch is full. The options are described in
[behaviour](../behaviour.md#destinations).

## Decision

1. **Regions and countries are fetched in batches; explicitly named
   airports alone,** per date and direction. `discover.plan_batches(codes,
   explicit, size)` splits the codes into sorted batches and single
   fetches. In a round trip, a successful single fetch is reused in
   confirmation instead of a second fetch; a failed one is fetched again
   (`detail.reuse_singles`). One-way has no confirmation; its deep search
   reuses the successful single fetches of the search
   (`OnewayResult.alone`). Codes of `--dest` count as named like those of
   `--add-dest` (`destinations.py`).
2. **`--add-dest` unites, `--dest` stands alone.** `--add-dest` adds
   airports to a region or countries; `--dest` replaces the selection.
   On the command line, combining `--dest` with `--region`, `--countries`
   or `--add-dest` is an error that exits 2. In `config.toml`, a `dest`
   conflicts with the file's `countries`, `add_dest` or a named region and
   exits 2, also when `flight-search web` starts with such a config; a file
   `dest` beats the built-in region, and a `--dest` on the command line
   beats the file's region (`cli._dest_conflict`,
   `cli.SELECTION_OPTIONS`). The browser form is different: its `dest`
   field adds airports to the chosen regions and countries, and
   `POST /api/searches` searches their union (`web.py`,
   `destinations.py`).

## Considered options

- **Everything in batches.** The earlier behaviour; a named airport could
  vanish behind cheaper batch neighbours, and confirmation needed extra
  fetches for it.
- **Resolve a conflict with a warning.** Silently picks one meaning of an
  ambiguous selection; the user does not get the search they asked for.

## Consequences

Named cities need fewer confirmation fetches and reuse cache entries
exactly. Each named airport costs one request per date and direction, so
many named airports cost more than a batch would; the estimate counts
failed single fetches as done, so it is a lower bound for them. Every
search mode plans through `plan_batches`, so the estimate, the progress
and the run agree (ADR 0005).
