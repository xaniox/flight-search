# Architecture

How the `flight-search` CLI and its local browser app are built. User-facing behaviour lives in the [README](../README.md) and [behaviour](behaviour.md); terms in the [glossary](glossary.md); the reasons behind each decision in the [ADRs](adr/INDEX.md). Code paths are relative to `src/flight_search/`.

## Context

```
 CLI (cli.py, argparse + rich) ─┐                        ┌─ Google Flights (search page)
                                ├─ search core (Python) ─┤     via fli, only in fli_api.py
 Browser ── HTTP ── web.py ─────┘          │             └─ offline booking links (links.py)
 (Vue 3, web_assets/)  Flask + Waitress    │
                       on 127.0.0.1        ├─ JSON disk cache  (~/.cache/flight-search)
                                           ├─ airport snapshot (data/airports.csv, data/metros.toml)
 config.toml (~/.config/flight-search) ────┘  read by cli.py as parser defaults
```

- **CLI** `flight-search roundtrip|weekend|oneway|airports|refresh-airports|web` ([command line](../README.md#on-the-command-line)).
- **Browser app** `flight-search web`: a local single-user server; searches run as server-side jobs the page polls ([Browser](behaviour.md#browser), [ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).
- **Google Flights** is the only provider, reached through the pinned `fli` library (package `flights`) behind `fli_api.py`. The import rule is in [AGENTS.md](../AGENTS.md#hard-constraints), the reasons in [ADR 0002](adr/0002-google-flights-through-a-pinned-fli-wrapped-by-fli-api.md).
- **Disk cache** of provider answers, shared by CLI, browser, deep search and estimates.
- **Config file** `config.toml`, whose keys are the CLI option names ([ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md), [Configuration](behaviour.md#configuration)).

## Modules by responsibility

The groups run from the adapters down to the data and describe responsibilities, not a strict layer order: imports mostly point downwards, but some cross groups or stay within one, for example `links.py` uses `combine.py`, `refresh.py` uses `fli_api.py` and `oneway.py` uses `search.py`. The search core (orchestration, search phases, provider) imports no argparse, rich or Flask ([ADR 0006](adr/0006-one-search-core-for-cli-and-browser.md)).

| Group | Module | Responsibility |
|---|---|---|
| L5 adapters | `cli.py` | argparse for every subcommand, config merge, Rich progress and debug log handler, exit codes; imports `web` lazily for `web` |
| | `settings_file.py` | `config.toml` loading onto the argparse parsers |
| | `web.py` | Flask app factory, JSON API, `_SearchRun` registry, background threads, mapping of form/link field names to core names |
| L4 presenters | `render.py` | CLI text tables and JSON payload |
| | `web_results.py` | browser projections: content IDs, sort keys, ranks, outbound-first index, combined booking link, pending cities |
| | `result_view.py` | browser price matrices (round trip, one-way) and the full one-way view |
| | `coverage.py` | matrix cell state rule (`excluded` > `found` > `estimate` > `failed` > `empty`) |
| L3 orchestration | `roundtrip.py` | validate a round-trip query, resolve destinations, expand date pairs, estimate requests (`prepare_roundtrip`, `uncached_requests`) |
| | `search.py` | round-trip core `run_search`: discovery → shortlist → confirmation → load cached pairs; result model; deep-search helpers |
| | `oneway.py` | one-way core: `prepare_oneway`, `run_oneway`, grouping by city, merging city fetches |
| | `deep_search.py` | plan, run and merge city-scoped follow-up jobs on a finished browser result |
| L2 search phases and domain rules | `discover.py` | phase 1 (batched discovery) plus the shared batch planner `plan_batches` and cache key `batch_key` used by one-way and the estimate |
| | `candidates.py` | candidates from screens × date pairs, per-city shortlist, request estimate |
| | `detail.py` | phase 2 confirmation, reuse of single fetches, eligibility filter, ranking, round-trip fare comparison |
| | `combine.py` | `FlightOption`/`Itinerary` model, provider result → option, filters, open-jaw combination |
| | `leg_options.py` | cache-or-fetch one leg (budget charge, hooks, cancel check) |
| | `destinations.py`, `dates.py`, `windows.py` | destination choice, date pairs, time windows (coarse hour window for Google, exact local filter) |
| | `search_setup.py` | `SearchInputError`, field-tagged parse helpers, airline codes, cache + budget factory |
| L1 provider | `fli_api.py` | the only module importing `fli`: thread-safe wrapper, batch caps, `RequestBudget`, conversion of results to `FlightOption`, IATA code strings for airports, own provider-error type, settings validation, airline and airport catalogues, booking token |
| | `links.py` | offline Google Flights deep links through `fli_api` |
| L0 data | `cache.py` | JSON disk cache |
| | `airports.py`, `airport_timezones.py`, `refresh.py` | airport snapshot, metros and city groups, default region; IANA zones; OurAirports refresh |
| | `config.py` | constants and `SearchSettings` |

**Browser** (`web_assets/`, no build step, [ADR 0011](adr/0011-browser-modules-without-a-build-step.md)): `api.js` (HTTP, polling every 350 ms) → `store.js` (one reactive store via provide/inject: form codec link ↔ localStorage ↔ JSON body, estimate debounce, search submit/poll/cancel, run revisions, deep-search orchestration) → Vue components in `form/`, `picker/picker-field.js` and `results/`. Pure modules without Vue or DOM, tested with `node --test tests/js`: `view-model.js` (sort, rows, city groups), `matrix.js` (price matrix, combination grid), `format.js` (en-GB formats), `picker/core.js` (combobox state machine), `form/field-errors.js`. `main.js` bootstraps, `theme.js` switches light/dark, `vendor/` holds the vendored Vue ESM build.

## Runtime flows

### Round trip in the CLI

1. `cli.main` picks the subcommand, loads `config.toml` only for commands it configures, and builds the parser with the file's keys as defaults (`settings_file.apply_defaults`). Destination conflicts exit 2 (`_dest_conflict`, [ADR 0004](adr/0004-broad-destinations-in-batches-named-airports-alone.md)).
2. `roundtrip.prepare_roundtrip` validates (home-airport limit per [AGENTS.md](../AGENTS.md#hard-constraints); at most 100 000 date pairs), resolves destinations, plans batches and computes the estimate.
3. The CLI opens the cache and estimates the requests it cannot answer (`uncached_requests`). With `--dry-run` it prints the plan with that estimate and returns 0 here, before any budget check. Otherwise an estimate above `--max-requests` exits 2 ([ADR 0005](adr/0005-requests-are-the-scarce-resource.md)).
4. `search_setup.create_search_resources` creates `Cache` and `RequestBudget`.
5. `search.run_search` ([ADR 0003](adr/0003-two-phase-search-for-separate-one-way-tickets.md)):
   - **Discovery** `discover.run_discovery`: every date × (batches + single fetches) in a `ThreadPoolExecutor` (`--concurrency`, default 6). Each job goes through `leg_options.fetch_leg_options`, then local window and airline filters, keeping the cheapest per airport and day. Aborts with `DiscoveryAborted` when failures pile up (thresholds in [Requests, failures and diagnostics](behaviour.md#requests-failures-and-diagnostics), shared with one-way).
   - **Shortlist** `candidates.build_candidates` + `select_candidates` (`--per-city` per city, `--max-candidates` overall).
   - **Confirmation** `detail.confirm_options`: sequential, per candidate and direction; reuses discovery single fetches, otherwise fetches the city's airports.
   - **Cached pairs** `search.load_known` adds every pair answerable from fresh cache. Skipped after a cancel.
6. `detail.rank_itineraries` combines legs (open jaws within a city), `links.attach_links` adds booking links, optionally `detail.add_roundtrip_comparison`; `render` prints or writes JSON.

### One-way

`cli._run_oneway` → `oneway.prepare_oneway` (origin limit per [AGENTS.md](../AGENTS.md#hard-constraints); explicit destinations fetched alone; `plan_batches`; estimate = days × (batches + explicit airports)) → `oneway.run_oneway`: a thread pool over `plan.fetches`, each `fetch_oneway` keyed by `discover.batch_key` with the origins sorted. A one-way fetch therefore reuses a round-trip outbound discovery entry only when the round trip's home airports are already in sorted order and day, batch, departure window and settings match; round-trip discovery keys keep the home order as given. A `_Tally` (lock + `aborted` event) applies the same abort thresholds (`OnewayAborted`). Results are grouped by city and merged with fresh cached single-airport fetches (`oneway.load_cached`). One-way shares fetch, cache and filters with round trip but is its own core ([ADR 0006](adr/0006-one-search-core-for-cli-and-browser.md)).

### Browser search with polling

| Step | Browser | Server |
|---|---|---|
| Page load | `search-form.js` loads `/api/catalogs`, then fills the form from the link, else localStorage | `web.catalogs`: airports, regions, countries, airlines, defaults in link field names; dates roll over 14 days from today |
| Estimate | `store.updateEstimate`, 300 ms debounce → `POST /api/estimate` | same parse and `prepare_*` as a start; `uncached_requests` → `{requests, over_limit}` |
| Start | `store.submitSearch` → `POST /api/searches` | registers `_SearchRun` in `runs` under `runs_lock`, starts a daemon thread, answers 202 `{id}` |
| Run | | `execute_roundtrip` (`run_search`) or `execute_oneway` (`run_oneway`); `_SearchRun` is the progress sink; `finish` stores the core result and its payload, stamped with a new `revision` |
| Poll | `api.pollWhile` every 350 ms → `GET /api/searches/<id>`; `applyAnswer` takes the result data only if its `revision` is newer, `takeState` merges the city actions on their own path | `_SearchRun.snapshot`: status, phase and progress at the top level, during discovery without a result; once there is one, `result` holds the payload with its `revision` and the deep-search `actions`, which can change without a new revision |
| Book | `GET /api/searches/<id>/booking?outbound&return` | redirect to the combined link from `links.itinerary_url` |

The result payload holds rows with content IDs (blake2b of the content), sort keys, core rank and matrices; the browser sorts, groups and pages only, and derives combinations from the IDs. Terms: [run and revision](glossary.md#terms); reasons: [ADR 0010](adr/0010-the-backend-sends-a-view-model-with-content-ids.md).

### Deep search

City-scoped follow-up on a finished browser search, planned from that run's query and result, not from the form (kinds in the [glossary](glossary.md#terms); [ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).

- **Choices** `GET …/cities/<key>/deep-search` → `deep_search.deep_search_choices` → `{choices: [{kind, requests, pairs}]}`; 409 unless the search finished (running, cancelled or failed).
- **Start** `POST …/deep-search` → `plan_deep_search` on the current result → `_SearchRun.begin_action` (per-city `Event`; 409 if one runs for that city) → daemon thread with an unlimited `RequestBudget`. The job fetches sequentially **without** a lock, then merges into the *current* result under `run.loading` (serialises merges of parallel city jobs), rebuilds the payload and bumps the revision. A fetch error (`FetchFailed`) keeps what was fetched.
- **Poll** `store.watchActions` polls while any action runs; a per-city start counter ignores polls sent before the latest start.
- **Cancel** `POST …/deep-search/cancel` sets the city's event (409 if none runs); fetched data is merged.

### Request estimate and cached pairs

`discover.plan_batches` is the one planner for estimate, progress totals and run ([ADR 0005](adr/0005-requests-are-the-scarce-resource.md)). CLI and browser estimate the same way (`roundtrip.uncached_requests`, `oneway.uncached_requests`; with `--no-cache` the full estimate) and `RequestBudget` enforces `--max-requests` live. The estimate counts only planned fetches whose key is not fresh in the cache: exact for one-way and for round-trip discovery; a round trip with at least one batch adds an upper bound of `max_candidates × 2` for confirmation, one with only explicit airports adds nothing. The browser only warns above `max_requests`; deep searches have no budget. After a run, pairs answerable from the cache are confirmed without requests through pure lookups (`detail.cached_options`, `oneway.cached_oneway`, `leg_options.cached_leg_options`).

### Cancellation, threads, locks

| Mechanism | Owner | Where |
|---|---|---|
| Cancel `threading.Event`, checked before each fetch: `check_cancelled` raises `SearchCancelled`; round-trip phases stop on it, one-way's `fetch_oneway` marks the fetch skipped and `run_oneway` then raises `OnewayCancelled` | adapter creates it, core checks it | `leg_options.check_cancelled`, `oneway.run_oneway` |
| Ctrl-C in the CLI during submission, collection or the round-trip comparison: every queued request is cancelled, running ones end, the CLI prints "Cancelled." and exits 130, for `roundtrip` and `oneway` | core pool, `cli.py` | `discover.run_discovery`, `oneway.run_oneway`, `cli.py` |
| Browser cancel `POST /api/searches/<id>/cancel` sets `run.cancel`; `finish` marks the run `cancelled` | `web.py` | `_SearchRun.request_cancel` |
| Browser client: starting a search cancels the other mode's active search and aborts its polling (`AbortController`) | `store.js` | `submitSearch` |
| Deep-search cancel: one event per city in `_action_cancels` | `web.py` | `cancel_action` |
| Locks: `runs_lock` (registry), `_SearchRun._lock` (state, actions), `_SearchRun.loading` (deep-search merges), `RequestBudget._lock`, `Cache._lock` (stats) | | `web.py`, `fli_api.py`, `cache.py` |
| Threads: Waitress HTTP workers; one daemon thread per search and per deep search; a pool (default 6) for discovery and one-way; confirmation and deep search sequential | | [ADR 0003](adr/0003-two-phase-search-for-separate-one-way-tickets.md) |

The run registry lives in memory until the server restarts and is never pruned ([ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).

## Data

- **Cache** (`cache.py`): one JSON file per key, named by the SHA-256 of the sorted key JSON, holding `{created, key, payload}`, written atomically; `get` ages by `created`, `fresh` by file mtime; no eviction. Leg keys (`phase` `discover` or `detail`) carry airports, date, direction, coarse hour window and settings, and their payloads are the unfiltered options as serialised `FlightOption`s; filters run after the cache. Comparison keys (`phase` `roundtrip`) carry airports, both dates and settings, and hold a price or `"none"`. Discovery keys carry `format` for invalidation, and strict decoding turns old shapes into misses. Location, lifetime and switches: [Requests, failures and diagnostics](behaviour.md#requests-failures-and-diagnostics).
- **Airport data** (dataset and city grouping: [ADR 0008](adr/0008-airport-data-snapshot-and-time-zones.md); user view: [Airport data](behaviour.md#airport-data)): `flight-search refresh-airports` and `scripts/refresh_airports.py` both call `refresh.refresh_airports`, which writes `data/airports.csv` into the package. `airports.in_default_region` applies the default region at runtime, `airports.build_city_groups` reads `data/metros.toml` into `CityGroup`s, and `airport_timezones.py` takes time zones from `airportsdata`.
- **Config file** ([ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md); location, keys, precedence and errors: [Configuration](behaviour.md#configuration)): `settings_file.load` reads it, `settings_file.apply_defaults` sets its keys, the argparse `dest` names, as parser defaults. `oneway` applies only `ONEWAY_CONFIG_KEYS` (`cli.py`). The browser's defaults come from parsing a synthetic `roundtrip` command, so the file feeds the form.

## Cross-cutting

### Input errors and exit codes

Search-domain validation errors derive from `search_setup.SearchInputError` and carry `field` and `warnings`: `RoundtripError`, `RoundtripDatePairError`, `AirlineError`, `OnewayError`. The date and clock parsers raise their own `ValueError` subclasses `DateError` and `TimeWindowError` with an optional `field`, which `search_setup.checked` wraps into the caller's error type; the HTTP body parser `web._parse_fields` raises plain `ValueError`. `web.py` answers a `ValueError` from parsing with 400 `{error}`, plus `field` mapped to the form name (`_FORM_FIELD`) when known; core error texts are the UI texts ([ADR 0012](adr/0012-english-ui-with-errors-at-the-field.md)).

| CLI exit | Meaning |
|---|---|
| 0 | success or `--dry-run` |
| 1 | no candidates, itineraries or flights |
| 2 | usage, input, config, airport data, abort, budget, output errors and unexpected exceptions |
| 130 | Ctrl-C, scope in [Cancellation, threads, locks](#cancellation-threads-locks) |

Web statuses: 400 input, unknown deep-search kind or untrusted host; 403 cross-origin POST; 404 unknown search, city or flight combination; 409 search not finished, deep search already running for the city or none to cancel; 413 body over 16 KiB; 500 airport data or booking link. Hosts are limited to `localhost`/`127.0.0.1` ([ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).

### Logging and diagnostics

Modules log at DEBUG to `logging.getLogger(__name__)`. `--debug` (default on for `web`) attaches `cli._ConsoleLogHandler` to the `flight_search` logger and to fli's `fli.search._tfs` logger, labels them (`_ConsoleLogHandler._labels`: Search, Discovery, Confirmation, Round-trip, Cache, and Transport for fli's diagnostics) and prints through the Rich stderr console shared with progress. `fli_api` sets the `fli` logger to ERROR on import. The web server logs plan and summary per run and `logger.exception` on failures. The application writes no log files of its own; diagnostics go to stderr.

### Link building

`links.py` builds booking links offline from airline, flight number, airports and date through the booking token in `fli_api` (`https://www.google.com/travel/flights/booking?tfs=…`); on any error it falls back to a route/date search URL. Links cost no requests; a `fli` update must re-check the encoder ([ADR 0002](adr/0002-google-flights-through-a-pinned-fli-wrapped-by-fli-api.md), [Google Flights links](behaviour.md#google-flights-links)). The browser builds the combined two-ticket link lazily through `/booking`.

## Where to change what

| Change | Touch |
|---|---|
| CLI option | `cli._build_parser` (the `dest` becomes the config key automatically); the query dataclass and `prepare_*` in `roundtrip.py`/`oneway.py`; for `oneway`, `ONEWAY_CONFIG_KEYS` if configurable; `--help` texts. Validation raises a `SearchInputError` subclass with `field` |
| Form/API field | the option name is the field name ([ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md)): `web._parse_fields` maps it to the core name, `_json_defaults` for defaults, `_FORM_FIELD` for error placement; `store.js` form codec and `searchFields`; the component in `form/`; texts per the [glossary](glossary.md#ui-wording) |
| Result view | rules and ranking in Python (`web_results.py`, `result_view.py`, `coverage.py`), keep IDs content-based ([ADR 0010](adr/0010-the-backend-sends-a-view-model-with-content-ids.md)); display, sorting and grouping in `view-model.js`/`matrix.js` and `results/` components; where shared logic and its tests go: [AGENTS.md](../AGENTS.md#conventions), [ADR 0001](adr/0001-test-strategy.md), [ADR 0011](adr/0011-browser-modules-without-a-build-step.md) |
| Provider call | only `fli_api.py` ([ADR 0002](adr/0002-google-flights-through-a-pinned-fli-wrapped-by-fli-api.md)); planning in `discover.plan_batches`/`discovery_jobs` so estimate, progress and run agree ([ADR 0005](adr/0005-requests-are-the-scarce-resource.md)); cache key changes in `discover.batch_key`/`detail` invalidate entries |

Where tests go: [ADR 0001](adr/0001-test-strategy.md).
