<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img src="docs/assets/logo-light.svg" width="96" height="96" alt="">
  </picture>
</p>

<h1 align="center">flight-search</h1>

<p align="center">
  Cheap round trips, open jaws and one-way flights from Google Flights,<br>
  in your terminal or a local browser.
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#in-the-browser">Browser</a> ·
  <a href="#on-the-command-line">Command line</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="docs/behaviour.md">Details</a>
</p>

---

Finds cheap round trips and one-way flights on Google Flights from your home
airports. Give it a date range, the weekdays you want to fly
out and back and a set of destinations; it returns the cheapest combinations
of **two separate one-way tickets**, including open jaws such as out
`FRA → FCO` and back `CIA → FRA`.

```text
1  €135  Thessaloniki (GR) · 4 nights · 2 segments · open
         out  Wed 10.02.  MUC → SKG                   10:20 – 13:20  A3
         in   Sun 14.02.  SKG → MUC                   08:10 – 09:30  A3

2  €163  Heraklion (GR)    · 4 nights · 4 segments · open
         out  Wed 24.02.  MUC → ATH [2:15 h] → HER  11:05 – 17:45  A3
         in   Sun 28.02.  HER → ATH [6:45 h] → MUC  08:10 – 17:25  A3
```

Times are local; `open` is a clickable Google Flights link to the itinerary.

## Install

flight-search needs [uv](https://docs.astral.sh/uv/), which also fetches a
suitable Python (3.12 or newer) if you have none.

**macOS**

```sh
brew install uv
```

**Windows** (PowerShell)

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Windows Terminal shows the links as clickable. In PowerShell 5.1, write JSON
with `--output results.json` instead of `>`, which would produce UTF-16.

**Then**

```sh
git clone https://github.com/xaniox/flight-search.git
cd flight-search
uv sync
uv run flight-search --help
```

For a `flight-search` command available everywhere, run
`uv tool install --editable .` and then `uv tool update-shell`, and restart
the shell. The examples below use the short form `flight-search`.

## In the browser

```sh
flight-search web
```

Open the address it prints, choose **Round trip** or **One-way**, fill in
airports, dates and destinations and press **Search flights**. Results come
grouped by city, with a price matrix over the days and links to Google
Flights. **Deep search …** searches one city further, and the address bar
holds a link to the search that you can share or bookmark. **Compare
markets** on a pair, one-way flight or chosen combination looks for the exact
itinerary in your own Google Flights market first, then in all others, and
reads the real OTA/vendor prices in an offscreen Chrome. Time, **Thorough**, the
Chrome requirement and the request cost are in
[Market comparison](docs/behaviour.md#market-comparison)
([ADR 0015](docs/adr/0015-browser-ota-vendor-prices.md)).

## On the command line

Cheapest round trip across Europe, North Africa, Turkey and the Caucasus
(about 2–4 minutes on a cold cache, such as the first run):

```sh
flight-search roundtrip --region europe \
  --start 2027-03-05 --end 2027-03-22 \
  --depart-days fri --return-days sun,mon \
  --min-nights 2 --max-nights 3 \
  --top 20 --best-per-city
```

Faster: with the region `weekend` of the config file below, only airports
within 1200 km of home, wherever the search starts (about 1–2 minutes):

```sh
flight-search roundtrip --region weekend \
  --start 2027-03-05 --end 2027-03-22 \
  --depart-days thu,fri --return-days sun,mon
```

Chosen airports or countries, with departure and arrival times:

```sh
flight-search roundtrip --dest BCN,GRO,REU \
  --start 2027-03-05 --end 2027-03-22 --depart-days fri --return-days sun

flight-search roundtrip --countries ES,PT \
  --start 2027-03-05 --end 2027-04-05 --depart-days fri --return-days sun \
  --depart-after 17:30 --return-arrive-before 22:00
```

One-way flights from any airports, for example onward from a trip
destination:

```sh
flight-search oneway --origin LCA,PFO --countries GR \
  --start 2027-04-16 --end 2027-04-20 --airlines A3
```

`flight-search <command> --help` lists every option with the default in
effect. `--format json` gives machine-readable output, `--dry-run` shows how
many requests a search would need, and Ctrl-C cancels a running search.

## Configuration

Your own defaults go into a config file; the command line wins over it.
Where the file lives and which keys it takes:
[Configuration](docs/behaviour.md#configuration).

```toml
home_airports = ["MUC"]          # like --origin MUC
exclude_countries = ["RU", "BY"]
airlines = ["A3", "OA"]          # like --airlines A3,OA
allow_codeshare = true           # like --allow-codeshare
home = { lat = 48.354, lon = 11.786 }  # centre of within_km

[regions.weekend]                # use as --region weekend
within_km = 1200

[regions.levant]                 # use as --region levant
countries = ["IL", "LB", "JO"]

[regions.sun]                    # use as --region sun
countries = ["MT", "CY"]
airports = ["FAO", "TFS"]        # each fetched alone, like --add-dest

[serpapi]                        # paid fallback for empty single fetches
api_key = "…"
```

## Good to know

- Each result is two separately booked one-way tickets: no protection if you
  miss the return, and Google may show another price for the combined link.
- The search first estimates prices in bulk, then confirms a shortlist. The
  result is the best confirmed offer, not a proven global minimum.
- With an API key for SerpApi or SearchApi in the config file, an airport
  fetched alone that Google answers empty is bought from these paid
  services, up to a limit per run, deep search and refresh. When they are asked and
  how to limit them: [Paid fallbacks](docs/behaviour.md#paid-fallbacks).
- Google throttles too many requests. Every answer is kept in a local SQLite
  cache, shared by all search modes and reused for a set time, so a repeated
  or overlapping search is fast and cheap; an older price is marked as stale
  ([details](docs/behaviour.md#requests-failures-and-diagnostics)).

Details on every view, option interplay, JSON fields and the airport data are
in [docs/behaviour.md](docs/behaviour.md).

## Development

Development rules and the definition of done are in [`AGENTS.md`](AGENTS.md),
setup and commands in [`docs/development.md`](docs/development.md), how the tool is built in
[`docs/architecture.md`](docs/architecture.md), and the decisions behind it in
the [architecture decision records index](docs/adr/INDEX.md).
