# ADR 0009 · Local browser app with server-side search jobs

**Status:** Accepted

## Context

A search takes from seconds to minutes and sends many requests to Google
Flights. The browser front end ([Browser](../behaviour.md#browser)) serves
one user on one machine and reuses the Python search core (ADR 0006). It
must show progress, allow cancelling, and add deep searches for single
cities to a finished result. Routes are in
[docs/architecture.md](../architecture.md).

## Decision

- **Flask on Waitress, loopback only, no authentication.** The app is served
  on loopback, accepts only the hosts `localhost` and `127.0.0.1`, limits
  the request size, and every POST route rejects a request whose `Origin`
  header names another origin; a request without `Origin` passes, as
  browsers send one with every cross-origin POST. One process with plain
  routes is testable in-process with the Flask test client.
- **Searches are background jobs the browser polls.** Starting a search
  validates, plans and starts a thread; the browser polls full snapshots
  (ADR 0010), which survive lost answers without connection handling.
  Cancel stops new fetches on the server, fetches in flight finish, and a
  cancelled main search keeps no result.
- **In-memory registry until restart.** Nothing evicts a run, so an open tab
  never loses it; a restart forgets all runs.
- **One job per city changes its flights**, a deep search or a refresh of its
  stale prices. A deep search is addressed by its city, a refresh by an id, as
  it can cover several cities. Both keep what they fetched before a cancel or
  failure. A failed fetch ends a round-trip job with an error; a one-way job
  goes on and shows the failed cells. A one-way refresh, which can ask for
  every batch of every day, stops after as many failures as a search.

## Considered options

- **Textual TUI.** Tables, a price matrix and links are easier in a browser.
- **FastAPI + Uvicorn.** No separately consumed API; async adds nothing to
  thread-based fetching.
- **Server-Sent Events or WebSocket push.** Need connection-loss and resume
  handling that polling of snapshots gets for free.
- **Keep only the last runs.** An open tab could lose its run.
- **Client-only cancel** (stop polling). The server would keep sending
  requests.
- **Shared multi-user server.** Would need auth and state isolation.

## Consequences

- Security rests on loopback, trusted hosts and the same-origin check; a
  local non-browser client without `Origin` is let through. The app must
  never bind to a public interface.
- Memory grows with each search until restart.
- Thread, lock and registry ownership stays in the browser adapter, not in
  the core (ADR 0006).
- Enforced by `tests/integration/test_local_server.py`,
  `tests/integration/test_jobs.py`, `tests/integration/test_deep_search.py`
  and `tests/integration/test_refresh.py`.
