# ADR 0017 · Provider answers are kept in SQLite as an append-only history

**Status:** Proposed

## Context

Requests are the scarce resource (ADR 0005). The former JSON file cache kept
one file per request key for a limited time. Its keys carried the search
phase, so the same request was paid again per phase, and an expired answer
was lost: there was no price history to query. The market comparison
(ADR 0015) kept nothing.

## Decision

1. **One SQLite database in the user's data directory**, not the cache
   directory, because the history is kept. SQL lives in `.sql` files loaded
   by `aiosql`; tests run every statement.
2. **A cache entry is one provider request** without a search phase, so all
   search modes share it.
3. **Nothing is deleted.** Every successful fetch, an empty one too, is
   appended. A cache lifetime limits how old a reused answer may be, and a
   separate age marks a price as stale. Without a cache nothing is read or
   written.
4. **The flight dataclasses are the schema**, serialised by pydantic for the
   cache and every output. A stored answer this code can no longer read is a
   miss, never a crash.
5. **One rule decides what a search fetch still needs**, for run, lookups
   and estimate, so they agree; the estimate applies it without reading the
   stored flights, as the browser's live estimate runs on every form change.
6. **The market comparison reads only its own tables.** Its results, vendor
   offers and raw answers go there, so a market answer never becomes a search
   hit. The dialog shows the last complete comparison of the same flights
   again, dated; without a usable cache it shows none. The history also serves
   a later analysis of which markets often offer good prices.
7. **The schema migrates in numbered steps**, so the history survives each
   change. An enabled but unusable cache stops a run, a
   search estimate or a comparison before its first request, as a run without it
   would send more requests; the file is never replaced automatically.

## Considered options

- **JSON files with pruning.** No history, no queries.
- **A generic key/value table, or fully normalised legs.** The first hides
  the domain, the second ties the store to every field.
- **Comparison answers in the search tables.** One forgotten filter in a
  search read yields false hits.
- **`diskcache`, Alembic, SQLAlchemy, peewee.** More dependency than
  `sqlite3`, `aiosql` and a few lines of migration code need.

## Consequences

The database grows without bound; cleaning up is a manual SQL task. CLI, browser and comparison use the database at the same time,
each job with its own connection.
