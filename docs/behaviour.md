# Behaviour

What flight-search does beyond what its screens and its output show. The
[README](../README.md) is the short introduction; every option with its
default in effect is listed by `flight-search <command> --help`. Terms:
[glossary](glossary.md).

## Round-trip search

### How it works

1. **Discovery.** For each distinct departure and return date, the tool queries
   Google's search page in batches with all origins and as many destinations
   as one request may hold ([limits](../AGENTS.md#hard-constraints)).
   Airports named by `--dest`, `--add-dest` or a region's `airports` are
   fetched alone per date instead, and confirmation reuses these single
   fetches. Its request count grows with
   `(depart dates + return dates) × (batches + single airports)`.
2. **Shortlist.** Cities are ranked by cheapest observed outbound + cheapest
   observed return, with a per-city cap (`--per-city`) so one cheap city cannot
   fill the list.
3. **Confirmation.** For each shortlisted city/date pair, complete searches
   (all city airports × all origins) are run for both legs and cross-combined,
   open jaws included. Pairs whose legs are known without a request, fresh in
   the cache or fetched for this city alone in discovery, are confirmed as
   well, so more pairs than `--max-candidates` can appear at no extra cost.

Discovery prices are an estimate, so the result is the best of the confirmed
shortlist, not a proven global optimum; raise `--max-candidates` to widen it.

Prices are two **separate one-way tickets**: there is no missed-connection
protection and no single-ticket open-jaw fare. `--compare-roundtrip` also
prices a conventional same-airport round trip; its `vs RT` reference covers
all airlines, even with `--airlines`.

### Destinations

- A search needs a destination: `--region`, `--countries`, `--add-dest` or
  `--dest`. Regions, countries and `--add-dest` airports are united, each
  airport once. `--dest` names the only destinations and cannot be combined
  with the other three.
- `--region europe` is the built-in region ([Airport data](#airport-data));
  own regions come from the config file and combine in a list, e.g.
  `--region europe,levant` ([Configuration](#configuration)). `--countries`
  chooses from the worldwide dataset.
- Regions and countries are searched in batches. Every airport named by
  `--dest`, `--add-dest` or a region's `airports` is fetched alone per date
  and direction, so each costs requests of its own and can ask a
  [paid fallback](#paid-fallbacks).
- `--exclude` drops airports, also named ones; `--exclude-countries` drops
  whole countries but keeps named airports. `--include-small` adds small
  scheduled airports and so more requests; named airports and origins are
  always used, even when small.
- `flight-search airports` lists the airports the same options select, at no
  request cost.

### Time windows

Time windows are optional and in local time. Google only understands whole
hours and its arrival bound is not date-aware, so the tool sends permissive
hour bounds and checks the exact minute and the day locally. Changing a
window within the same hours therefore costs no request.

### Airline filter

`--airlines A3,OA` keeps only itineraries whose selling and operating airline
of every leg are listed; `--allow-codeshare` checks the selling airline only.
The filter runs on what Google returned for a batch, so cheaper matching
flights or whole destinations can be missing. When no given code is known, the
run stops before any request.

### Terminal output

`open` is a clickable Google Flights link for the itinerary; `--verbose` adds
links per direction and leg. A result whose price is
[stale](#requests-failures-and-diagnostics) says `stale price`; a round trip
counts the older fetch of its two flights.

With [`web_url`](#browser) set, both search commands print a browser link
even when the search finds no flights. JSON includes a `web_url` for the
search and for each flight or pair. If the browser cannot reproduce the
search, the search-level `web_url` is null, `web_url_reason` explains why and
the flights have no link. Saved market comparisons can also be opened from
their CLI output.

## One-way search

`oneway` searches one-way flights from any airports, for example onward
flights from a trip destination.

- `--origin` (at most 10 airports), `--start`, `--end` and a destination,
  chosen as in `roundtrip` ([Destinations](#destinations)), are required.
- `--top` counts cities; `--verbose` shows several flights per city.
- A run needs days × (batches + named airports) requests. A city already
  found also gets the flights of its airports still fresh in the cache, for
  example from a deep search, at no cost.

## Requests, failures and diagnostics

Google throttles too many requests ([ADR 0005](adr/0005-requests-are-the-scarce-resource.md)).
These rules apply to `roundtrip` and `oneway`; the browser's are under
[Browser](#browser).

- `--dry-run` prints the plan and the request estimate without network
  calls. An estimate above `--max-requests` stops the run before the first
  request. The estimate counts only the requests the cache cannot answer, so
  a warm repeat run fits a lower budget; `--no-cache` counts them all.
  [Paid fallbacks](#paid-fallbacks) are not in the estimate or the budget.
- A failed request is reported and the search goes on. If every request
  fails or failures pile up, the run stops with its cause, which also keeps a
  throttled address from sending more. Ctrl-C cancels every queued request.
- `--debug` logs plan, discovery, confirmation and cache activity to stderr;
  JSON results go to stdout.
- **Cache.** Every answer is kept in `cache.sqlite3` in the folder
  `--cache-dir` sets, and reused for the time `--cache-ttl` sets. One answer
  serves every search mode: a one-way search, a round trip and a deep search
  that ask the same airports, day, time window and settings share it, and a
  batch asks only for the airports no earlier answer covers. `--no-cache` or a
  TTL of `0` neither reads nor writes it.
- **Stale prices.** A reused price older than `--stale-after` is marked as
  stale in the terminal and the browser; a `--cache-ttl` shorter than
  `--stale-after` fetches such prices again instead.
- The cache is a history: nothing is ever deleted. For queries of your own,
  the views `option_view` and `fetch_view` are explained in
  `src/flight_search/sql/migrations/`. A cache that cannot be
  used stops the run with the file and the cause; flight-search never
  renames, replaces or deletes the file.

## Paid fallbacks

For some small airports Google's search page answers with no flights
although Google Flights lists them. SerpApi and SearchApi sell the same data
at one credit per search; SerpApi charges an empty answer too
([ADR 0018](adr/0018-flight-data-from-a-pinned-fli-with-paid-fallbacks-for-empty-single-fetches.md)).

- **When they are asked.** Only when Google answers a
  [single fetch](glossary.md#terms) with no flights: an airport named by
  `--dest`, `--add-dest`, a region's `airports` or the browser's group
  **Airports**, on each day and direction, the confirmation of a round-trip
  city with one airport, also in its deep search, and each airport of a
  one-way deep search. SerpApi is asked
  first, then SearchApi, until one answers with flights. Batches,
  `--compare-roundtrip` and the market comparison never buy.
- **Bought once.** A paid answer is cached like a Google answer, also an
  empty one, and later searches of that airport, day and direction read it,
  also after its provider is switched off. An
  airport no provider answered is asked again later. Without the cache the
  fallbacks are off.
- **Switching on and limiting.** A provider is on when its table in the
  config file has an `api_key` ([Configuration](#configuration)). Each
  provider buys at most its limit per run, deep search and refresh; a browser
  search counts as one run. No message, warning or log line shows the key. `roundtrip` and `oneway` override limit and
  switch for one run (`--serpapi-…`, `--searchapi-…`). A provider that
  reaches its limit, rejects the key or has no credits left is asked no more
  in that run, with a warning; after a failure the next provider is asked.
  Fewer named airports and fewer days mean fewer
  fetches that could be bought.
- **Not in the request budget.** The estimate, `--dry-run` and
  `--max-requests` count Google requests only; a run buys at most the limits
  of the active providers together. `--debug` names the paid requests.
- The browser reads the providers at server start; its menu shows each
  provider's credits left and limit, asked from the providers' free account
  endpoints.

## Browser

`flight-search web` serves the app on a local port (`--port`). It uses the
defaults, configuration and cache of the command line. It listens on
`127.0.0.1` and refuses to start or cancel a job from a page at another origin.
By default it answers the host names `localhost` and `127.0.0.1`.
Set `--web-url` or `web_url` in the configuration to also accept the exact
host of a private forwarder such as Tailscale Serve. Use an HTTP address
with a DNS name or IPv4 address and an optional port. A trailing slash is
allowed. The forwarder's port is independent of `--port`.
See [ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md).

### Form and link

- The form opens with the destinations of the config file. The group
  **Airports** adds airports like `--add-dest`, each fetched alone per day
  and direction.
- The address bar mirrors the form as a link with the snake_case names of the
  CLI options. Opening or reloading a link fills the form and shows what
  the cache answers, with a notice for missing answers. A field the link
  leaves out does not take your configured default
  ([ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md)).
  Use **Search flights** to ask providers. An explicitly chosen flight can be
  shared in the link.
- Each mode keeps its own form across reloads and server restarts at the same
  address and port.
- The form predicts the Google requests of the search, counting only what the
  cache cannot answer; for a round trip with broad destinations it includes
  an upper bound for the confirmation. Deep searches, refreshes and paid
  fallbacks are not in it. Above `--max-requests` the prediction turns into a
  warning, but the browser has no request budget: it still searches.

### Results

Each round-trip city shows as many pairs as `--per-city` of the config file;
`--top` applies only to the command line. A city whose candidates are not yet
confirmed still appears by estimated price, so you can start its deep
search.

A stale price shows its age; the mark is set when the result is built, so a
result kept open past the stale age gets no mark until the next search or
until a deep search or refresh ends.

**n stale** on a city refreshes its stale prices, the age on a card only the
days of that card, and **Refresh all** those of all cities: it asks Google
again for what the cache holds only older than `--stale-after`. Like a
[deep search](#deep-search) it has no budget for Google requests, so
**Refresh all** may exceed `--max-requests` after a warning. It has its own limit
of [paid fallbacks](#paid-fallbacks), which the estimate leaves out, and ends with
a new search in the same mode. A refresh needs the cache.

### Market comparison

**Compare markets** prices one exact itinerary in every Google Flights market.
It first finds the exact flights in each market's shopping results, then opens
each eligible market's booking page in an offscreen **headful** Chrome and
reads the OTA/vendor prices of each flight as a separate ticket ([ADR 0015](adr/0015-browser-ota-vendor-prices.md)).

- **Share.** Copy the browser's address with the comparison open. A standalone
  link opens a stored comparison without running a search. It is read-only.
- **CLI.** `flight-search compare-markets FLIGHT [RETURN]` uses the flight IDs
  in the search JSON and looks them up in the cache. Use `--stored` to read a
  saved comparison offline or `--dry-run` to estimate a new one. Only one
  comparison runs for each cache, even across the browser and CLI. Text and
  JSON give tickets and links only for the cheaper markets and your own.
- **Stored comparison.** With the cache on, **Compare markets** first shows
  the last stored comparison of the same flights for as many adults, when it
  checked all markets. It names the vendors without their links; **Compare
  again** leads to a new one.
- **Needs** Chrome or `uv run playwright install chromium`, a desktop display,
  and no headless browser. A small strip of its windows may stay visible in a
  corner of the screen.
- **Adults** chooses the number of adults priced; it starts at the search's
  count.
- **One ticket or two.** For a pair, your market and up to ten markets that
  separate tickets make cheaper also get the price of one round-trip ticket. A
  market ranks by the better of the two; at the same total, markets with a
  vendor that charges your currency come first.
- **Cost.** **Thorough** loads every booking page twice and takes about twice
  as long. The dialog estimates the shopping requests, the booking pages and
  the time, and warns above `--max-requests`, but starts anyway when asked.
  The comparison never takes a price from the cache. It sends many requests
  from your IP; Google may block that address for a while, which also affects
  normal Google use. When failures pile up the comparison stops and opens no
  further booking pages.
- Cancel or failure keeps the finished rows.
  A flight marked **No vendor price** counts with the price of the market's
  search. With the cache on, a comparison is added to the history.

### Deep search

**Deep search …** on a city searches that one city further, with the inputs
of the finished search, not unsent edits. Round trip offers **Confirm next n
pairs** and **All days of this city**, and a single `≈` pair of the price
matrix; one-way offers **All days of this city**, each airport alone on every
day not yet fetched alone. Each way shows its estimated extra requests.

A deep search has no budget for Google requests; each has its own limit of
[paid fallbacks](#paid-fallbacks). Several run at once; cancel keeps what was
fetched, and a new search in the same mode cancels those of the result it
replaces.

### Price matrix

A price marked `≈` is an estimate from discovery: the cheapest outbound plus
the cheapest return of those days, not checked to fit together or to still
hold. An unmarked price was checked with Google Flights. If confirmation
finds no pair, the matrix still shows the estimates.

### Diagnostics

`--debug` (also in the config file) logs the server's search activity to
stderr, e.g. `flight-search web 2>browser-search.log`.

## Configuration

This section is the one place for the config file and its keys.

The config file `~/.config/flight-search/config.toml` (or
`$XDG_CONFIG_HOME/flight-search/config.toml`) sets defaults for `roundtrip`,
`oneway`, `airports`, `compare-markets` and the browser server (`web`).

- The keys are the option names with `_` instead of `-`; the exception is
  `home_airports` for `--origin` of `roundtrip`. Lists become comma-separated
  values, and `~` in `cache_dir` and `output` means your home directory. The
  command line wins over the file, the file over the built-in default;
  `--help` shows the defaults in effect. An on/off option the file switches
  on is switched off for one run by its `--no-` form.
- Once the command line names any of `--region`, `--countries`, `--dest` or
  `--add-dest`, the file's `region`, `countries`, `dest` and `add_dest` no
  longer apply. Inside the file, `dest` cannot be combined with `region`,
  `countries` or `add_dest`.
- `oneway` takes the destination keys `region`, `countries`, `dest`,
  `add_dest`, `exclude`, `exclude_countries` and `include_small`, and
  `airlines`, `allow_codeshare`, `max_requests`, the cache keys
  `cache_dir`, `cache_ttl`, `stale_after` and `cache`, and the market keys
  `currency`, `country` and `language`. It also takes `web_url`, the file's
  regions and `home`. `home_airports` does not apply.
- `compare-markets` takes every key named like one of its options, among them
  `adults` and `cabin`.
- The browser server takes the defaults of its form from the keys of
  `roundtrip`, and `debug` for its own diagnostics.
- `home = { lat = …, lon = … }` is the centre of `within_km` and of the km
  column of `flight-search airports`. There is no built-in centre: a region
  with `within_km` needs `home`, and without `home` the airports list has no
  km column.
- An own region `[regions.<name>]` is used as `--region <name>`, also in a
  list. `countries = ["IL", "LB", "JO"]` selects the airports of these
  countries worldwide, `continents = ["AF"]` those of a continent
  (OurAirports' codes `AF`, `AS`, `EU`, `NA`, `OC`, `SA`);
  `within_km = 1200` selects every airport within that many km of `home`;
  `airports = ["FAO", "TFS"]` names airports like `--add-dest`, each fetched
  alone. A region with several keys unites them. The name `europe` is taken
  by the built-in region.
- The tables `[serpapi]` and `[searchapi]` set up the
  [paid fallbacks](#paid-fallbacks): `api_key` switches the provider on,
  `max_requests` is its limit of paid requests per run, deep search or
  refresh, and `fallback = false` or `max_requests = 0` switches it off:

  ```toml
  [serpapi]
  api_key = "…"
  max_requests = 5

  [searchapi]
  api_key = "…"
  fallback = false
  ```

- A file the tool cannot use, such as one with an unknown key, a wrong type
  or a region it cannot resolve, stops the run with an error that names the
  file and the key.

## JSON output

`--format json` writes the results to stdout, `--output <file>` to a file.
`query` repeats the search's inputs; each result carries its legs, layovers,
operating airlines, its [Google Flights links](#google-flights-links) and
`fetched_at`, the UTC time its price was fetched.

## Google Flights links

Links are built offline and cost no request. A round trip has one link per
direction, which opens the exact one-way the price is made of, and one link
for both legs as a single Google Flights itinerary; since the tool's total is
two separately booked tickets, Google may show another price there, or none
for a mixed-carrier open jaw.

## Airport data

`src/flight_search/data/airports.csv` is a snapshot from
[OurAirports](https://ourairports.com/data/): scheduled-service, IATA-coded
airports worldwide that `fli` can query.

The region `europe` is Europe (`continent = EU`, including the European part
of Russia), North Africa, Turkey and the Caucasus, plus all of Greece,
Cyprus, Spain and Portugal whatever their continent (the Canaries, for
example). Medium and large airports are used by default; `--include-small`
adds the small ones.

The curated `metros.toml` groups multi-airport cities such as London, so open
jaws work within a metro, and fixes display names of airports named after a
suburb.

`scripts/refresh_airports.py` regenerates the snapshot from the upstream
dataset.
