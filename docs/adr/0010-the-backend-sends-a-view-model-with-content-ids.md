# ADR 0010 · The backend sends a view model with content IDs

**Status:** Proposed

## Context

The browser shows the results of a search as city groups, date pairs,
return choices and price matrices, and refreshes them while a run or a
deep search (ADR 0009) adds data. Ranking, cell states and request
estimates are domain rules the CLI shares. The browser polls, so answers
can arrive late, twice or out of order, and the user's selection must
survive each refresh.

## Decision

- **Rules in Python, display in the browser.** The Flask-free modules
  `result_view.py`, `web_results.py` and `coverage.py` build the payload:
  rows with sort keys and `rank`, return entries, matrix cells with a fixed
  state precedence (`coverage.cell_state`: excluded, then found, then
  estimate or failure), and round-trip estimates. The browser sorts, groups,
  pages and switches views only (`web_assets/view-model.js`, `matrix.js`).
  The payload carries a format version (`"v": 1`).
- **IDs from content.** A flight's id is a blake2b hash of direction,
  times, flight signature and price (`web_results._option_id`); pair ids
  derive the same way. Search ids stay random (`uuid4`).
- **Revisions and full snapshots.** Each run increments `revision` under
  its lock when it publishes a result (`_SearchRun` in `web.py`); progress
  and the status of deep-search actions change without a new revision.
  Every answer is a complete snapshot. The store keeps the result it shows
  unless the answer's `revision` is higher (`applyAnswer`), but takes the
  answer's actions in either case, with a guard per city against answers
  older than its latest deep-search start (`takeState`); it aborts fetches
  of replaced runs with an `AbortController` (`web_assets/store.js`).
- **Combinations derived in the browser.** A round-trip combination is the
  pair `(outbound id, return id)` of ids the backend already sends;
  `datePairRows` in `view-model.js` builds all combinations of a date pair
  from `outbound_choices`, or falls back to the confirmed pairs when it
  derives none, and `results/combinations.js` renders them. `GET /api/searches/<id>/booking?outbound=&return=`
  takes the same pair. Selection state lives in the store, not in
  components.

Why: each rule exists once and is tested offline with pytest; the browser
modules stay small pure functions tested with `node --test`. Content ids
make refetches idempotent, so a selection survives a new snapshot without
reconstruction logic. Combinations need no extra backend data because the
ids already name both sides.

## Considered options

- **Send facts only and derive rank, cell states and estimates in
  JavaScript.** The rules would exist in two languages and drift.
- **`uuid4` per payload with row keys rebuilt in the browser.** Was built and
  replaced: brittle, needed extra signals to keep the selection.
- **Combinations from the backend** (`outbound_id`/`return_id` on pairs, or a
  `combinations` list per date pair). Duplicates data and logic the ids
  already carry.
- **Per-selection API calls for return flights.** More round trips; a
  larger first answer was accepted instead.

## Consequences

- The JSON payload is a contract between `result_view.py`/`web_results.py`
  and the browser; changing its shape changes both sides and `"v"`.
- A changed price is a new id; the selection then falls back to the city's
  best row.
- Full snapshots cost bandwidth on every poll; acceptable on loopback.
- Tie order between equal combinations is decided in the browser.
- Enforced by `tests/test_web_results.py` (including
  `test_every_confirmed_pair_is_a_combination_of_the_outbound_choices`) and
  the `node --test` suite in `tests/js/`.
