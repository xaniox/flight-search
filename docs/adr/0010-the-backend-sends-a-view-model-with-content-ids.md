# ADR 0010 · The backend sends a view model with content IDs

**Status:** Accepted

## Context

The browser shows the results of a search as city groups, date pairs, return
choices and price matrices, and refreshes them while a run or a deep search
(ADR 0009) adds data. Ranking, cell states and request estimates are domain
rules the CLI shares. The browser polls, so answers can arrive late, twice or
out of order, and the user's selection must survive each refresh.

## Decision

- **Rules in Python, display in the browser.** Flask-free Python modules
  build the payload: rows with sort keys and rank, return entries, matrix
  cells with their state, and round-trip estimates. The browser sorts,
  groups, pages, switches views and ranks the combinations it derives within
  that frame. Each rule exists once and is tested offline with pytest.
- **IDs from content.** A flight's id is a hash of its content without the
  price, and pair ids derive the same way, so a refetch is idempotent and a
  selection survives a new snapshot. A list holds each flight once; the newer
  fetch wins. Search ids stay random.
- **Revisions and full snapshots.** Every answer is a complete snapshot, and
  a run raises its revision each time it publishes a result. The browser
  keeps the result it shows unless an answer carries a higher revision; it
  takes deep-search status from any answer not older than the city's latest
  start.
- **Combinations derived in the browser** from the outbound and return ids
  the backend sends; the booking link takes the same pair. Selection state
  lives in the store, not in components.

## Considered options

- **Send facts only and derive rank, cell states and estimates in
  JavaScript.** The rules would exist in two languages and drift.
- **`uuid4` per payload with row keys rebuilt in the browser.** Was built and
  replaced: brittle, needed extra signals to keep the selection.
- **Combinations from the backend.** Duplicates what the ids already carry.
- **Per-selection API calls for return flights.** More round trips; a larger
  first answer was accepted instead.

## Consequences

- The JSON payload is a contract between the Python view model and the
  browser; changing its shape changes both sides.
- A changed price keeps the id, so the selection stays with its flight; it
  falls back to the city's best row only when the flight is gone.
- Enforced by `tests/integration/test_results_view.py` and the `node --test` suite in
  `tests/js/`.
