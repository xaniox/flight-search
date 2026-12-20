# Behaviour

What flight-search does in detail, for its user. The [README](../README.md) is
the short introduction; every option with its default in effect is listed by
`flight-search <command> --help`. Terms: [glossary](glossary.md).

## Round-trip search

### How it works

1. **Discovery.** For each distinct departure and return date, the tool queries
   Google's search page in batches with all origins and as many
   destinations as the caps of `--batch-size` allow (measured live; the
   comment at the limit constants in `src/flight_search/fli_api.py` has the
   numbers).
   Airports named by `--dest`, `--add-dest` or a region's `airports` are
   fetched alone per date instead, and confirmation reuses these single
   fetches. Discovery keeps the cheapest price per airport and date. Its request count grows with
   `(depart dates + return dates) × (batches + single airports)`.
2. **Shortlist.** Cities are ranked by cheapest observed outbound + cheapest
   observed return, with a per-city cap (`--per-city`) so one cheap city cannot
   fill the list.
3. **Confirmation.** For each shortlisted city/date pair, complete searches
   (all city airports × all origins) are run for both legs. Legs are then
   cross-combined: the cheapest outbound and return per airport pair, summed
   over every origin/destination airport combination. Open-jaw is detected at
   both ends. Then every pair of a city with a phase-1 candidate whose two
   legs are known without a request is confirmed as well: legs still fresh in
   the cache from an earlier search, or legs whose airports were all fetched
   alone in discovery. So more pairs than `--max-candidates` (default 60) can
   be confirmed, without extra requests.

Because phase 1 only returns the cheapest page rows per batch, its prices are
an estimate, not a provable lower bound. The result is therefore the best of
the confirmed shortlist, not a mathematically proven global optimum. Raise
`--max-candidates` to widen the confirmation pass.

Prices are for the requested cabin and passenger count, in the requested
currency, and are two **separate one-way tickets**: there is no
missed-connection protection and no single-ticket open-jaw fare.
`--compare-roundtrip` also prices a conventional same-airport round trip; its
`vs RT` reference price covers all airlines, even with `--airlines`.

### Destinations

- A search needs a destination: `--region`, `--countries`, `--add-dest` or
  `--dest`; without one, also after an empty list such as `--countries ,`,
  the run stops with exit code 2. Regions, countries and `--add-dest`
  airports are united, each airport once.
