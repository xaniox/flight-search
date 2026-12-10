# ADR 0017 · Provider answers are kept in SQLite as an append-only history

**Status:** Proposed

## Context

Requests are the scarce resource (ADR 0005). The JSON file cache kept one
file per request key, reused for 12 hours by default. Its keys carried the
search phase, so the same request from discovery, confirmation or one-way
was paid again, and an expired answer was lost: there was no price history
to query by airport, day, market or price. The market comparison (ADR 0015)
kept nothing.

## Decision

1. **One SQLite database in the user's data directory**, not the cache
   directory, because the history is kept. SQL lives in `.sql` files
   loaded by `aiosql`; tests run every statement.
2. **A cache entry is one provider request**, identified by provider,
   airports, day, direction, time window and search settings, without a
   search phase, so all search modes share it.
3. **Nothing is deleted.** Every successful fetch, also an empty one, is
   appended. `cache_ttl` limits how old an answer may be to be reused, and
   `stale_after` when a price is shown as stale.
   Without a cache (`--no-cache`, a TTL of 0) nothing is read or written.
4. **The flight dataclasses are the schema**, validated and serialised by
   pydantic for the cache and every output. A stored answer this code can
   no longer read is a miss, never a crash.
5. **One rule decides what a search fetch still needs**, for run, lookups
   and estimate; the estimate applies it without reading the stored
   flights, as the browser's live estimate runs on every form change.
6. **The market comparison appends, never reads.** Its results, vendor
   offers and raw answers go to tables of their own, so a market answer
   never becomes a search hit; it keeps asking every market afresh.
   The history is kept so that later queries can show which markets
   often offer good prices; that analysis is not a feature yet.
7. **The schema migrates in numbered steps**, because the schema will
   keep changing and the history must survive each change (AGENTS.md).
   An enabled but unusable cache stops a run, an estimate or a comparison
   before its first request, and the file is never replaced automatically.

Why: the history and its queries need a database; the phase split cost
requests without a recorded reason; one rule keeps estimate and run
equal; a run that silently lost its cache would send more requests.

## Considered options

- **JSON files with pruning.** No history, no queries.
- **A generic key/value table, or fully normalised legs.** The first hides
  the domain, the second ties the store to every field.
- **Comparison answers in the search tables.** Every search read would
  need a filter, and one forgotten filter yields false hits.
- **`diskcache`, Alembic, SQLAlchemy, peewee, SQL in Python strings.** More
  dependency or worse readability for what `sqlite3`, `aiosql` and a few
  lines of migration code cover.
- **Importing the old JSON files.** Stored formats are replaced, not
  migrated (AGENTS.md).

## Consequences

The first run is cold; repeated and overlapping searches send fewer
requests. The database grows without bound; cleaning up is a manual SQL
task. A market comparison of a pair over 189 markets, every market priced
and confirmed, with 10 options of one leg each per answer and two booking
pages of 10 offers per leg (12,664 rows: 189 results, 378 legs, 3,780 options, 756 pages, 7,560
offers) adds about 2.5 MB, so 100 such comparisons about 0.25 GB; options
with connections store more, so these figures are a lower bound. pydantic and
aiosql are declared dependencies. CLI, browser and comparison use the
database at the same time, each job with its own connection.
