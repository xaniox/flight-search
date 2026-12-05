# ADR 0009 · Local browser app with server-side search jobs

**Status:** Proposed

## Context

A search takes from seconds to minutes and sends many requests to Google
Flights. The browser front end (`flight-search web`, README
[Local browser](../../README.md#local-browser)) serves one user on one
machine and reuses the Python search core (ADR 0006). The browser must show
progress, allow cancelling, and add deep searches for single cities to a
finished result.

## Decision

- **Flask on Waitress, loopback only.** `cli._run_web` serves
  `web.create_app` with Waitress on `127.0.0.1`. The app sets
  `TRUSTED_HOSTS = ["localhost", "127.0.0.1"]` (other hosts get 400),
  `MAX_CONTENT_LENGTH = 16 KiB` (413), and every POST route rejects a
  request whose `Origin` header names another origin (`same_origin`, 403).
  A request without an `Origin` header passes this check, as browsers
  send one with every cross-origin POST. There is no authentication.
- **Searches are background jobs.** `POST /api/searches` validates and plans,
  starts a daemon thread and answers 202 with an id; the browser polls
  `GET /api/searches/<id>` every 350 ms (`POLL_INTERVAL_MS` in
  `web_assets/api.js`) and gives up after repeated failed polls. `POST
  .../cancel` sets a flag checked between fetches; fetches in flight finish,
  and a cancelled main search keeps no result.
- **In-memory registry until restart.** `runs` in `create_app` holds every
  run; nothing evicts it. A restart forgets all runs.
- **Deep search is a job per city.** `POST .../cities/<city>/deep-search`
  starts one job per city (a second start while one runs answers 409),
  fetches outside the run's lock and merges under it; cancel is by path
  (`.../deep-search/cancel`) with no job id. A fetch error (`FetchFailed`)
  keeps what was fetched before it and ends the job with status `error`.

Why: one process with plain routes is testable in-process with the Flask
test client and needs no separate API service. Polling of full snapshots
(ADR 0010) survives lost answers without connection handling. A single
user's runs are small, so eviction would only add a failure mode.

## Considered options

- **Textual TUI.** Tables, a price matrix and links are easier in a browser.
- **`ThreadingHTTPServer`.** Own routing and HTTP code.
- **FastAPI + Uvicorn.** No separately consumed API; async adds nothing to
  thread-based fetching.
- **Server-Sent Events or WebSocket push.** Needs connection-loss and resume
  handling that polling of snapshots gets for free.
- **Keep only the last 20 runs.** An open tab could lose its run while the
  user still reads it; memory is not a constraint for one user.
- **Client-only cancel** (stop polling). The server would keep sending
  requests.
- **Job ids per deep search; synchronous deep search.** A city has at most
  one running job, so the path names it; a synchronous call blocks for
  minutes.
- **Shared multi-user server.** Not wanted; it would need auth and state
  isolation.

## Consequences

- Security rests on loopback, trusted hosts and the same-origin check; a
  local non-browser client without `Origin` is let through. The app must
  never bind to a public interface.
- Memory grows with each search until restart.
- The browser has no request budget (ADR 0005); the store cancels the
  deep searches of a run it replaces (`web_assets/store.js`).
- Thread, lock and registry ownership stays in `web.py`, not in the core
  (ADR 0006).
- Enforced by `tests/test_web_deep_search.py` and the other `tests/test_web_*.py`
  Flask-client tests.
