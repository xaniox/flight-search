# Architecture

How the `flight-search` CLI and its local browser app are built: which module owns what, how data flows, and which invariants tie the modules together, so a change lands in the right place. User-facing behaviour lives in the [README](../README.md) and [behaviour](behaviour.md); terms in the [glossary](glossary.md); the reasons behind each decision in the [ADRs](adr/INDEX.md). Code paths are relative to `src/flight_search/`.

## Context

```
 CLI (cli.py, argparse + rich) ─┐                        ┌─ Google Flights (search page)
                                ├─ search core (Python) ─┤     via fli, only in fli_api.py
 Browser ── HTTP ── web.py ─────┘          │             ├─ Google booking page (GetBookingResults)
 (Vue 3, web_assets/)  Flask + Waitress    │             │     via an offscreen Chrome in booking_browser.py
                       on 127.0.0.1        ├─ SQLite cache with history
                                           ├─ SerpApi, SearchApi (paid fallbacks, keyed HTTPS)
                                           │     via serpapi_api.py, searchapi_api.py
                                           ├─ airport snapshot (data/airports.csv, data/metros.toml)
 config.toml ──────────────────────────────┘  read by cli.py as parser defaults
```

- **CLI** subcommands: [command line](../README.md#on-the-command-line).
- **Browser app** `flight-search web`: a local single-user server; searches run as server-side jobs the page polls ([Browser](behaviour.md#browser), [ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).
- **Google Flights** answers every search first. Searching goes through the pinned `fli` library behind `fli_api.py`; the vendor phase of a market comparison loads Google's booking page in the offscreen Chrome of `booking_browser.py` and parses its response in `fli_api.py`. The reasons are in [ADR 0018](adr/0018-flight-data-from-a-pinned-fli-with-paid-fallbacks-for-empty-single-fetches.md) and [ADR 0015](adr/0015-browser-ota-vendor-prices.md).
- **Paid fallbacks** SerpApi and SearchApi return Google Flights data through a keyed HTTP API; they answer only a single fetch that `fli` left empty ([ADR 0018](adr/0018-flight-data-from-a-pinned-fli-with-paid-fallbacks-for-empty-single-fetches.md), [Paid fallbacks](behaviour.md#paid-fallbacks)).
- **Cache** of provider answers in one SQLite database that keeps every fetch, shared by CLI, browser, deep search, estimates and the market comparison history ([ADR 0017](adr/0017-provider-answers-kept-in-sqlite-as-an-append-only-history.md)).
- **Config file** `config.toml`, whose keys are the CLI option names ([ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md), [Configuration](behaviour.md#configuration)).

## Modules by responsibility

Imports mostly point from the adapters towards the data, but this is no strict layer order: `links.py` uses `combine.py`, `oneway.py` uses `search.py`. The search core (orchestration, search phases, provider) imports no argparse, rich or Flask ([ADR 0006](adr/0006-one-search-core-for-cli-and-browser.md)).

| Responsibility | Module | Owns |
|---|---|---|
| Adapters | `cli.py` | argparse for every subcommand, config merge, progress and debug output, exit codes |
| | `settings_file.py` | `config.toml` loading onto the argparse parsers |
| | `web.py` | Flask app, JSON API, the in-memory run registry and its background threads, mapping of form/link field names to core names |
| Presenters | `render.py` | CLI text tables and JSON payload |
| | `web_results.py`, `result_view.py` | browser view model: content IDs, sort keys, ranks, matrices, the combined booking link, each price's `fetched_at` and `stale` mark |
| | `coverage.py` | the one rule for a matrix cell's state |
| Orchestration | `roundtrip.py` | validate a round-trip query, resolve destinations, expand date pairs, estimate requests |
| | `search.py` | round-trip core `run_search` (discovery → shortlist → confirmation → cached pairs) and its result model |
| | `oneway.py` | one-way core: plan, run, group by city, estimate |
| | `deep_search.py` | plan, run and merge city-scoped follow-up jobs on a finished browser result |
| | `refresh.py` | plan, run and merge the refresh of stale prices of a finished browser result; the first shown prices and the placeholders (`PriceMarks`) |
| | `market_compare.py` | exact-itinerary market comparison: target lookup, physical matching, market fan-out, ranking and the browser payload |
| | `market_comparison.py` | run a planned comparison, settle it and save the result |
| | `market_history.py` | the market comparison in the history: its results as rows and back, and the stored comparison that answers a new one |
| Search phases and domain rules | `discover.py` | discovery, the shared batch planner `plan_batches`; each discovery job is a `store.LegQuery` |
| | `candidates.py` | candidates and per-city shortlist |
| | `detail.py` | confirmation, eligibility, ranking, round-trip fare comparison |
| | `combine.py` | `FlightOption`/`Itinerary` model, filters, open-jaw combination |
| | `leg_options.py` | the one rule what the cache answers for a leg and which trip destinations still need a request (`plan_leg` on the fetches' metadata, `resolve` with their flights), the fetch of only that rest (`fetch_leg_options`) and the pure lookup `cached_leg_options`: budget charge, cancel check; for a single fetch Google answered empty it calls `Fallbacks.buy` of the fallbacks it was given, when they may buy; `entry_answers`, whether an own entry answers its airport, for `plan_leg` and so for run, lookup and estimate alike; `flight_airports` turns the trip's sides (`trip_origins`, `trip_destinations`) and the `Direction` (`out` away from the trip's origins, `ret` back to them) into the flight's `origins` and `destinations`, the names `transport.LegTransport` and `fli_api.fetch_leg` take and `store.LegQuery` derives from its trip sides; `trip_destination` names the trip destination of an option |
| | `destinations.py`, `dates.py`, `windows.py` | destination choice and region membership, date pairs, time windows |
| | `search_setup.py` | `SearchInputError`, field-tagged parse helpers, store and budget factory, `off_reason` (why a paid provider's settings give no fallback), `build_fallbacks` (the active paid providers of one run or deep search) and their summary line |
| Provider | `fli_api.py` | the only module importing `fli`: batch caps, `RequestBudget`, conversion to project types, provider errors, catalogues, booking token, booking-response parsing |
| | `fallbacks.py` | the paid providers: the registry `PAID_CLIENTS` (name to client module, whose `LABEL` names it) and `label`; the fallback chain `Fallbacks` (the active providers of one job in order with their limits and counts) and its `buy` for a single fetch Google answered empty, one lock per airport so two fetches of one process never buy it twice; `read_only` gives a fetch that may read but not buy the same providers |
| | `paid_api.py`, `serpapi_api.py`, `searchapi_api.py` | the paid fallback clients: one request per single fetch, a timeout, empty answer versus `ProviderError`, the currency echo, conversion to `FlightOption`; `balance(api_key)` reads the searches left from the free account endpoint with a 10 s timeout; no message or log line names the key or the URL |
| | `transport.py` | what every transport shares, without `fli`: the call `LegTransport`, the failure `ProviderError` with `key_rejected` and `ends_job` |
| | `booking_browser.py` | offscreen headful-Chrome vendor-page fetch and response capture; the second path to Google |
| | `links.py` | offline Google Flights links through `fli_api` |
| Data | `store.py`, `sql/` | the flight store: `LegQuery`, `FareQuery`, `FlightStore`, `open_store`; statements in `sql/queries/*.sql`, schema steps in `sql/migrations/*.sql` |
| | `airports.py`, `airport_timezones.py` | airport snapshot, metros and city groups; time zones |
| | `markets.py` | vendored Google Flights market (`gl`) snapshot |
| | `config.py` | constants, `Region` and the region `europe`, `SearchSettings` |

**Browser** (`web_assets/`, no build step, [ADR 0011](adr/0011-browser-modules-without-a-build-step.md)): `main.js` bootstraps; `api.js` does HTTP and polling; `store.js` holds the one reactive store (form codec between link, localStorage and JSON body; estimate; search start, poll and cancel; runs and revisions; deep searches and refreshes; the count of ended jobs, `endedJobs`, after which the menu asks `/api/status` again); Vue components live in `form/`, `picker/` and `results/`. The header outside Vue has `theme.js` and `menu.js`, the menu panel with the request status from `/api/status`, whose texts and levels are in the pure `menu-status.js`. The texts and counts of a refresh are in the pure `refresh-marks.js`. Logic without Vue or DOM sits in pure modules tested with `node --test` ([AGENTS.md](../AGENTS.md#conventions)).

## Runtime flows

### Round trip in the CLI

1. `cli.main` picks the subcommand, loads `config.toml` for the commands it configures, and builds the parser with the file's keys as defaults. Conflicting destination options are a usage error ([ADR 0004](adr/0004-broad-destinations-in-batches-named-airports-alone.md)).
2. `roundtrip.prepare_roundtrip` validates (limits per [AGENTS.md](../AGENTS.md#hard-constraints)), resolves destinations, plans batches and expands date pairs.
3. The CLI opens the run's `FlightStore` and creates its `RequestBudget` (`search_setup.create_search_resources`); an enabled cache it cannot open stops the run with exit code 2 before any request. It estimates the requests the cache cannot answer (`uncached_requests`). `--dry-run` prints the plan and returns here; otherwise an estimate above `--max-requests` stops the run ([ADR 0005](adr/0005-requests-are-the-scarce-resource.md)).
4. `search.run_search` ([ADR 0003](adr/0003-two-phase-search-for-separate-one-way-tickets.md)):
   - **Discovery** `discover.run_discovery`: every date × (batches + single fetches) in a thread pool. Each job goes through `leg_options.fetch_leg_options`, then the local window and airline filters. Aborts when every request fails or failures pile up (eight in a row, or more than a tenth after 20 requests: `MAX_CONSECUTIVE_FAILURES` and `MAX_FAILURE_RATIO` in `discover.py`, shared with one-way; user view: [Requests, failures and diagnostics](behaviour.md#requests-failures-and-diagnostics)).
   - **Shortlist** `candidates.build_candidates` + `select_candidates`.
   - **Confirmation** `detail.confirm_options`: sequential, each city, day and direction of the shortlist once, with or without the cache; reuses discovery single fetches and a batch of exactly the city's other airports, otherwise fetches the city's airports. A single fetch whose paid fallback stayed open is neither reused nor stored, so its candidate stays unconfirmed and a deep search asks it again.
   - **Cached pairs** `search.load_known`: for cities with a discovery candidate, adds each (day, direction) known without a request, from the reusable discovery fetches of the run or fresh cache entries, and confirms pairs whose both directions are known. Skipped after a cancel.
5. `detail.rank_itineraries` combines legs, `links.attach_links` adds booking links, optionally `detail.add_roundtrip_comparison` fetches the round-trip fare of each city and date pair once, with or without the cache (budgeted, outside the estimate); `render` prints or writes JSON.

### One-way

`oneway.prepare_oneway` plans fetches with the same `plan_batches` (explicit destinations alone); `oneway.run_oneway` runs them in a thread pool with the same abort thresholds, groups results by city and adds fresh cached single-airport fetches for cities already in the result (`oneway.load_cached`). One-way shares fetch, cache and filters with round trip but is its own core ([ADR 0006](adr/0006-one-search-core-for-cli-and-browser.md)). Its fetches are `store.LegQuery`s like those of round trip, so a one-way fetch and a round-trip fetch of the same airports, day, window and settings share one cache entry, in whatever order the airports were given.

### Browser search with polling

| Step | Browser | Server |
|---|---|---|
| Page load | `search-form.js` loads `/api/catalogs`; a link opened from outside fills its mode's form and replaces that mode's saved form, otherwise the form is restored from localStorage (`store.restoreForm`), with defaults from the catalogs | `web.catalogs`: airports, regions, countries, airlines, defaults in link field names, rolling dates from today |
| Estimate | `store.updateEstimate` → `POST /api/estimate` | same parse and `prepare_*` as a start; `uncached_requests` → `{requests, over_limit, warnings}` |
| Start | `store.submitSearch` → `POST /api/searches` | opens the run's own store (an unusable cache answers 500 and starts nothing), registers the run, starts a daemon thread, answers 202 `{id}`; the store closes when the run ends, and a failing close is only logged, so the run keeps its end |
| Run | | `run_search` or `run_oneway` with the run as progress sink; on finish the run stores the core result and its payload, stamped with a new `revision` |
| Poll | `api.pollSearch` reports progress while the run is running; then `store.showRun` takes the result. Later deep-search updates of that run go through `applyAnswer` (only a newer `revision`) and `takeState` (city actions) | `GET /api/searches/<id>`: status, phase and progress; once finished, `result` with its `revision` and the deep-search `actions`, which can change without a new revision |
| Status | `menu.js` loads `/api/status` on page load and, through the watch in `main.js`, again when `store.endedJobs` grows, that is after every end the store sets on a run, deep search, refresh or market comparison | `web.status`: `version`, the read-only `settings` from the server start (`create_app(config_file=…)`), and per paid provider in chain order its `state`, `off_reason`, `max_requests` and, for an active one asked now in parallel through its client's `balance` in `fallbacks.PAID_CLIENTS`, `balance` or `balance_error` (`key_rejected` for HTTP 401/403, `ProviderError.key_rejected`, else `unavailable`) with `checked_at` |
| Book | `store.bookingLink` forms `…/booking?outbound&return` from two content IDs | checks the combination and redirects to the link from `links.itinerary_url` |

The result payload holds rows with content IDs, sort keys, core rank and matrices, and per price its fetch time and whether it is stale (`create_app(stale_after=…)`, `store.stale_check`); the browser sorts, groups and pages, and derives and ranks combinations from the IDs. Terms: [run and revision](glossary.md#terms); reasons: [ADR 0010](adr/0010-the-backend-sends-a-view-model-with-content-ids.md).

### Deep search

City-scoped follow-up on a finished browser search, planned from that run's query and result, not from the form (kinds in the [glossary](glossary.md#terms); [ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).

- **Choices** `GET …/cities/<key>/deep-search` → `deep_search.deep_search_choices`: per kind the estimated requests, for round trip also the pairs; only for a finished search.
- **Start** `POST …/deep-search` → `plan_deep_search` on the current result → one action per city (a second start for the same city is refused) → a daemon thread with its own store, opened from the server's cache settings before the 202 (an unusable cache answers 500), and an unlimited `RequestBudget`. The job fetches sequentially **without** a lock, then merges into the *current* result under the run's merge lock (parallel city jobs serialise there), rebuilds the payload and bumps the revision. Failures differ by mode: a round-trip job stops at a failed fetch (`FetchFailed`) and keeps what it fetched; a one-way job records the failure and goes on. A failing cache ends a job of either mode with the error and keeps what it fetched (`search.CacheFailed`, a `FetchFailed` and a `StoreError`).
- **Poll** `store.watchActions` polls while any deep search, refresh or market comparison runs; a start counter per job ignores answers to polls sent before the latest start.
- **Cancel** `POST …/deep-search/cancel` sets the city's event; what was fetched is merged.

### Price refresh

Fetches the stale prices of a finished browser result again. It sends only queries a later search reads, and builds the refreshed days from the cache with the functions, the lifetime and the paid providers of the next search, so that search shows the same without a request. In rare cases an old price stays with its stale mark, for example when the job's limit of paid requests is used up or a part of a batch failed; another refresh or a new search helps. A refresh runs like a deep search, with these differences:

- **Estimate** `GET …/refresh?scope=city&city=<key>`, for one card `scope=card` with the `id` of its one-way flight or its date pair (`<city>|<depart>|<return>`), or for all cities `scope=all` → `refresh.plan_refresh` on a store that reads nothing older than `stale_after`: the Google requests. It plans with the stale marks as shown, also in a page left open.
- **Start** `POST …/refresh` with the `scope` and its `city` or the `id` of the card holds the city, which refuses a deep search or another refresh of it, and answers the job's id. `all` holds every city with a stale price except those another job holds, which the job names as `skipped`. A one-way job stops asking after as many failures as a search. After the fetches the job opens a second store with the cache lifetime under the run's merge lock and builds the refreshed days from it.
- **Result** `result.refreshes` by job id. A changed price carries `was`, a city its number of `stale` prices and its placeholders in `gone`; the run keeps `was` and `gone` until the next search. `result.refreshable` is false without the cache, and the browser then offers no refresh.
- **Cancel** `POST …/refreshes/<job>/cancel`; what was fetched is merged.

### Market comparison

An explicitly started job comparing exact flights (ADR 0015). The CLI takes
the readable IDs and looks up the flights in the shared history.
`market_comparison.comparison_slot` holds `market-comparison.lock` to reserve
one comparison per cache across the CLI and browser. Started requests finish
before the slot is released.
`market_compare.resolve_target` turns the browser's IDs into the exact
`FlightOption`s; a pair uses `web_results.confirmed_pairs`, a combination uses
the run's `OutboundProjection`. `ComparisonTarget.adults` is the count the
comparison prices; `ComparisonTarget.settings` derives its search settings once.

- **Stored link** `GET /api/market-comparison`: looks up the shared flight ID
  and travel settings in history without starting a search.
- **Estimate** `GET …/market-comparison`: resolves the ID fields and the
  optional whole-number `adults` (absent means the search's count), returns the
  markets, shopping and vendor pages, passes, time and `over_limit`, and as
  `stored` the last comparison in the history that answers this one, null
  without one or without a usable cache.
- **Start** `POST …/market-comparison`: checks the `Origin` header and the
  body, reserves the one comparison slot (409 when taken), opens the
  comparison's own store (500 for an unusable cache, without a request) and
  starts one daemon thread; unknown target 404, malformed kind, non-string IDs
  or invalid adults 400. A step failing after the reservation closes the store
  and frees the slot before the answer; a thread that cannot start ends the
  comparison as error with 500. The thread calls
  `market_comparison.run_market_comparison` and closes the store before
  publishing the result and freeing the slot.
- **Cancel** `POST …/market-comparison/cancel`: sets the run's event, 409 when
  none is running or the job thread has already fixed the end status
  (`_SearchRun.settle_comparison`), so browser and history agree.

The job searches the own market (`SearchSettings.country`) alone first, then the
others, each with one-way searches at the departure hour through
`fli_api.detail_results`, never from the cache, and matches the same physical
flights. For these it reads the vendor prices from Google's booking pages in an
offscreen Chrome (`booking_browser.py`), and last those of one round-trip ticket
for the own and the cheapest markets; why it goes gently: [ADR
0015](adr/0015-browser-ota-vendor-prices.md). Markets rank by
`MarketResult.best_total`, the lower of the round-trip ticket and separate
tickets. With the cache on, the result, also of a cancelled or failed run, goes
in one transaction to tables of its own
([schema](../src/flight_search/sql/migrations/), [ADR
0017](adr/0017-provider-answers-kept-in-sqlite-as-an-append-only-history.md)); a
failed write sets `history_save_failed` in the comparison state.
`market_history.stored_comparison` turns the last complete comparison of the
same flights back into results, which `market_compare.comparison_payload` shows
like fresh ones.

### Request estimate and cached pairs

`discover.plan_batches` is the one planner for estimate, progress totals and run ([ADR 0005](adr/0005-requests-are-the-scarce-resource.md)). CLI and browser estimate the same way (`roundtrip.uncached_requests`, `oneway.uncached_requests`): count the planned fetches for which the cache leaves a trip destination open. One rule decides that for run, lookups and estimate ([ADR 0017](adr/0017-provider-answers-kept-in-sqlite-as-an-append-only-history.md)): `leg_options.plan_leg` takes a cached batch, its rows of an airport replaced by a non-empty single fetch of that airport that is not older; an airport's own entry is its first non-empty one in the order `fli`, then every paid provider in the order of `settings_file.PAID_PROVIDERS`, active or not, which are read whatever the time window (`leg_options.entry_answers` on the entries' `option_count`); without the batch it takes every airport with a single fetch, also an empty one. Only whether a single fetch's paid fallback is still open (`fallback_pending`) depends on the active providers a lookup or run passes, so the estimate takes no fallbacks. Each airport without a single fetch comes from the newest cached batch of a part of the query that holds it and is newer than the batch, or from any such part without the batch, so a rest fetched under a shorter TTL still answers; else from the batch, or it stays open. `fetch_leg_options` sends that rest as one request with all origins and caches it under its own query; batch rows never become a single fetch. `plan_leg` decides on the fetches' metadata alone (`FlightStore.latest_fetch`, `FlightStore.single_fetches`, `FlightStore.batch_parts`); `leg_options.resolve` then reads the flights of the chosen fetches (`FlightStore.flights`) and plans again without a fetch whose flights cannot be read. The estimate asks `plan_leg` only, so such an entry still counts as cached but costs a request in the run; a round trip with at least one batch adds an upper bound for confirmation, and the fare comparison is not counted. `RequestBudget` enforces `--max-requests` live; the browser only warns above it; deep searches have no budget. Pairs known from the cache are added without requests through pure lookups (`detail.cached_options`, `oneway.cached_oneway`, `leg_options.cached_leg_options`).

### Cancellation and threads

| Who cancels | What stops | Where |
|---|---|---|
| Adapter, through a `threading.Event` the core checks before each fetch | round-trip phases end on `SearchCancelled`; one-way marks the fetch skipped and `run_oneway` raises `OnewayCancelled` | `leg_options.check_cancelled`, `oneway.run_oneway` |
| Ctrl-C in the CLI | during a pooled phase the queued requests are cancelled and running ones end; in the sequential phases the current request ends; the CLI exits 130 | `discover.run_discovery`, `oneway.run_oneway`, `cli.py` |
| Browser cancel `POST /api/searches/<id>/cancel` | the run ends as `cancelled` and publishes no result | `web.py` |
| Starting a search while the other mode's search runs | after confirmation the client waits for the other start's ID, asks the server to cancel it, then stops polling; without confirmation or if that cancel fails, no new search starts | `store.submitSearch` |
| Deep-search or refresh cancel | one event per job; fetched data is merged | `web.py` |

Threads: Waitress HTTP workers; one daemon thread per search, deep search, refresh and market comparison; a thread pool for discovery, one-way and the searches of a market comparison; a short-lived pool per `GET /api/status` that asks the providers' balances at the same time; confirmation, fare comparison, deep search and refresh run sequentially ([ADR 0003](adr/0003-two-phase-search-for-separate-one-way-tickets.md)). Shared state is guarded by locks in `web.py` (registry, run state, merges of deep searches and refreshes, the one comparison slot), `fli_api.RequestBudget`, `fallbacks.Fallbacks` (the paid requests of one job), one lock per single-fetch identity in `fallbacks` (two jobs of one process never buy the same airport twice) and `store.FlightStore` (one connection per store, one lock per call; parallel jobs have their own store and connection on the same database file in WAL mode). The run registry lives in memory until the server restarts and is never pruned ([ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).

## Data

- **Cache** (`store.py`, [ADR 0017](adr/0017-provider-answers-kept-in-sqlite-as-an-append-only-history.md)): one SQLite file `cache.sqlite3`; its schema with a comment on every table and column is `sql/migrations/`. A `leg_query` row is one identity: provider, the trip's sides `trip_origins` and `trip_destinations` (upper case, unique, sorted; the flight's `origins` and `destinations` and `single` are generated from them), day, direction, coarse hour window (`'{}'` for none) and settings, with no search phase, so discovery, confirmation, one-way and deep search share it. A paid fallback's entry has its provider and no time window, so every window reads it. Every successful fetch, also an empty one, appends a `leg_fetch` row with its time and payload format (an option read back carries that time as `FlightOption.fetched_at`, which the payload leaves out; a fresh fetch is dated by the store's clock also with the cache off), and each option a `flight_option` row with query columns and the option as JSON (`combine.OPTION_ADAPTER`); round-trip fares go to `roundtrip_fetch`, with `NULL` for no fare. The views `option_view` (one row per option) and `fetch_view` (one row per fetch, also an empty one) serve queries of your own. Nothing is deleted. A read takes the newest fetch within the TTL whose format is at least `store.MIN_READABLE_FORMAT`; an option the adapter rejects makes the fetch a miss. The payloads are unfiltered options; the exact window and airline filters run after the cache, so changing them within the coarse window costs no request. Writes run in one `BEGIN IMMEDIATE` transaction; `open_store` sets WAL, foreign keys and the busy timeout, runs the missing schema steps under `PRAGMA user_version` and raises `StoreUnavailable` for a file it cannot use; any later SQLite error is a `StoreError`, which the run paths pass on instead of counting it as a failed request. With the cache off, the store opens no file. Location, lifetime and switches: [Requests, failures and diagnostics](behaviour.md#requests-failures-and-diagnostics).
- **Airport data** ([ADR 0008](adr/0008-airport-data-snapshot.md), time zones [ADR 0013](adr/0013-time-zones-from-airportsdata.md); user view: [Airport data](behaviour.md#airport-data)): `scripts/refresh_airports.py` writes `data/airports.csv` into the package. `destinations.in_region` applies the region `europe` (`config.EUROPE`) at runtime, `airports.build_city_groups` reads `data/metros.toml` into `CityGroup`s, and `airport_timezones.py` takes time zones from `airportsdata`.
- **Config file** ([ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md); location, keys, precedence and errors: [Configuration](behaviour.md#configuration)): `settings_file.apply_defaults` sets its keys, the argparse `dest` names, as parser defaults; `oneway` applies only `ONEWAY_CONFIG_KEYS` (`cli.py`). The browser's defaults come from parsing a synthetic `roundtrip` command, so the file feeds the form.

## Cross-cutting

### Input errors and exit codes

Search-domain validation errors derive from `search_setup.SearchInputError` and carry `field` and `warnings`; the date and clock parsers raise `ValueError` subclasses with an optional `field`, which `search_setup.checked` wraps into the caller's error type. `web.py` answers a `ValueError` from parsing with 400 `{error}`, its warnings appended to the text, plus `field` mapped to the form name when known; core error texts are the UI texts ([ADR 0012](adr/0012-english-ui-with-errors-at-the-field.md)). A failure inside a browser job is not an HTTP error: the run ends with status `error` and its message.

| CLI exit | Meaning |
|---|---|
| 0 | success or `--dry-run` |
| 1 | no candidates, itineraries or flights |
| 2 | usage, input, config, airport data, unusable cache, abort and output errors, and errors of the search run itself, a failing cache included |
| 130 | Ctrl-C, scope in [Cancellation and threads](#cancellation-and-threads) |

Web statuses: 400 input, unknown deep-search or market-comparison kind, unknown refresh scope or untrusted host; 403 cross-origin POST; 404 unknown search, city, flight combination, card or comparison target; 409 search without a result, a deep search or refresh already running for the city, nothing stale to refresh, a refresh without the cache, no deep search or refresh to cancel, or a market comparison already running, none to cancel or one past its end status; 413 oversized body; 500 airport data, an unusable cache or booking link. Hosts are limited to `localhost`/`127.0.0.1` ([ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).

### Logging and diagnostics

Modules log at DEBUG to `logging.getLogger(__name__)`. `--debug` (default on for `web`) attaches a console handler in `cli.py` to the `flight_search` logger and to fli's transport logger; it prints through the stderr console shared with progress, so stdout keeps only results. `fli_api` silences fli's own logger below ERROR. The application writes no log files.

### Link building

`links.py` builds booking links offline from airline, flight number, airports and date through the booking token in `fli_api`; if that fails it falls back to a route/date search URL. Links cost no requests; a `fli` update must re-check the encoder ([ADR 0018](adr/0018-flight-data-from-a-pinned-fli-with-paid-fallbacks-for-empty-single-fetches.md), [Google Flights links](behaviour.md#google-flights-links)). The combined two-ticket link is built by the server on demand: `web_results.py` checks the two content IDs and `web.py` redirects.

## Where to change what

| Change | Touch | Tests |
|---|---|---|
| CLI option | `cli._build_parser` (the `dest` becomes the config key); the query dataclass and `prepare_*` in `roundtrip.py`/`oneway.py`; for `oneway`, `ONEWAY_CONFIG_KEYS` if configurable. Validation raises a `SearchInputError` subclass with `field` | `tests/integration/test_config_file.py`, `tests/integration/test_input_errors.py`, `tests/integration/test_search_settings.py`, `tests/integration/test_output.py` |
| Form/API field | the option name is the field name ([ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md)): `web._parse_fields` maps it to the core name, `_json_defaults` gives defaults, `_FORM_FIELD` places errors; in `store.js` the field list `fieldOrder`, `roundtripOnly` for round-trip-only fields, `searchFields` and the restore path `restoreForm`; the component in `form/`; texts per the [glossary](glossary.md#ui-wording) | `tests/integration/test_form_input.py`, `tests/js/restore-form.test.js`, `tests/e2e/test_browser_form_state.py` |
| Result view | rules and core ranking in Python (`web_results.py`, `result_view.py`, `coverage.py`), IDs stay content-based ([ADR 0010](adr/0010-the-backend-sends-a-view-model-with-content-ids.md)); display, sorting and grouping in the pure browser modules and `results/` | `tests/integration/test_results_view.py`, `tests/js/view-model.test.js`, `tests/js/matrix.test.js` |
| Market comparison | `market_comparison.py` (execution and settlement), `market_compare.py` (target, matching, job, payload), `market_history.py` (history), `booking_browser.py` (Chrome), `fli_api.py` (booking response parsing), `web.py` (job state/routes), `results/market-compare-*` (dialog/toast) ([ADR 0015](adr/0015-browser-ota-vendor-prices.md)) | `tests/integration/test_market_comparison.py`, `tests/integration/test_market_vendors.py`, `tests/integration/test_stored_comparison.py`, `tests/unit/test_market_matching.py`, `tests/unit/test_booking_browser.py`, `tests/e2e/test_browser_market_compare.py` |
| Provider call | Google searches only through `fli_api.py`, its booking pages through `booking_browser.py`, the paid fallbacks through their clients and `fallbacks.py` ([ADR 0018](adr/0018-flight-data-from-a-pinned-fli-with-paid-fallbacks-for-empty-single-fetches.md)); fetching through `leg_options.py`; planning in `discover.plan_batches` so estimate, progress and run agree ([ADR 0005](adr/0005-requests-are-the-scarce-resource.md)); the fake provider in `tests/support/fake_flights.py` follows | `tests/integration/test_google_requests.py`, `tests/integration/test_paid_fallbacks.py`, `tests/integration/test_request_budget.py`, `tests/unit/test_provider_requests.py` |
| Cache identity, payload or schema | `store.LegQuery` (identity), `store.py` and `sql/queries/*.sql` (statements), a new numbered step in `sql/migrations/` (never edit one that is on `main`). A new option field whose default is wrong for older fetches, or an incompatible payload change, raises `store.OPTION_FORMAT` and `store.MIN_READABLE_FORMAT`; a changed identity form silently splits entries and costs requests; estimate and run must use the same queries | `tests/integration/test_cache.py`, `tests/unit/test_store.py`, `tests/unit/test_reused_answers.py` |
| Region or metro | the built-in regions in `config.BUILT_IN_REGIONS`, the region `europe` as `config.EUROPE`, membership in `destinations.in_region`, the load checks of own regions in `settings_file._regions`; metros (city groups) in `data/metros.toml`; config regions are user data ([Configuration](behaviour.md#configuration)) | `tests/integration/test_destinations.py`, `tests/integration/test_airport_data.py`, `tests/integration/test_config_file.py`, `tests/unit/test_airports.py` |
| Market snapshot | `data/markets.csv`, regenerated by `scripts/refresh_markets.py` and read/validated by `markets.load_markets` | `tests/integration/test_market_comparison.py` |
| Request status (menu) | `web.status` and `_provider_status` (endpoint), `search_setup.off_reason` and `balance` in the paid clients (account lookup), `menu-status.js` (texts, levels), `format.js` (durations, times), `menu.js` and `index.html` (panel, dot), `store.endedJobs` (when to ask again) | `tests/integration/test_request_status.py`, `tests/js/menu-status.test.js`, `tests/js/format.test.js`, `tests/js/store.test.js`, `tests/e2e/test_browser_menu.py` |
| Run, deep-search or refresh lifecycle | `web.py` (registry, run state, actions, refreshes, merge lock), `deep_search.py` and `refresh.py` (plan, run, merge per mode), `store.js` (start, poll, `showRun`/`applyAnswer`/`takeState`, cancel); keep revisions and start counters | `tests/integration/test_jobs.py`, `tests/integration/test_deep_search.py`, `tests/integration/test_refresh.py`, `tests/js/store.test.js`, `tests/js/refresh-marks.test.js`, `tests/e2e/test_browser_deep_search.py`, `tests/e2e/test_browser_refresh.py` |

Where tests go: [ADR 0019](adr/0019-test-requirements-at-the-cheapest-stable-interface.md).