- `--region europe` is every scheduled airport in Europe including Cyprus,
  the Greek islands and the Canaries, plus North Africa, Turkey and the
  Caucasus (658 airports). `--region` takes a comma-separated list; a region
  of the config file is used by its name, e.g. `--region europe,levant`
  ([Configuration](#configuration)).
- `flight-search airports` lists the airports the same options select, e.g.
  `flight-search airports --region weekend` for an own region `weekend`
  ([Configuration](#configuration)), with a km column measured from `home`
  when the config file sets it.
- `--countries` chooses from the worldwide dataset, e.g. `--countries IL`.
- An airport, country or continent code the airport data does not know,
  whether from the command line or the config file, gives a warning such as
  `Unknown country code: UK` on every run, also on stderr of
  `flight-search airports`; the rest of the destination is searched. This
  holds for the codes of `--exclude-countries` and `--exclude` too. The
  browser form shows such a code as an error or a hint
  ([Form and link](#form-and-link)).
- `--add-dest` adds airports to the regions and countries; `--dest` names
  the only destinations and stands alone: together with `--region`,
  `--countries` or `--add-dest` the run stops with exit code 2. Every airport
  named by `--dest`, `--add-dest` or a region's `airports` is fetched alone
  per date and direction instead of in a batch.
- `--exclude` drops airports, also those named by `--dest`, `--add-dest` or
  a region's `airports`; `--exclude-countries` drops whole countries but
  keeps the airports named that way.
  `--include-small` adds small scheduled airports (more requests); airports
  named by `--dest`, `--add-dest`, a region's `airports` or `--origin` are
  always used, even when small.
- `--start` and `--end` bound both legs. A search builds at most 100,000
  departure/return date pairs.

### Time windows

Time windows are optional; when omitted the whole day qualifies. That covers
the outbound departure window (`--depart-after`/`--depart-before`), the return
departure floor (`--return-depart-after`) and the return arrival deadline
(`--return-arrive-before`), all in local time.

Google's request format only understands whole hours and its bounds are
inclusive of the whole hour, and the arrival bound is not date-aware. The tool
therefore sends permissive hour bounds and enforces the exact minute (and the
same-day rule, so a Monday 01:00 red-eye does not pass a Sunday 22:00 deadline)
locally on the decoded itineraries. `--return-depart-after 15` and
`--return-arrive-before 22:30` are both valid forms.

### Airline filter

`--airlines A3,OA` keeps only itineraries where the selling and the operating
airline of every leg are listed; `--allow-codeshare` checks the selling airline
only, and a leg without a reported operator counts as operated by its seller.
The price is the cheapest matching flight Google returned in a batch, so
cheaper matching flights or whole destinations can be missing.

An entry that is not two letters or digits, such as `LUFT`, stops the run
with exit code 2. A well-formed code missing from the airline list of the
flight library, whether from the command line or the config file, gives a
warning such as `Unknown airline code: XX` on every run; the known codes
filter. When no given code is known, the run stops with exit code 2 and
`No known airline selected.` before any request. The airline warnings come
before those about unknown destination codes; an empty destination choice
ends with `No destination airports selected.` instead.

In the browser, an unknown airline, configured or from a link or saved
form, stands as its own chip and is an error at the **Airlines** field, e.g.
`Unknown airline code: XX. Remove it to search.`; the search and its
request estimate wait until the chip is removed.

### Terminal output

`out` and `in` show departure and arrival in local time. `segments` counts the
flight legs in both directions combined. Layover times appear at the connecting
airport. A route such as `MUC → LGW [3:00 h] ⇢ STN → ATH` uses `⇢` for the
transfer between airports. Columns align across the displayed results when the
terminal is wide enough.

`open` is a clickable Google Flights link for that exact itinerary. With
`--verbose`, the terminal shows labeled links for the trip, outbound and
return, and individual legs with flight numbers; a connection with an airport
change names both airports, for example
`connection LGW ⇢ STN [3:00 h] · airport change`. Redirected output and
`--format json` include full URLs. `--best-per-city` uses the best offer's
link, so each city row links to the itinerary shown.

A result whose price is [stale](#requests-failures-and-diagnostics) adds
` · stale price` to its head line, before `open` in a terminal; for a round trip the older fetch of its two
flights counts. One-way results are marked the same way, with `--verbose` also
each further flight of a city. `--stale-after` and the config key
`stale_after` take a positive duration such as `6h` or `2d`; any other value,
also `0`, `off`, `none` or a negative one, stops the run with exit code 2
before the first request, and in the config file also stops
`flight-search web` before it serves.

## One-way search

`oneway` searches one-way flights from any airports, for example onward
flights from a trip destination.

- `--origin` (at most 10 airports), `--start` and `--end` are required, and so
  is at least one destination, chosen as in `roundtrip`
  ([Destinations](#destinations)). Equal dates search one day; without
  `--depart-days` every day in the range counts.
- The options are those of `roundtrip` without the return, night and
  candidate options. `--top` counts cities (default 20); the text shows the
  cheapest flight of each city with its local times, and `--verbose` shows up
  to five flights of each city with their segments and connections.
  `--best-per-city` is the default; `oneway` has no `--no-best-per-city`.
- A run needs days × (batches + airports named by `--dest`, `--add-dest` or
  a region's `airports`) requests. A city already found also gets the flights of its airports fetched
  alone that are still fresh in the cache, for example from a deep search, so
  a repeat run can show more flights for it.
- `--format json` and `--output` give the envelope of `roundtrip`: `results`
  holds every flight of the shown cities, `best_per_city` the cheapest per city.

## Requests, failures and diagnostics

These apply to `roundtrip` and `oneway` on the command line.

- `--dry-run` prints the plan and the estimate of the requests, without
  network calls. An estimate above `--max-requests` stops the run with exit
  code 2. Like the browser, the estimate counts only the requests the cache
  cannot answer, so a warm repeat run passes a lower budget; `--no-cache`
  counts them all. The budget counts scheduled requests before transport
  retries.
- A failed request is reported and the search goes on. If every request
  fails, or failures pile up (eight in a row, or more than a tenth after 20
  requests), the run stops with its cause and exit code 2. stderr then shows
  the counts by HTTP status or error type and sample batches.
- Ctrl-C, also during the `--compare-roundtrip` pricing, cancels every queued
  request, prints `Cancelled.` and exits with code 130.
- `--debug` logs the search plan, discovery, confirmation, round-trip
  comparison and cache activity to stderr: how many discovery options pass the
  time window and airline filter, which lookups use the cache, and why `fli`
  retries or rejects a search page. Durations include retries. Use
  `--quiet --debug 2>flight-search.log` to capture the diagnostics without
  progress updates. JSON results are written to stdout.
- The cache is the file `cache.sqlite3` in the cache folder, which
  `--cache-dir` sets; `--help` shows the folder in effect. A folder or file the tool creates there can be read
  only by its user (`0700`, `0600`); an existing one keeps its mode. It keeps every
  answer as history and reuses one for
  30 days by default (`--cache-ttl`); `--no-cache` or a TTL of `0` neither
  reads nor writes it and creates no file. A reused price older than
  `--stale-after` (24 hours by default) is marked as stale in the terminal
  and the browser; a shorter `--cache-ttl`, such as `12h`, fetches such prices
  again instead. A request is cached once for every
  search mode: a one-way search, a round trip and a deep search that ask the
  same airports, day, time window and settings share the answer. A batch
  also uses the airports fetched alone and earlier requests for some of its
  airports: an answer of an airport's own replaces the batch's flights of
  that airport when it has flights and is not older, and for each other
  airport the newest cached request for some of the batch's airports that
  holds it replaces them when it is newer. Without a cached batch these
  answers are taken as they are, and one request asks only for the airports
  none of them answers. The JSON
  files of older versions in `~/.cache/flight-search` are ignored, so the
  first run after the update starts cold. For queries of your own, the view
  `option_view` has one row per flight option with its market and the
  search's origins and destinations, and `fetch_view` one row per fetch, also
  an empty one, with its number of options and cheapest price; their columns
  are explained in `src/flight_search/sql/migrations/0001_schema.sql`.
  Nothing is ever deleted; to clean
  up, run SQL on the file yourself, with `PRAGMA foreign_keys = ON` before a
  `DELETE` and `VACUUM` after it. A negative or unusably long `--cache-ttl`,
  such as `800000d`, stops the run with exit code 2 before the first request,
  like any other invalid duration; in the config file it also stops
  `flight-search web` before it serves, naming the key `cache_ttl`.
- An enabled cache that cannot be used, because the file is corrupt, locked
  by another program for longer than 10 seconds, not readable or writable, or
  written by a newer flight-search, stops the run with exit code 2 before the
  first request; the message names the file and the cause. Rename a corrupt
  file together with its `-wal` and `-shm` files, otherwise fix the cause, or
  use `--no-cache`. A cache that fails during a run ends the run the same
  way. flight-search never renames, replaces or deletes the file.
- Every on/off option has a negative form that switches it off again, for
  example when the config file switches it on (`--no-include-small`,
  `--no-debug`, …).

## Paid fallbacks

For some small airports Google's search page answers with no flights
although Google Flights lists them. SerpApi and SearchApi sell the same
data at one credit per search; SerpApi charges an empty answer too ([ADR 0018](adr/0018-flight-data-from-a-pinned-fli-with-paid-fallbacks-for-empty-single-fetches.md)).

- When a [single fetch](glossary.md#terms) comes back empty, flight-search
  asks SerpApi, then SearchApi. Batches and the comparisons never buy.
- A provider is on when its table in the config file has an `api_key`;
  `fallback = false` or `max_requests = 0` switches it off.
  `--serpapi-fallback`, `--no-serpapi-fallback` and
  `--serpapi-max-requests N` (`--searchapi-…` alike) of `roundtrip` and
  `oneway` override the table for one run:

  ```toml
  [serpapi]
  api_key = "…"
  max_requests = 10   # paid requests per run or deep search (default)
  fallback = true     # default

  [searchapi]
  api_key = "…"
  ```

- A provider that reaches its limit, rejects the key or has no searches
  left is asked no more in that run or deep search, with a warning; after a
  failure the next provider is asked. An airport no provider answered is
  asked again by a later search.
- Fallbacks need the cache. A paid answer is cached like a Google answer
  and stays visible after its provider is switched off.
- The [estimate](#requests-failures-and-diagnostics) and `--max-requests`
  count Google requests only; with `--debug` the log names the paid
  requests per provider.
- No message, warning or log line shows an API key.
- The browser takes the providers from the config file when the server
  starts; its [menu](#menu) shows each provider's balance.

## Browser

`flight-search web` serves the app at `http://127.0.0.1:8765` (`--port` picks
another port). It uses the search defaults, configuration and cache of
the command line. Each search, estimate, deep search and market comparison
opens the cache on its own; if the cache cannot be used, the browser shows the
message with the file and its cause and nothing starts.

### Form and link

- **Destinations** open with the config file's `region` and `countries` as
  chips, and its `dest` and `add_dest` as airport chips; without any the
  form opens with no destination. While the form has none, already when it
  opens, the destination field shows "No destination airports selected.",
  followed by the warnings about unknown codes when only those were chosen.
  A chosen country or airport the airport data does not know, such as a
  configured or linked `UK`, stands as its own chip and is an error at the
  field,
  e.g. `Unknown country code: UK. Remove it to search.`; the search starts
  once the chip is removed. Unknown codes the form cannot remove, those of
  an own region or of the config's `exclude` and `exclude_countries`, stand
  below the field in amber as a hint as soon as the request count is
  estimated, before the search; the rest of the destination can be
  searched. A change of the mode or the destination hides the hint until
  its new count answers; other edits keep it. The status after the search does not repeat them; it names
  only failed requests, such as `3 discovery requests failed. Results may
  be incomplete.`
  The regions on offer are `europe` and those of the config file, united
  like on the command line.
- The group **Airports** adds single destination airports to
  the chosen regions and countries in both modes, like `--add-dest`. Each
  chosen airport is fetched alone per day (one-way) or per day and direction
  (round trip), and a configured `dest` or `add_dest` shows there as
  removable airports.
  Airport suggestions list every airport, whatever the **Airlines** filter
  holds.
- Each mode keeps its own form, including unsent edits, across reloads and
  server restarts at the same address and port. A mode whose form was never
  saved starts with the shared fields of the other mode: airports, dates,
  destinations, airlines, departure times and allowed codeshares.
- Starting a search in the other mode while one is running prompts you to
  cancel the running search. In-flight requests can finish, but the cancelled
  search publishes no results.
- The address bar mirrors the form as a shareable link, for example
  `?mode=roundtrip&origin=MUC&start=2027-02-10&end=2027-03-01&countries=GR&airlines=A3,OA`.
  The link uses the snake_case names of the CLI options (`origin`, `region`,
  `countries`, `dest`, `airlines`, …), separates lists with commas and leaves
  out empty fields; allowed codeshares are `allow_codeshare=true`. A region the
  link or saved form names that the config file no longer defines, such as
  `region=configured`, is dropped; an unknown origin, country, destination
  airport or airline stays and is an error at its field, e.g.
  `Unknown origin airport code XXX.` Any unknown code, configured or from a
  link, is no longer offered once its chip is removed. Origin, country,
  airport and airline codes are read in any case, `countries=gr` as `GR`,
  and without the spaces around them, `countries=DE, IT` as DE and IT. An
  opened link fills the form of its mode but does not search. A field the
  link leaves out opens empty, not with your configured default; unknown
  parameters are ignored; a past date stays in the form and gets an error at
  its field when you search. A reload keeps the mode the address names.
- After you edit a form with results, **Form changed – search again** tells
  you to run the search again for the new inputs.
- Next to **Search flights** the form predicts the requests of the search
  ("≈ n requests") and turns that note into a warning colour once it exceeds
  `max_requests` from the configuration file. The prediction counts only
  requests the cache cannot answer, so a repeat search can predict almost
  nothing; for a round trip with region or country destinations it includes an
  upper bound for confirming the shortlist. Deep searches are not part of the
  prediction. The browser has no request budget; `--max-requests` limits only
  the command line.

### Pickers

The pickers (airports, destinations, airlines) work by keyboard: type to
filter, ↑/↓ move through the list and Enter toggles the highlighted entry; the
search text clears and the list stays open. Esc clears the search text first
and then closes the list. With an empty search, Backspace or ← marks the last
chosen chip, ← and → move the mark, and Backspace or Delete removes the marked
chip.

### Errors

Errors appear at the field they concern; an error without a field appears
below the form. An error inside the folded **More search filters** marks its
summary with the number of errors, and **Search flights** unfolds it and
focuses the first faulty field instead of sending the search.

### Theme

The sun/moon switch in the header toggles light and dark mode for both modes.
The app starts dark and the browser remembers your choice.

### Menu

The menu button right of the theme switch opens a panel from the right with
**Paid fallbacks**, **Settings** and, at its foot, `flight-search <version>`.
Esc, the close button or a click beside the panel close it. Nothing in it
can be edited: everything comes from the config file at server start.

- **Paid fallbacks** lists SerpApi, then SearchApi, with the credits each
  key has left and its limit per search; a provider that is off says why.
  Without any key the section says which `api_key` to set.
- A balance below the limit is a warning in amber, a balance that cannot be
  read an error in red; a dot on the menu button shows the worse of them.
- **Settings** shows the cache with its lifetime, `Stale after` and the
  config file.
- The page asks the balances when it loads and after every run, deep
  search or market comparison ends; only active providers are asked, at
  their free account endpoints.

### Results

Results are grouped by city. The sort bar has one button each for **Price**,
**Travel time** (flight and connection time; for a round trip of both
directions, without the stay at the destination) and **Stops** (for a round
trip of both directions together); clicking the active one reverses its
direction. Cities follow their first result in the active sort.

Flight cards show their segments with local times, airlines and layovers and
link to Google Flights: one-way cards with **Outbound**, round-trip cards with
**Outbound**, **Return** and **Round trip**. Round-trip cards also show the
time at the destination, from the outbound arrival to the return departure,
and the total travel time. In the round-trip views a price marked `cheapest`
is the lowest of its group; any other price shows its surcharge over that one,
such as `+€4`. One-way cards show the price alone.

A stale price, older than `stale_after` from the configuration file
([default](#requests-failures-and-diagnostics)), shows its age in an amber
mark such as `2d ago` right before the price, above it in the list of
combinations; on the flight options of **Outbound first** the mark stands
beside `cheapest` or the surcharge.
Its tooltip gives the time the price was cached, its accessible name also
the age in words, such as `2 days ago`. A
round-trip price takes the older fetch of its two flights. Fresh prices show
no mark. The mark is decided when the result is built, so a result kept open
past `stale_after` gets no mark until the next search. The form has no field
for the threshold.

Round-trip results have two views:

- **Complete pairs** (the default) shows one card per date pair of a city,
  over all its airports, at first with the first combination of outbound and
  return flight in the current sort. Unfold **n combinations on this date
  pair** to see every combination as a matrix (outbound × return) or, on
  narrow screens and for many flights, as a list, and pick another one; the
  card keeps the combination you picked, also when the sort changes. Every
  combination at the lowest price of the date pair says `cheapest`.
  Combinations that tie in the active sort follow the lower price, then fewer
  stops, shorter travel time and the earlier flights.
- **Outbound first** lists outbound flights; the price, travel time and stops
  of each are the best of the round trips it allows, each taken on its own,
  and its surcharge is over the city's cheapest outbound. Choosing one shows
  its return flights, priced as outbound plus return, with the surcharge over
  the cheapest return; choosing another outbound keeps the chosen return while
  that outbound allows it, else the first return in the sort is chosen. The
  view ends in **Your combination** with its price, metrics and the three
  Google Flights links; on a low window, or a narrow one where the chosen
  cards above show them, it leaves out its segment lines. On wide screens the
  return column stays in view while you scroll; on narrow ones the return
  flights appear below the chosen outbound.

Each round-trip city shows `per_city` pairs (default 3, also settable in the
configuration file) and folds away the rest; `--top` applies only to the
command line. A city whose phase-1 candidates are not yet confirmed still
appears, below the cities with confirmed results and by estimated price
(`estimated from …`), so you can start its deep search. Pairs the cache
answers are confirmed on top without requests. To confirm more pairs in a new
search, raise `max_candidates` in the configuration file.

One-way results are also grouped by destination city. **Show n more** reveals
more flights from that city locally, without another request.

### Market comparison

**Compare markets** on a pair card, a one-way card or the chosen combination in
**Outbound first** prices the same physical itinerary in every Google Flights
market. It first matches the exact flights in the shopping results, then opens
each eligible market's Google booking page in an offscreen headful Chrome and
reads the OTA/vendor prices from Google's booking response. The table ranks
markets by the cheapest vendor total, shows the vendor and confirmed price, and
marks rows that fall back to the Google shopping price. The current market is
marked, and the cheapest market is highlighted.

An **Adults** select of 1–9 beside **Thorough** chooses the number of adults the
comparison prices. It starts at the search's adult count, and every market's
shopping search and booking page is priced for that count. The choice belongs to
that comparison alone: reopening it restores its count, and a new dialog starts
again from the search's count. While the comparison's count differs from the
search's, the dialog does not show the original search total, since a total
priced for another count is not comparable. The target and estimate lines name
the chosen count.

A pair takes roughly 9–10 minutes; a one-way about half. Google sometimes
returns only airline-direct rows or a sparse vendor list on the first load, so
such a page is reloaded once and the vendor rows are merged. **Thorough** always
loads every eligible page a second time and merges both lists; it roughly
doubles the time. The estimate names the shopping requests, the vendor pages
(up to twice that many in the normal mode) and the time; it also says when the
shopping requests exceed `max_requests`, but the comparison still starts, because
the user asked for it explicitly. The comparison never reads the cache: every
market is searched afresh, so a restart does not reuse the previous answers.
With the cache on, each comparison that finished at least one market is added
to the history once it ends, also a cancelled or failed one, with every
market's shopping answer and the vendor offers of every booking page loaded;
if that write fails, the result stays and the dialog says **Not saved to
history**.

The comparison runs in the background with progress and cancel; a notice at the
edge of the screen keeps a running or finished comparison reachable with
**show** and **Cancel**. It keeps completed rows on cancel or failure, and is
limited to one at a time across all search runs. A cancel that arrives after the
comparison has finished its work is refused. A new search in the same mode
cancels a comparison still running for the result it replaces. The market check
stops after eight failed markets in a row, or more than a tenth after 20; the
vendor phase after eight failed pages in a row, or more than a quarter. A stopped
market check keeps the requests already sent and skips the vendor phase, so a
throttled address opens no booking pages. It needs
Chrome or `uv run playwright install chromium`, a desktop display and no
headless browser ([ADR 0015](adr/0015-browser-ota-vendor-prices.md)). A failed
vendor lookup keeps the row with its Google shopping price and marks it; it is
not presented as OTA-confirmed. A comparison sends many requests from your IP;
Google may answer with an unusual-traffic page or block that address for a while,
which also affects normal Google use. Google may personalise by IP, the cheapest
market can require a local billing address or payment method, and card-issuer FX,
local taxes or payment restrictions can make the cheapest price impractical.

### Deep search

**Deep search …** on a city searches that one city deeper, with the inputs of
the finished search, not unsent edits of the form. A dialog offers the ways
with their estimated extra requests (`≈ n`):

- round trip: **Confirm next n pairs** (the next `per_city` phase-1
  candidates) and **All days of this city** (every date pair of the city not
  yet confirmed; at most one request per outbound and per return day the
  search has not fetched for the city);
- one-way: **All days of this city** (each airport of the city alone on every
  day not yet fetched alone).

A way with nothing left is greyed out, and a city with nothing left on any way
shows a disabled **Fully searched** instead of **Deep search …**. In the
round-trip matrix, a `≈` cell of **Outbound × return** and the **check**
button of a `≈` return alternative in **Destinations × outbound** check that
one date pair.

The deep search runs in the background, several cities at once. A notice at
the edge of the screen shows the city, the mode, the progress and **Cancel**;
a cancel keeps what was fetched. When it ends, the notice names the new
results and **show** leads to the city. A new search in the same mode cancels
the deep searches still running for the results it replaces. A deep search has
no request budget.

### Price matrix

Above the round-trip list, a **Price matrix** has two views for one departure
airport at a time; it opens in the first:

- **Destinations × outbound** shows, per destination city and outbound day,
  the best price with its return day; a checked price comes before an
  estimate, and clicking a cell with more priced return days lists them.
- **Outbound × return** shows one city (**Destination city**): a column per
  return day and a row per outbound day that has at least one return day the
  trip length allows; `×` marks a return day the trip length rules out for
  that outbound day.

A price marked `≈` is an estimate from the phase-1 bulk search: the cheapest
outbound plus the cheapest return of those days, with no check that the two
flights fit together or that the price still holds. An unmarked price is a
pair checked with Google Flights. If phase 2 confirms no pair but phase 1
found prices, the browser still shows the matrix with these estimates and
says so in the status line.

Above the one-way list, a **Price matrix** shows the cheapest flight per
destination city and departure day for one departure airport at a time
(**Departure airport**, the first airport of the search by default). It pages
through 14 days at a time, lists the 15 cheapest cities until you choose
**Show all n destinations**, and hides cities without a flight unless you tick
**Show destinations without flights**. A cell shows the price, `—` for no
flight and `!` for a failed request.

In both matrices and every view, days no trip can use, such as a weekday the
search leaves out, get no column. Clicking a city jumps to its flights in the
list; the matrix never filters the list.

### Diagnostics

The server logs the search plan, discovery, confirmation and deep-search
activity to stderr by default. Set `debug = false` in `config.toml` or pass
`--no-debug` to turn off these diagnostics; `--debug` overrides the config
file. Use `flight-search web 2>browser-search.log` to capture them in a file.

## Configuration

The config file `~/.config/flight-search/config.toml` (or
`$XDG_CONFIG_HOME/flight-search/config.toml`) sets defaults for `roundtrip`,
`oneway`, `airports` and the browser server (`web`).

- The keys are the option names with `_` instead of `-` (`--origin` of
  `roundtrip` is `home_airports`); lists become comma-separated values, and
  `~` in `cache_dir` and `output` means your home directory. The command line wins
  over the file, the file over the built-in default. `--help` shows the
  defaults in effect, including those from the file.
- Once the command line names any of `--region`, `--countries`, `--dest` or
  `--add-dest`, the file's `region`, `countries`, `dest` and `add_dest` no
  longer apply, so `countries = ["ES"]` in the file plus `--region levant`
  searches the Levant only. Inside the file, `dest` together with `region`,
  `countries` or `add_dest` stops `roundtrip`, `oneway`, `airports` and `web`
  with exit code 2.
- The tables `[serpapi]` and `[searchapi]` are described under
  [Paid fallbacks](#paid-fallbacks). A top-level key such as
  `serpapi_max_requests`, an unknown key in a table and a negative
  `max_requests` stop the run with exit code 2.
- An own region `[regions.<name>]` is used as `--region <name>`, also in a
  list. `countries = ["IL", "LB", "JO"]` selects the airports of these
  countries worldwide, `continents = ["AF"]` those of a continent
  (OurAirports' codes `AF`, `AS`, `EU`, `NA`, `OC`, `SA`);
  `within_km = 1200` selects every airport within that many km of `home`;
  there is no built-in centre, so a region with `within_km` in a file without
  `home` stops every command that reads the file with exit code 2.
  `airports = ["FAO", "TFS"]` names airports like `--add-dest`, each fetched
  alone. A region with several keys unites them. `home` also sets the km
  column of `flight-search airports`; without `home` the list has no km
  column. Codes are
  not checked against the airport data when the file is read; an unknown one
  warns per run ([Destinations](#destinations)).
- A `region` of the file that names no known region stops `roundtrip`,
  `oneway`, `airports` and `web` with exit code 2, naming the known regions and the
  file; a destination on the command line drops it first.
- `oneway` takes the destination keys `region`, `countries`, `dest`,
  `add_dest`, `exclude`, `exclude_countries` and `include_small`, and
  `airlines`, `allow_codeshare`, `max_requests`, the cache keys
  `cache_dir`, `cache_ttl`, `stale_after` and `cache`, and the market keys `currency`,
  `country` and `language`, plus the file's regions and `home` as the centre
  of `within_km`; `home_airports` and every other key do not apply.
- The run stops with exit code 2 on an unknown key (also inside `home` or a
  region, and `start`/`end`, which are set per search), a value of the wrong
  type, a `home` outside -90..90 / -180..180, a file that cannot be read or is
  not UTF-8, a region named `europe` (built in), a region name that is empty,
  contains a comma or starts or ends with whitespace, a region without
  `countries`, `continents`, `airports` and `within_km`, an empty code in a
  region's `countries`, `continents` or `airports`, or a `within_km` that is
  not a finite positive number.

## JSON output

`--format json` writes to stdout; `--output <file>` also writes the JSON to a
file.

- `roundtrip` and `oneway` write the same `query` keys with the same meaning,
  in the same order; only `roundtrip` adds `return_days`, `min_nights`,
  `max_nights` and, with `--airlines` and `--compare-roundtrip`,
  `roundtrip_airlines` (an empty list, because the comparison covers all
  airlines). The shared keys are `origins`, `depart_days`, `start`, `end`,
  `regions`, `countries`, `dest` (the `--dest` codes), `added_destinations`
  (the `--add-dest` codes), `airlines` (an empty list without `--airlines`),
  `allow_codeshare` (`false` without `--airlines`) and `settings`.
  `regions` lists the chosen regions in their order, a config region by its
  name. `regions`, `countries`, `dest` and `added_destinations` are `null`
  when none is chosen.
- Each `outbound` and `return` object contains `segments`, the number of
  flight legs, and `layovers`, a list of objects with `airport` (the arrival
  airport of the preceding leg) and `minutes` (time between legs); for direct
  flights `layovers` is empty. Each direction also has a `self_transfer` flag,
  and each leg lists its `operating_airline` alongside its selling `airline`.
  `operating_airline_reported` says whether the provider named the operator;
  without it, `operating_airline` is the selling airline.
- Each direction has `fetched_at`, the UTC time its price was fetched, like
  `2027-01-15T09:00:00Z`; a `roundtrip` result also has it beside `currency`,
  the older of its two directions.

## Google Flights links

Every confirmed itinerary gets a deterministic, offline-built
`https://www.google.com/travel/flights/booking?tfs=…` link. JSON carries three
fields:

| Field          | Contents                                                                   |
| -------------- | -------------------------------------------------------------------------- |
| `booking_url`  | Both legs encoded as one two-segment itinerary (open-jaw included).        |
| `outbound_url` | The outbound one-way only.                                                 |
| `return_url`   | The return one-way only.                                                   |

The tool's total is the sum of **two separately booked one-way tickets**,
while `booking_url` opens both legs as a single Google Flights itinerary.
Google may therefore show a different price, or no through-fare for
mixed-carrier open-jaws. `outbound_url` and `return_url` open the exact
one-ways the displayed price is made of.

## Airport data

`src/flight_search/data/airports.csv` is generated from
[OurAirports](https://ourairports.com/data/): scheduled-service, IATA-coded
airports worldwide, intersected with the airports `fli` can query. The snapshot
holds 3835 airports (3173 medium and large, 662 small).

The region `europe` is applied at runtime: Europe
(`continent = EU`, which includes the European part of Russia), North Africa
(`MA, DZ, TN, LY, EG, EH`), Turkey (`TR`) and the Caucasus (`GE, AZ, AM`), plus
all of Greece, Cyprus, Spain and Portugal whatever their OurAirports continent
(Rhodes, Kos, Cyprus, the Canaries). Medium and large airports are used by
default (658); `--include-small` adds 62 smaller scheduled airports.

Curated `metros.toml` groups multi-airport cities so open-jaw works within a
metro (London, Paris, Milan, Rome, Barcelona, Stockholm, Oslo, Istanbul,
Moscow, Frankfurt, Düsseldorf, Munich, Brussels, Basel, Venice, Florence,
Warsaw, Bucharest, Tenerife, Glasgow, Belfast, Alexandria), and provides
display-name fixes for airports whose municipality is a suburb (Zagreb,
Marseille, Nice, Toulouse, Tirana, Skopje, Pristina, …).

`flight-search refresh-airports` (or `uv run python scripts/refresh_airports.py`)
regenerates the snapshot from the upstream dataset.
