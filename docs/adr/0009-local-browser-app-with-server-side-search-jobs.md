# ADR 0009 · Local browser app with server-side search jobs

**Status:** Accepted

## Context

A search takes from seconds to minutes and sends many requests to Google
Flights. The [browser](../behaviour.md#browser) uses the Python search core
(ADR 0006) for one user or a small group on a private network. It needs
progress, cancellation and deep searches of individual cities.

## Decision

- **Flask on Waitress, loopback only, no authentication.** The app is served
  on loopback and trusts `localhost`, `127.0.0.1` and the optional exact
  DNS name or IPv4 address of a forwarder on the same machine. The app
  limits request size and rejects every POST with a foreign `Origin`.
  A request without `Origin` passes. Plain routes are testable in-process
  with the Flask test client.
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
- **Listening on the network.** A wrong configuration on a public host
  could expose the app without a login.
- **User accounts.** They require authentication and state isolation. Users
  of the private network share configuration and cache.

## Consequences

- Security rests on loopback, trusted hosts and the same-origin check; a
  local non-browser client without `Origin` is let through. The forwarder
  must admit only the intended private network. Everyone it admits can
  search and see the results.
- Memory grows with each search until restart.
- Thread, lock and registry ownership stays in the browser adapter, not in
  the core (ADR 0006).
- Enforced by `tests/integration/test_local_server.py`,
  `tests/integration/test_jobs.py`, `tests/integration/test_deep_search.py`
  and `tests/integration/test_refresh.py`.
