# Architecture

How the `flight-search` CLI and its local browser app are built: which module owns what, how data flows, and which invariants tie the modules together, so a change lands in the right place. User-facing behaviour lives in the [README](../README.md) and [behaviour](behaviour.md); terms in the [glossary](glossary.md); the reasons behind each decision in the [ADRs](adr/INDEX.md). Code paths are relative to `src/flight_search/`.

## Context

```
 CLI (cli.py, argparse + rich) ─┐                        ┌─ Google Flights (search page)
                                ├─ search core (Python) ─┤     via fli, only in fli_api.py
 Browser ── HTTP ── web.py ─────┘          │             ├─ Google booking page (GetBookingResults)
 (Vue 3, web_assets/)  Flask + Waitress    │             │     via an offscreen Chrome in booking_browser.py
                       on 127.0.0.1        ├─ JSON disk cache
                                           ├─ airport snapshot (data/airports.csv, data/metros.toml)
 config.toml ──────────────────────────────┘  read by cli.py as parser defaults
```

- **CLI** subcommands: [command line](../README.md#on-the-command-line).
- **Browser app** `flight-search web`: a local single-user server; searches run as server-side jobs the page polls ([Browser](behaviour.md#browser), [ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).
- **Google Flights** is the only provider. Searching goes through the pinned `fli` library behind `fli_api.py`; the vendor phase of a market comparison loads Google's booking page in the offscreen Chrome of `booking_browser.py` and parses its response in `fli_api.py`. The import rule is in [AGENTS.md](../AGENTS.md#hard-constraints), the reasons in [ADR 0002](adr/0002-google-flights-through-a-pinned-fli-wrapped-by-fli-api.md) and [ADR 0015](adr/0015-browser-ota-vendor-prices.md).
- **Disk cache** of provider answers, shared by CLI, browser, deep search and estimates.
- **Config file** `config.toml`, whose keys are the CLI option names ([ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md), [Configuration](behaviour.md#configuration)).

## Modules by responsibility

Imports mostly point from the adapters towards the data, but this is no strict layer order: `links.py` uses `combine.py`, `refresh.py` uses `fli_api.py`, `oneway.py` uses `search.py`. The search core (orchestration, search phases, provider) imports no argparse, rich or Flask ([ADR 0006](adr/0006-one-search-core-for-cli-and-browser.md)).

| Responsibility | Module | Owns |
|---|---|---|
| Adapters | `cli.py` | argparse for every subcommand, config merge, progress and debug output, exit codes |
| | `settings_file.py` | `config.toml` loading onto the argparse parsers |
| | `web.py` | Flask app, JSON API, the in-memory run registry and its background threads, mapping of form/link field names to core names |
| Presenters | `render.py` | CLI text tables and JSON payload |
| | `web_results.py`, `result_view.py` | browser view model: content IDs, sort keys, ranks, matrices, the combined booking link |
| | `coverage.py` | the one rule for a matrix cell's state |
| Orchestration | `roundtrip.py` | validate a round-trip query, resolve destinations, expand date pairs, estimate requests |
| | `search.py` | round-trip core `run_search` (discovery → shortlist → confirmation → cached pairs) and its result model |
| | `oneway.py` | one-way core: plan, run, group by city, estimate |
| | `deep_search.py` | plan, run and merge city-scoped follow-up jobs on a finished browser result |
| | `market_compare.py` | exact-itinerary market comparison: target lookup, physical matching, market fan-out and ranking |
| Search phases and domain rules | `discover.py` | discovery, the shared batch planner `plan_batches` and the discovery cache key `batch_key` |
| | `candidates.py` | candidates and per-city shortlist |
| | `detail.py` | confirmation, eligibility, ranking, round-trip fare comparison, their cache keys |
| | `combine.py` | `FlightOption`/`Itinerary` model, filters, open-jaw combination |
| | `leg_options.py` | cache-or-fetch of one leg: budget charge, cancel check; `flight_airports` turns the trip's sides (`trip_origins`, `trip_destinations`) and the `Direction` (`out` away from the trip's origins, `ret` back to them) into the flight's `origins` and `destinations`, the names `LegTransport` and `fli_api.fetch_leg` take |
| | `destinations.py`, `dates.py`, `windows.py` | destination choice and region membership, date pairs, time windows |
| | `search_setup.py` | `SearchInputError`, field-tagged parse helpers, cache and budget factory |
| Provider | `fli_api.py` | the only module importing `fli`: batch caps, `RequestBudget`, conversion to project types, provider errors, catalogues, booking token, booking-response parsing |
| | `booking_browser.py` | offscreen headful-Chrome vendor-page fetch and response capture; the second path to Google |
| | `links.py` | offline Google Flights links through `fli_api` |
| Data | `cache.py` | JSON disk cache |
| | `airports.py`, `airport_timezones.py`, `refresh.py` | airport snapshot, metros and city groups; time zones; snapshot refresh |
| | `markets.py` | vendored Google Flights market (`gl`) snapshot |
| | `config.py` | constants, `Region` and the region `europe`, `SearchSettings` |

**Browser** (`web_assets/`, no build step, [ADR 0011](adr/0011-browser-modules-without-a-build-step.md)): `main.js` bootstraps; `api.js` does HTTP and polling; `store.js` holds the one reactive store (form codec between link, localStorage and JSON body; estimate; search start, poll and cancel; runs and revisions; deep searches); Vue components live in `form/`, `picker/` and `results/`. Logic without Vue or DOM sits in pure modules tested with `node --test` ([AGENTS.md](../AGENTS.md#conventions)).

## Runtime flows

### Round trip in the CLI

1. `cli.main` picks the subcommand, loads `config.toml` for the commands it configures, and builds the parser with the file's keys as defaults. Conflicting destination options are a usage error ([ADR 0004](adr/0004-broad-destinations-in-batches-named-airports-alone.md)).
2. `roundtrip.prepare_roundtrip` validates (limits per [AGENTS.md](../AGENTS.md#hard-constraints)), resolves destinations, plans batches and expands date pairs.
3. The CLI creates `Cache` and `RequestBudget` once (`search_setup.create_search_resources`) and estimates the requests the cache cannot answer (`uncached_requests`). `--dry-run` prints the plan and returns here; otherwise an estimate above `--max-requests` stops the run ([ADR 0005](adr/0005-requests-are-the-scarce-resource.md)).
4. `search.run_search` ([ADR 0003](adr/0003-two-phase-search-for-separate-one-way-tickets.md)):
   - **Discovery** `discover.run_discovery`: every date × (batches + single fetches) in a thread pool. Each job goes through `leg_options.fetch_leg_options`, then the local window and airline filters. Aborts when failures pile up (thresholds in [Requests, failures and diagnostics](behaviour.md#requests-failures-and-diagnostics), shared with one-way).
   - **Shortlist** `candidates.build_candidates` + `select_candidates`.
   - **Confirmation** `detail.confirm_options`: sequential, per candidate and direction; reuses discovery single fetches, otherwise fetches the city's airports.
   - **Cached pairs** `search.load_known`: for cities with a discovery candidate, adds each (day, direction) known without a request, from successful single fetches of the run or fresh cache entries, and confirms pairs whose both directions are known. Skipped after a cancel.
5. `detail.rank_itineraries` combines legs, `links.attach_links` adds booking links, optionally `detail.add_roundtrip_comparison` fetches round-trip fares (budgeted, outside the estimate); `render` prints or writes JSON.

### One-way

`oneway.prepare_oneway` plans fetches with the same `plan_batches` (explicit destinations alone); `oneway.run_oneway` runs them in a thread pool with the same abort thresholds, groups results by city and adds fresh cached single-airport fetches for cities already in the result (`oneway.load_cached`). One-way shares fetch, cache and filters with round trip but is its own core ([ADR 0006](adr/0006-one-search-core-for-cli-and-browser.md)). Its cache key is `discover.batch_key` with the origins sorted, so it shares a round-trip outbound discovery entry only when the round trip's origins are given in sorted order.

### Browser search with polling

| Step | Browser | Server |
|---|---|---|
| Page load | `search-form.js` loads `/api/catalogs`; a link opened from outside fills its mode's form and replaces that mode's saved form, otherwise the form is restored from localStorage (`store.restoreForm`), with defaults from the catalogs | `web.catalogs`: airports, regions, countries, airlines, defaults in link field names, rolling dates from today |
| Estimate | `store.updateEstimate` → `POST /api/estimate` | same parse and `prepare_*` as a start; `uncached_requests` → `{requests, over_limit, warnings}` |
| Start | `store.submitSearch` → `POST /api/searches` | registers the run, starts a daemon thread, answers 202 `{id}` |
| Run | | `run_search` or `run_oneway` with the run as progress sink; on finish the run stores the core result and its payload, stamped with a new `revision` |
| Poll | `api.pollSearch` reports progress while the run is running; then `store.showRun` takes the result. Later deep-search updates of that run go through `applyAnswer` (only a newer `revision`) and `takeState` (city actions) | `GET /api/searches/<id>`: status, phase and progress; once finished, `result` with its `revision` and the deep-search `actions`, which can change without a new revision |
| Book | `store.bookingLink` forms `…/booking?outbound&return` from two content IDs | checks the combination and redirects to the link from `links.itinerary_url` |

The result payload holds rows with content IDs, sort keys, core rank and matrices; the browser sorts, groups and pages, and derives and ranks combinations from the IDs. Terms: [run and revision](glossary.md#terms); reasons: [ADR 0010](adr/0010-the-backend-sends-a-view-model-with-content-ids.md).

### Deep search

City-scoped follow-up on a finished browser search, planned from that run's query and result, not from the form (kinds in the [glossary](glossary.md#terms); [ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).

- **Choices** `GET …/cities/<key>/deep-search` → `deep_search.deep_search_choices`: per kind the estimated requests, for round trip also the pairs; only for a finished search.
- **Start** `POST …/deep-search` → `plan_deep_search` on the current result → one action per city (a second start for the same city is refused) → a daemon thread with an unlimited `RequestBudget`. The job fetches sequentially **without** a lock, then merges into the *current* result under the run's merge lock (parallel city jobs serialise there), rebuilds the payload and bumps the revision. Failures differ by mode: a round-trip job stops at a failed fetch (`FetchFailed`) and keeps what it fetched; a one-way job records the failure and goes on.
- **Poll** `store.watchActions` polls while any action runs; a per-city start counter ignores answers to polls sent before the latest start.
- **Cancel** `POST …/deep-search/cancel` sets the city's event; what was fetched is merged.

### Market comparison

An explicitly started, process-wide job on a finished result (ADR 0015).
`market_compare.resolve_target` turns the browser's IDs into the exact
`FlightOption`s; a pair uses `web_results.confirmed_pairs`, a combination uses
the run's `OutboundProjection`. `ComparisonTarget.adults` is the count the
comparison prices, `search_adults` the count of the finished search, and
`ComparisonTarget.settings` derives the comparison's search settings once.

- **Estimate** `GET …/market-comparison`: resolves the ID fields and the
  optional whole-number `adults` (absent means the search's count; range and
  default: [Market comparison](behaviour.md#market-comparison)), returns the
  markets, shopping and vendor pages, passes, time and `over_limit`.
- **Start** `POST …/market-comparison`: checks the `Origin` header and the
  body, refuses a second comparison with 409, and starts one daemon thread;
  unknown target 404, malformed kind, non-string IDs or invalid adults 400.
- **Cancel** `POST …/market-comparison/cancel`: sets the run's event, 409 when
  none is running.

The job first repeats one-way shopping searches
in every market of the snapshot with a departure-hour bound and matches the same
physical itinerary (codeshares by reported operator, route and times). It goes
directly to `fli_api.detail_results`, deliberately bypassing the disk cache so
prices are fresh; a throttled shopping phase stops at the discovery thresholds.
It then opens each eligible leg's `links.leg_url` in one offscreen headful
Chrome with the run's `--concurrency`, captures every `GetBookingResults`
response, parses it in `fli_api.py`, and merges/reloads a sparse list. The final
table ranks by the cheapest vendor total, falling back to the shopping price and
marking it. Progress is `searching` then `vendors`; cancel stops queued pages,
and one comparison per process is enforced in `web.py`.

### Request estimate and cached pairs

`discover.plan_batches` is the one planner for estimate, progress totals and run ([ADR 0005](adr/0005-requests-are-the-scarce-resource.md)). CLI and browser estimate the same way (`roundtrip.uncached_requests`, `oneway.uncached_requests`): count the planned fetches whose key is not fresh in the cache. Freshness is read from the file time without reading the entry, so an unreadable entry can still cost a request; a round trip with at least one batch adds an upper bound for confirmation, and the fare comparison is not counted. `RequestBudget` enforces `--max-requests` live; the browser only warns above it; deep searches have no budget. Pairs known from the cache are added without requests through pure lookups (`detail.cached_options`, `oneway.cached_oneway`, `leg_options.cached_leg_options`).

### Cancellation and threads

| Who cancels | What stops | Where |
|---|---|---|
| Adapter, through a `threading.Event` the core checks before each fetch | round-trip phases end on `SearchCancelled`; one-way marks the fetch skipped and `run_oneway` raises `OnewayCancelled` | `leg_options.check_cancelled`, `oneway.run_oneway` |
| Ctrl-C in the CLI | during a pooled phase the queued requests are cancelled and running ones end; in the sequential phases the current request ends; the CLI exits 130 | `discover.run_discovery`, `oneway.run_oneway`, `cli.py` |
| Browser cancel `POST /api/searches/<id>/cancel` | the run ends as `cancelled` and publishes no result | `web.py` |
| Starting a search while the other mode's search runs | after confirmation the client waits for the other start's ID, asks the server to cancel it, then stops polling; without confirmation or if that cancel fails, no new search starts | `store.submitSearch` |
| Deep-search cancel | one event per city; fetched data is merged | `web.py` |

Threads: Waitress HTTP workers; one daemon thread per search and per deep search; a thread pool for discovery and one-way; confirmation, fare comparison and deep search run sequentially ([ADR 0003](adr/0003-two-phase-search-for-separate-one-way-tickets.md)). Shared state is guarded by locks in `web.py` (registry, run state, deep-search merges), `fli_api.RequestBudget` and `cache.Cache`. The run registry lives in memory until the server restarts and is never pruned ([ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).

## Data

- **Cache** (`cache.py`): one JSON file per key holding `{created, key, payload}`, written atomically; no eviction. Leg keys (`phase` `discover` or `detail`) carry airports, date, direction, coarse hour window and settings; their payloads are unfiltered options; the exact window and airline filters run after the cache, so changing them within the coarse window costs no request. Comparison keys (`phase` `roundtrip`) hold a price or `"none"`. Discovery keys carry `discover.CACHE_FORMAT`; both phases decode strictly, so an entry of an old shape reads as a miss. Two queries share an entry only if their keys are equal, including the order of the airports. Location, lifetime and switches: [Requests, failures and diagnostics](behaviour.md#requests-failures-and-diagnostics).
- **Airport data** ([ADR 0008](adr/0008-airport-data-snapshot.md), time zones [ADR 0013](adr/0013-time-zones-from-airportsdata.md); user view: [Airport data](behaviour.md#airport-data)): `refresh.refresh_airports` writes `data/airports.csv` into the package. `destinations.in_region` applies the region `europe` (`config.EUROPE`) at runtime, `airports.build_city_groups` reads `data/metros.toml` into `CityGroup`s, and `airport_timezones.py` takes time zones from `airportsdata`.
- **Config file** ([ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md); location, keys, precedence and errors: [Configuration](behaviour.md#configuration)): `settings_file.apply_defaults` sets its keys, the argparse `dest` names, as parser defaults; `oneway` applies only `ONEWAY_CONFIG_KEYS` (`cli.py`). The browser's defaults come from parsing a synthetic `roundtrip` command, so the file feeds the form.

## Cross-cutting

### Input errors and exit codes

Search-domain validation errors derive from `search_setup.SearchInputError` and carry `field` and `warnings`; the date and clock parsers raise `ValueError` subclasses with an optional `field`, which `search_setup.checked` wraps into the caller's error type. `web.py` answers a `ValueError` from parsing with 400 `{error}`, its warnings appended to the text, plus `field` mapped to the form name when known; core error texts are the UI texts ([ADR 0012](adr/0012-english-ui-with-errors-at-the-field.md)). A failure inside a browser job is not an HTTP error: the run ends with status `error` and its message.

| CLI exit | Meaning |
|---|---|
| 0 | success or `--dry-run` |
| 1 | no candidates, itineraries or flights |
| 2 | usage, input, config, airport data, abort and output errors, and errors of the search run itself |
| 130 | Ctrl-C, scope in [Cancellation and threads](#cancellation-and-threads) |

Web statuses: 400 input, unknown deep-search or market-comparison kind or untrusted host; 403 cross-origin POST; 404 unknown search, city, flight combination or comparison target; 409 search without a result, deep search already running for the city, no deep search to cancel, or a market comparison already running or none to cancel; 413 oversized body; 500 airport data or booking link. Hosts are limited to `localhost`/`127.0.0.1` ([ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md)).

### Logging and diagnostics

Modules log at DEBUG to `logging.getLogger(__name__)`. `--debug` (default on for `web`) attaches a console handler in `cli.py` to the `flight_search` logger and to fli's transport logger; it prints through the stderr console shared with progress, so stdout keeps only results. `fli_api` silences fli's own logger below ERROR. The application writes no log files.

### Link building

`links.py` builds booking links offline from airline, flight number, airports and date through the booking token in `fli_api`; if that fails it falls back to a route/date search URL. Links cost no requests; a `fli` update must re-check the encoder ([ADR 0002](adr/0002-google-flights-through-a-pinned-fli-wrapped-by-fli-api.md), [Google Flights links](behaviour.md#google-flights-links)). The combined two-ticket link is built by the server on demand: `web_results.py` checks the two content IDs and `web.py` redirects.

## Where to change what

| Change | Touch | Tests |
|---|---|---|
| CLI option | `cli._build_parser` (the `dest` becomes the config key); the query dataclass and `prepare_*` in `roundtrip.py`/`oneway.py`; for `oneway`, `ONEWAY_CONFIG_KEYS` if configurable. Validation raises a `SearchInputError` subclass with `field` | `tests/test_settings_file.py`, `tests/test_search_input_fields.py`, `tests/test_cli_golden.py` |
| Form/API field | the option name is the field name ([ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md)): `web._parse_fields` maps it to the core name, `_json_defaults` gives defaults, `_FORM_FIELD` places errors; in `store.js` the field list `fieldOrder`, `roundtripOnly` for round-trip-only fields, `searchFields` and the restore path `restoreForm`; the component in `form/`; texts per the [glossary](glossary.md#ui-wording) | `tests/test_web_field_names.py`, `tests/test_web_field_errors.py`, `tests/js/restore-form.test.js`, `tests/e2e/test_browser_form_state.py` |
| Result view | rules and core ranking in Python (`web_results.py`, `result_view.py`, `coverage.py`), IDs stay content-based ([ADR 0010](adr/0010-the-backend-sends-a-view-model-with-content-ids.md)); display, sorting and grouping in the pure browser modules and `results/` | `tests/test_web_results.py`, `tests/test_coverage.py`, `tests/js/view-model.test.js`, `tests/js/matrix.test.js` |
| Market comparison | `market_compare.py` (target, matching, job), `booking_browser.py` (Chrome), `fli_api.py` (booking response parsing), `web.py` (job state/routes), `results/market-compare-*` (dialog/toast) ([ADR 0015](adr/0015-browser-ota-vendor-prices.md)) | `tests/test_market_compare.py`, `tests/test_booking_browser.py`, `tests/test_web_market_compare.py`, `tests/e2e/test_browser_market_compare.py` |
| Provider call | only `fli_api.py` ([ADR 0002](adr/0002-google-flights-through-a-pinned-fli-wrapped-by-fli-api.md)); fetching through `leg_options.py`; planning in `discover.plan_batches` so estimate, progress and run agree ([ADR 0005](adr/0005-requests-are-the-scarce-resource.md)); the fake provider in `tests/fake_flights.py` follows | `tests/test_fli_api.py`, `tests/test_discover.py` |
| Cache key or payload | `discover.batch_key`, the `detail.py` keys, the payload decoding. A change to the discovery key's meaning or the payload shape bumps `discover.CACHE_FORMAT`; a changed field order or window form silently splits entries and costs requests; estimate and run must use the same keys | `tests/test_cache.py`, `tests/test_discover.py`, `tests/test_cached_pairs.py` |
| Region or metro | the built-in regions in `config.BUILT_IN_REGIONS`, the region `europe` as `config.EUROPE`, membership in `destinations.in_region`, the load checks of own regions in `settings_file._regions`; metros (city groups) in `data/metros.toml`; config regions are user data ([Configuration](behaviour.md#configuration)) | `tests/test_region_selection.py`, `tests/test_region_airports.py`, `tests/test_destinations.py`, `tests/test_settings_file.py`, `tests/test_airports.py` |
| Market snapshot | `data/markets.csv`, regenerated by `scripts/refresh_markets.py` and read/validated by `markets.read_markets` | `tests/test_markets.py` |
| Run or deep-search lifecycle | `web.py` (registry, run state, actions, merge lock), `deep_search.py` (plan, run, merge per mode), `store.js` (start, poll, `showRun`/`applyAnswer`/`takeState`, cancel); keep revisions and per-city start counters | `tests/test_web.py`, `tests/test_web_deep_search.py`, `tests/js/store.test.js`, `tests/e2e/test_browser_deep_search.py`, `tests/e2e/test_browser_lifecycle.py` |

Where tests go: [ADR 0001](adr/0001-test-strategy.md).
