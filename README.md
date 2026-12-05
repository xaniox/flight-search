# flight-search

Round-trip and open-jaw flight search on top of
[`fli`](https://github.com/punitarani/fli) (Google Flights), from the
Karlsruhe area by default.

Given a date range, a set of departure weekdays, a set of return weekdays and
an airport region, it estimates every matching date pair from bulk searches,
confirms a ranked shortlist and returns the cheapest confirmed **two separate
one-way tickets**, including open-jaw combinations such as outbound
`FRA → FCO` and return `CIA → FRA` (see [How it works](#how-it-works)). The command `oneway` searches
plain one-way flights from any airports across a date range (see
[One-way flights](#one-way-flights)).

```text
1  €135  Thessaloniki (GR) · 4 nights · 2 segments · open
         out  Wed 10.02.  MUC → SKG                   10:20 – 13:20  A3
         in   Sun 14.02.  SKG → MUC                   08:10 – 09:30  A3

2  €163  Heraklion (GR)    · 4 nights · 4 segments · open
         out  Wed 24.02.  MUC → ATH [2:15 h] → HER  11:05 – 17:45  A3
         in   Sun 28.02.  HER → ATH [6:45 h] → MUC  08:10 – 17:25  A3
```

`out` and `in` show departure and arrival in local time. `segments`
counts the flight legs in both directions combined. Layover times appear
at the connecting airport. A route such as `MUC → LGW [3:00 h] ⇢ STN → ATH`
uses `⇢` for the transfer between airports. Columns align across the
displayed results when the terminal is wide enough.

`open` is a clickable Google Flights deep link for that exact itinerary.
With `--verbose`, the terminal shows labeled links for the trip, outbound
and return. Redirected output and `--format json` include full URLs.

## Install

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run flight-search --help
```

For a global command (this is what is installed on this machine):

```sh
uv tool install --editable .
# then, with ~/.local/bin on PATH:
flight-search --help
```

The examples below use `uv run flight-search`; a globally installed
`flight-search` works identically.

### Windows

Requires Python 3.12+ and uv:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
uv sync
uv run flight-search --help
```

`uv tool install --editable .` adds a global `flight-search` command (run
`uv tool update-shell`, then restart the shell). The cache is
`%USERPROFILE%\.cache\flight-search`; Windows Terminal renders clickable
links, and `--output results.json` avoids PowerShell 5.1's UTF-16 `>`
redirection.

## Local browser

```sh
uv run flight-search web
```

Open `http://127.0.0.1:8765` and choose **One-way** or **Round trip**.
Use `--port` to pick another local port.
The browser uses the existing search defaults, configuration and disk cache.
In **Destinations**, the group **Airports** adds single destination airports to the
chosen regions and countries in both modes. Each chosen airport is fetched
alone per day (one-way) or per day and direction (round trip), and a
configured `add_dest` shows there as removable airports.
Airport suggestions list every airport, whatever the **Airlines** filter holds.
Each mode keeps its own form, including unsent edits, across reloads and
server restarts at the same address and port. A mode whose form was never
saved starts with the shared fields of the other mode: airports, dates,
destinations, airlines, departure times and allowed codeshares. Starting a
search in the other mode while one is running prompts you to cancel the
running search. In-flight
requests can finish, but the cancelled search publishes no results.
The address bar mirrors the form as a shareable link, for example
`?mode=roundtrip&from=MUC&start=2027-02-10&end=2027-03-01&countries=GR&airlines=A3,OA`.
The link uses the snake_case names of the CLI options (`from`, `region`,
`countries`, `dest`, `airlines`, …), separates lists with commas and leaves out
empty fields; the configured destination is `region=configured`, allowed
codeshares are `allow_codeshare=true`. An opened link fills the form of its
mode but does not search. A field the link leaves out opens empty, not with
your configured default; parameters the form does not know are ignored; a past
date stays in the form and gets an error at its field when you search. The
search starts with **Search flights**. A reload keeps the mode the address
names.
After you edit a form with results, **Form changed – search again** tells
you to run the search again for the new inputs.

The pickers (airports, destinations, airlines) work by keyboard: type to
filter, ↑/↓ move through the list and Enter toggles the highlighted entry;
the search text clears and the list stays open. Esc clears the search text
first and then closes the list. With an empty search, Backspace or ← marks the
last chosen chip, ← and → move the mark, and Backspace or Delete removes the
marked chip.

Errors appear at the field they concern; an error without a field appears
below the form. An error inside the folded **More search filters** marks its
summary with the number of errors, and **Search flights** unfolds it and
focuses the first faulty field instead of sending the search.

The sun/moon switch in the header toggles light and dark mode for both
modes. The app starts dark and the browser remembers your choice.

Results are grouped by city. The sort bar has one button each for **Price**,
**Travel time** (flight and connection time; for a round trip of both
directions, without the stay at the destination) and **Stops** (for a round
trip of both directions together); clicking the active one reverses its
direction. Cities follow their first result in the active sort. Flight cards
show their segments with local times, airlines and layovers and link to
Google Flights: one-way cards with **Outbound**, round-trip cards with
**Outbound**, **Return** and **Round trip**. Round-trip cards also show the
time at the destination, from the outbound arrival to the return departure,
and the total travel time. In the round-trip views a price marked `cheapest`
is the lowest of its group; any other price shows its surcharge over that one,
such as `+€4`. One-way cards show the price alone.

Round-trip results have two views. **Complete pairs** (the default) shows one
card per date pair of a city, over all its airports, at first with the first
combination of outbound and return flight in the current sort. Unfold
**n combinations on this date pair** to see every combination as a matrix
(outbound × return) or, on narrow screens and for many flights, as a list, and
pick another one; the card keeps the combination you picked, also when the
sort changes. Every combination at the lowest price of the date pair says
`cheapest`. Combinations that tie in the active sort follow the lower price,
then fewer stops, shorter travel time and the earlier flights.
**Outbound first** lists outbound flights; the price, travel time and stops
of each are the best of the round trips it allows, each taken on its own, and
its surcharge is over the city's cheapest outbound. Choosing one shows its
return flights, priced as outbound plus return, with the surcharge over the
cheapest return; choosing another outbound keeps the chosen return while that
outbound allows it, else the first return in the sort is chosen. The view ends
in **Your combination** with its price, metrics and the three Google Flights
links; on a low window, or a narrow one where the chosen cards above show them,
it leaves out its segment lines. On wide screens the return column stays in
view while you scroll; on narrow ones the return flights appear below the
chosen outbound.

Each round-trip city shows
`per_city` pairs (default 3, also settable in the configuration file) and
folds away the rest; `--top` applies only to the command line. A city whose
phase-1 candidates are not yet confirmed still appears, below the cities with
confirmed results and by estimated price (`estimated from …`), so you can
start its deep search. Next to the search button the form predicts the requests of the search ("≈ n requests")
and turns that note into a warning colour once it exceeds `max_requests` from
the configuration file. The prediction counts only requests the disk cache
cannot answer, so a repeat search can predict almost nothing; for a round trip
with region or country destinations it includes an upper bound for confirming
the shortlist. Pairs the cache answers are confirmed on top without requests.
Deep searches are not part of the prediction. To confirm more pairs in a new
search, raise `max_candidates` (`--max-candidates`) in the configuration file.

**Deep search …** on a city searches that one city deeper, with the inputs
of the finished search, not unsent edits of the form. A dialog
offers the ways with their estimated extra requests (`≈ n`): for a round trip
**Confirm next n pairs** (the next `per_city` phase-1 candidates) and
**All days of this city** (every date pair of the city not yet confirmed; at
most one request per outbound and per return day the search has not fetched
for the city), for one-way **All days of this city** (each
airport of the city alone on every day not yet fetched alone). A way with
nothing left is greyed out, and a city with nothing left on any way shows a
disabled **Fully searched** instead of **Deep search …**. In the
round-trip matrix, a `≈` cell of **Outbound × return** and the **check**
button of a `≈` return alternative in **Destinations × outbound** check that one date
pair. The deep search runs in the background, several cities at once. A
notice at the edge of the screen shows the city, the mode, the progress and
**Cancel**; a cancel keeps what was fetched. When it ends, the notice names
the new results and **show** leads to the city. A new search in the same
mode cancels the deep searches still running for the results it replaces.
Neither a browser search nor a deep search has a request budget;
`--max-requests` limits only the command line.

Above the round-trip list, a **Price matrix** has two views for one departure
airport at a time. **Destinations × outbound** shows, per destination city and
outbound day, the best price with its return day; a checked price comes before
an estimate, and clicking a cell with more priced return days lists them.
**Outbound × return** shows one city (**Destination city**): a column per return
day and a row per outbound day that has at least one return day the trip
length allows; `×` marks a return day the trip length rules out for that
outbound day. The round-trip matrix opens in **Destinations × outbound**.
A price marked `≈` is an estimate from the phase-1 bulk search: the cheapest
outbound plus the cheapest return of those days, with no check that the two
flights fit together or that the price still holds. An
unmarked price is a pair checked with Google Flights. If phase 2 confirms no
pair but phase 1 found prices, the browser still shows the matrix with these
estimates and says so in the status line.

One-way results are also grouped by destination city. **Show n more**
reveals more flights from that city locally, without another request.

Above the one-way list, a **Price matrix** shows the cheapest flight per
destination city and departure day for one departure airport at a time
(**Departure airport**, the first airport of the search by default). It pages
through 14 days at a time, lists the 15 cheapest cities until you choose
**Show all n destinations**, and hides cities without a flight unless you tick
**Show destinations without flights**. A cell shows the price, `—` for no
flight and `!` for a failed request. In both matrices and every view, days no
trip can use, such as a weekday the search leaves out, get no column. Clicking
a city jumps to its flights in the list; the matrix never filters the list.

The server logs the search plan, discovery, confirmation and deep-search activity
to stderr by default. Set `debug = false` in `config.toml` or pass `--no-debug`
to turn off these diagnostics. `--debug` overrides the config file. Use
`uv run flight-search web 2>browser-search.log` to capture diagnostics in a file.

## Quick start

`weekend` remains an alias of `roundtrip`, with the same options, config file
and output.

Cheapest round trip across Europe including Cyprus, the Greek islands and the
Canaries, plus North Africa, Turkey and the Caucasus, over the next two weeks: (658 airports — roughly 2–4 minutes on a cold cache)

```sh
uv run flight-search roundtrip \
  --start 2026-11-13 --end 2026-11-30 \
  --depart-days fri --return-days sun,mon \
  --min-nights 2 --max-nights 3 \
  --top 20 --best-per-city
```

A faster short-haul scan (airports within 1200 km of Karlsruhe, ~1–2 minutes):

```sh
uv run flight-search roundtrip \
  --region weekend \
  --start 2026-11-13 --end 2026-11-30 \
  --depart-days thu,fri --return-days sun,mon
```

A specific city group:

```sh
uv run flight-search roundtrip \
  --dest BCN,GRO,REU \
  --start 2026-11-13 --end 2026-11-30 \
  --depart-days fri --return-days sun
```

Only Spain, with a departure window and a Sunday-evening deadline, plus a
round-trip price comparison:

```sh
uv run flight-search roundtrip \
  --countries ES,PT \
  --start 2026-11-13 --end 2026-12-14 \
  --depart-days fri --return-days sun \
  --depart-after 17:30 --depart-before 21:15 \
  --return-depart-after 15:00 --return-arrive-before 22:00 \
  --compare-roundtrip --top 15
```

Machine-readable output:

```sh
uv run flight-search roundtrip ... --format json > results.json
```

### One-way flights

`oneway` searches one-way flights from any airports, for example onward
flights from a trip destination:

```sh
uv run flight-search oneway \
  --from LCA,PFO --countries GR \
  --start 2027-04-16 --end 2027-04-20 --airlines A3
```

- `--from` (at most 13 airports), `--start` and `--end` are required, and so
  is at least one destination: `--countries`, `--region` (comma-separated:
  `europe`, `weekend` or a named region of the config file), `--add-dest` or
  `--dest`. `weekend` selects the same airports as in `roundtrip`: those of
  `europe` within `max_distance_km` (default 1200) of the config file's `home`
  (default Karlsruhe). Regions, countries and `--add-dest` airports are united; `--dest` stands
  alone. Equal dates search one day; without `--depart-days` every day in the
  range counts.
- The options are those of `roundtrip` without the return, night, candidate
  and radius options. `--top` counts cities (default 20); the text shows the
  cheapest flight of each city with its local times, and `--verbose` shows up
  to five flights of each city with their segments and connections.
  `--best-per-city` is accepted and is the default; `oneway` has no
  `--no-best-per-city`.
- A failed request is reported and the search goes on. If every request
  fails, or failures pile up as in a round-trip discovery (eight in a row, or
  more than a tenth after 20 requests), the run stops with its cause and exit
  code 2. Ctrl-C cancels every queued request, prints `Cancelled.` and exits
  with code 130, as in `roundtrip`.
- A run needs days × (batches + airports named by `--dest` or `--add-dest`)
  requests; `--dry-run` prints the estimate, and an estimate above
  `--max-requests` stops the run with exit code 2. Like the browser, the
  estimate counts only the requests the cache cannot answer, so a warm repeat
  run passes a lower budget; `--no-cache` counts them all. A city already found also
  gets the flights of its airports fetched alone that are still fresh in the
  cache, for example from a deep search, so a repeat run
  can show more flights for it.
- `--format json` and `--output` give the envelope of `roundtrip`: `results`
  holds every flight of the shown cities, `best_per_city` the cheapest per city.
- Of `config.toml`, only `airlines`, `exclude_countries`, `allow_codeshare`,
  `max_requests`, the cache keys `cache_dir`, `cache_ttl` and `cache`, and the
  market keys `currency`, `country` and `language` apply, plus named regions
  chosen with `--region` and the radius of `weekend`; home airports,
  destinations and every other key do not. An option on the command line beats
  the file.

## Options worth knowing

| Option | Meaning |
| --- | --- |
| `--from` | Home airports, default `FKB,STR,SXB,FRA`. All are searched at once. |
| `--region europe\|weekend\|<name>` | `europe` = every scheduled airport in Europe including Cyprus, the Greek islands and the Canaries, plus North Africa, Turkey and the Caucasus (658); `weekend` = the same, within `--max-distance-km` of Karlsruhe (or the `home` of the config file); `<name>` = a named region from the config file. |
| `--countries`, `--add-dest`, `--exclude`, `--include-small` | Override or narrow the destination set. `--countries` chooses from the worldwide dataset instead of the region, e.g. `--countries IL`; `--add-dest` adds airports to the region or the countries, e.g. `--add-dest TLV`. `--include-small` adds small scheduled airports (more requests); airports named by `--dest`, `--add-dest` or `--from` are always used, even when small. |
| `--dest` | Only these airports, e.g. `--dest TLV`. It stands alone: together with `--region`, `--countries` or `--add-dest` the run stops with exit code 2. Every airport named by `--dest` or `--add-dest` is fetched alone per date and direction instead of in a batch. |
| `--exclude-countries` | Leave out whole countries, e.g. `RU,BY`; explicit `--dest` and `--add-dest` codes are kept. |
| `--depart-days`, `--return-days` | Weekday sets, e.g. `thu,fri` and `sun,mon`. |
| `--start`, `--end` | Date range; both legs must fall inside it. |
| `--min-nights`, `--max-nights` | Trip length constraint. A search builds at most 100,000 departure/return date pairs. |
| `--depart-after`, `--depart-before` | Optional outbound departure window, local time (`17:30`, `21:15`). |
| `--return-depart-after` | Optional earliest return departure from the destination, local time (`15:00`). |
| `--return-arrive-before` | Optional latest return arrival at the home airport, local time. |
| `--airlines`, `--allow-codeshare` | Keep only itineraries where the selling and the operating airline of every leg are listed, e.g. `--airlines A3,OA`; `--allow-codeshare` checks the selling airline only, and a leg without a reported operator counts as operated by its seller. The price is the cheapest matching flight Google returned in a batch, so cheaper matching flights or whole destinations can be missing. |
| `--max-stops` | `ANY`, `0`/`NON_STOP`, `1`/`ONE_STOP`, `2+`. |
| `--top`, `--best-per-city`, `--per-city` | Display count and city diversity in the confirmed shortlist. |
| `--compare-roundtrip` | Also price a conventional same-airport round-trip across all airlines, even with `--airlines`. |
| `--max-candidates` | How many city/date-pair candidates are confirmed exactly with requests (default 60); pairs known without a request are confirmed on top (step 3 of [How it works](#how-it-works)). |
| `--cache-ttl`, `--cache`/`--no-cache` | Disk cache lifetime (default 12h) in `~/.cache/flight-search`; `--no-cache` bypasses it, `--cache` undoes `cache = false` from the config file. |
| `--concurrency`, `--max-requests` | Parallelism and a search request budget before transport retries; the budget counts the requests the cache cannot answer. |
| `--batch-size` | Discovery destinations per request, capped at 10 destinations and 14 airports total including the home airports. |
| `--dry-run` | Print the plan and the estimate of the requests the cache cannot answer, without network calls. |
| `--debug` | Log the search plan, discovery, confirmation, round-trip comparison, and cache activity to stderr. |

Every on/off option has a negative form that switches it off again, for
example when the config file switches it on: `--no-include-small`,
`--no-allow-codeshare`, `--no-best-per-city`, `--no-compare-roundtrip`,
`--no-dry-run`, `--no-verbose`, `--no-debug` and `--no-quiet`. `airports --help` and
`roundtrip --help` show the defaults in effect, including those from the config file.

Ctrl-C during a `roundtrip` or `oneway` search, including the
`--compare-roundtrip` pricing, cancels every queued request, prints
`Cancelled.` and exits with code 130.

If discovery aborts, stderr shows the counts by HTTP status or error type
and sample batches. Add `--debug` to see how many discovery options pass the
time window and airline filter, which lookups use the cache, and why `fli`
retries or rejects a search page. Durations include retries. The request budget
and result counters account for scheduled queries before transport retries.
Use `--quiet --debug 2>flight-search.log` to capture the diagnostics without
progress updates. JSON results are written to stdout.

Time windows are optional; when omitted the whole day qualifies. That covers
the outbound departure window (`--depart-after`/`--depart-before`), the return
departure floor (`--return-depart-after`) and the return arrival deadline
(`--return-arrive-before`).

Google's request format only understands whole hours and its bounds are
inclusive of the whole hour, and the arrival bound is not date-aware. The tool
therefore sends permissive hour bounds and enforces the exact minute (and the
same-day rule, so a Monday 01:00 red-eye does not pass a Sunday 22:00 deadline)
locally on the decoded itineraries. `--return-depart-after 15` and
`--return-arrive-before 22:30` are both valid forms.

## Configuration

An optional file `~/.config/flight-search/config.toml` (or
`$XDG_CONFIG_HOME/flight-search/config.toml`) sets your own defaults for
`roundtrip`, `airports`, and the browser server (`web`); `oneway` takes only
the keys listed under [One-way flights](#one-way-flights).

```toml
home_airports = ["MUC"]          # like --from MUC
currency = "EUR"
exclude_countries = ["RU", "BY"]
airlines = ["A3", "OA"]          # like --airlines A3,OA
allow_codeshare = true           # like --allow-codeshare
home = { lat = 48.354, lon = 11.786 }  # measure --region weekend and the km column from here

[regions.levant]
countries = ["IL", "LB", "JO"]
```

The keys are the option names with `_` instead of `-` (`--from` is
`home_airports`); lists become comma-separated values, and `~` in `cache_dir`
and `output` means your home directory. The command line wins over the file,
the file over the built-in default. `--countries` overrides `--region europe`
and a named region; with `--region weekend` the radius still applies to
`--countries`. `--dest` stands alone: together with `--region`,
`--countries` or `--add-dest` on the command line the run stops with exit
code 2. A region from the file gives way to `--dest` on the command line.
Once the command line names any of `--region`, `--countries`, `--dest` or
`--add-dest`, the file's `countries`, `dest` and `add_dest` no longer apply, so
`countries = ["ES"]` in the file plus `--region levant` searches the Levant.
The same rule holds inside the file: `dest` beats the built-in region of the
file, but `dest` together with `countries`, `add_dest` or a named region stops
`roundtrip` and `web` with exit code 2.
A named region is used as `--region levant`: it selects the airports of its
countries worldwide, like `--countries IL,LB,JO`, and has no radius;
`--countries` overrides it. Without `home` distances are measured
from Karlsruhe. An unknown key (also inside `home` or a region, and
`start`/`end`, which are set per search), a value of the wrong type, a `home`
outside -90..90 / -180..180, a file that cannot be read or is not UTF-8, or a
region named `europe`, `weekend` or `configured` (reserved for the configured
destination of the browser) stops the run with exit code 2.

## How it works

1. **Discovery.** For each distinct departure and return date, the tool queries
   Google's search page in batches with all home airports and as many
   destinations as the caps of `--batch-size` allow (the live measurements
   behind them are in
   [ADR 0002](docs/adr/0002-google-flights-through-a-pinned-fli-wrapped-by-fli-api.md)).
   Airports named by `--dest` or `--add-dest` are fetched alone per date
   instead, and confirmation reuses these single fetches. Discovery keeps the
   cheapest price per airport and date. Its request count grows with
   `(depart dates + return dates) × (batches + single airports)`.
2. **Shortlist.** Cities are ranked by cheapest observed outbound + cheapest
   observed return, with a per-city cap so one cheap city cannot fill the list.
3. **Confirmation.** For each shortlisted city/date pair, complete searches
   (all city airports × all home airports) are run for both legs. Legs are then
   cross-combined: the cheapest outbound and return per airport pair, summed
   over every home/destination airport combination. Open-jaw is detected at
   both ends. Then every pair of a city with a phase-1 candidate whose two
   legs are known without a request is confirmed as well: legs still fresh in
   the cache from an earlier search, or legs whose airports were all fetched
   alone in discovery. So more pairs than `--max-candidates` can be
   confirmed, without extra requests.

Because phase 1 only returns the cheapest page rows per batch, its prices are
an estimate, not a provable lower bound. The result is therefore the best of
the confirmed shortlist, not a mathematically proven global optimum. Raise
`--max-candidates` to widen the confirmation pass.

Prices are for the requested cabin and passenger count, in the requested
currency, and are two **separate one-way tickets**: there is no
missed-connection protection and no single-ticket open-jaw fare. Use
`--compare-roundtrip` to see how the combination compares with a
conventional round-trip. With `--airlines`, the `vs RT` reference price still
covers all airlines. In that case, JSON reports an empty
`query.roundtrip_airlines` list alongside the itinerary's `query.airlines`.
In the JSON of both `roundtrip` and `oneway`, `query` always contains
`airlines` (an empty list without `--airlines`) and `allow_codeshare`
(`false` without `--airlines`).

In JSON, each `outbound` and `return` object contains `segments`, the number
of flight legs, and `layovers`, a list of objects with `airport` (the arrival
airport of the preceding leg) and `minutes` (time between legs). For direct
flights, `layovers` is empty. Each direction also has a `self_transfer` flag,
and each leg lists its `operating_airline` alongside its selling `airline`.

`--verbose` shows individual legs with flight numbers in the same result
layout.
When a connection involves an airport change, it names both airports,
for example `connection LGW ⇢ STN [3:00 h] · airport change`.

## Google Flights links

Every confirmed itinerary gets a deterministic, offline-built
`https://www.google.com/travel/flights/booking?tfs=…` link. The result heading shows a
clickable `open`; JSON carries three fields:

| Field | Contents |
| --- | --- |
| `booking_url` | Both legs encoded as one two-segment itinerary (open-jaw included). |
| `outbound_url` | The outbound one-way only. |
| `return_url` | The return one-way only. |

`--best-per-city` uses the best offer's `booking_url`, so each city row links
to the itinerary shown.

A caveat: the tool's total is the sum of **two separately booked one-way
tickets**, while `booking_url` opens both legs as a single Google Flights
itinerary. Google may therefore show a different price, or no through-fare for
mixed-carrier open-jaws. `outbound_url` and `return_url` open the exact
one-ways the displayed price is made of.

## Airport data

`src/flight_search/data/airports.csv` is generated from
[OurAirports](https://ourairports.com/data/): scheduled-service, IATA-coded
airports worldwide, intersected with the airports `fli` can query. The snapshot
holds 3835 airports (3173 medium and large, 662 small).

The default region (`--region europe`) is applied at runtime: Europe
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

Refresh the snapshot from the upstream dataset:

```sh
uv run flight-search refresh-airports
# or: uv run python scripts/refresh_airports.py
```

List the airports in a region:

```sh
uv run flight-search airports --region weekend
```

## Development

Development rules, commands and the definition of done are in
[`AGENTS.md`](AGENTS.md), how the tool is built in
[`docs/architecture.md`](docs/architecture.md), and the decisions behind it in
the [architecture decision records index](docs/adr/INDEX.md).
