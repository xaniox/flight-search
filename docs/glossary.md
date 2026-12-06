# Glossary

Terms used in code, UI and documents. How things are built: [architecture](architecture.md); user-facing behaviour: [README](../README.md) and [behaviour](behaviour.md).

## Terms

| Term | Meaning | Code name |
|---|---|---|
| Adults | The adult passengers a search prices (`--adults`, `SearchSettings.adults`) and the count one market comparison prices; the comparison's range, default and behaviour are in [Market comparison](behaviour.md#market-comparison). | `SearchSettings.adults`, `ComparisonTarget.adults` |
| Batch | One provider request covering all of the search's origins and several broad destinations for one date and direction; the search's origins are never split. On a return leg they are the request's destinations. Caps: [AGENTS.md](../AGENTS.md#hard-constraints); reasons: [ADR 0002](adr/0002-google-flights-through-a-pinned-fli-wrapped-by-fli-api.md), [ADR 0004](adr/0004-broad-destinations-in-batches-named-airports-alone.md). | `fli_api.destination_batch_size`, `discover.plan_batches` |
| Broad destination | A destination selected through a region or country; searched in batches. Opposite of an explicit destination. | |
| Candidate | One city and date pair with an estimated price from discovery; the input of the shortlist. | `candidates.Candidate` |
| Checked price | A price confirmed by a fetch of the concrete flights; shown without a mark. Opposite of an estimate. | matrix state `checked` |
| City, metro | Airports grouped into one destination city: a curated metro (e.g. London's airports) or same-name airports within 100 km. Open jaws stay within one city. [ADR 0008](adr/0008-airport-data-snapshot.md). | `airports.CityGroup`, city key; `data/metros.toml` |
| Combination | One outbound flight with one compatible return flight of a date pair, named by the two content IDs `outboundId:returnId`; derived in the browser. [ADR 0010](adr/0010-the-backend-sends-a-view-model-with-content-ids.md). | `combinations.js`, `matrix.combinationGrid` |
| Complete pairs | The browser result tab listing confirmed date pairs per city, one card per date pair with all its combinations ([behaviour](behaviour.md#results)). | |
| Configured destination | The destinations set in `config.toml`, offered as a preset in the browser. [ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md). | region `configured` |
| Confirmation (phase 2) | The sequential fetch of concrete flights for each shortlisted candidate and direction; turns estimates into checked prices. [ADR 0003](adr/0003-two-phase-search-for-separate-one-way-tickets.md). | `detail.confirm_options` |
| Date pair | One departure date with one return date. | `dates.DatePair` |
| Deep search | A city-scoped follow-up search on a finished browser result, one job per city. Kinds: "Confirm next n pairs", "All days of this city" (the only kind for one-way) and one chosen date pair; a city with nothing left is **Fully searched**. Controls: [behaviour](behaviour.md#deep-search); flow: [architecture](architecture.md#deep-search); reasons: [ADR 0009](adr/0009-local-browser-app-with-server-side-search-jobs.md). | `deep_search.py`; kinds `next`, `all`, `pair` |
| Destination choice | What a search chose as destinations: regions, countries and airports by code, united into the selected airports, the same in every mode and surface. [ADR 0016](adr/0016-destinations-are-the-union-of-regions-countries-and-airports.md). | `destinations.DestinationChoice`, `destinations.Selection` |
| Discovery (phase 1) | The batched search per date and direction that yields the cheapest price per airport and day; its round-trip prices are estimates. [ADR 0003](adr/0003-two-phase-search-for-separate-one-way-tickets.md). | `discover.run_discovery` |
| Estimate (`≈`) | A round-trip price summed from the cheapest discovery outbound and return of a city, not yet confirmed as a bookable combination. One-way has no estimates, its batch fetch returns concrete flights. | matrix state `estimate` |
| Explicit destination | An airport named directly (`--dest`, `--add-dest`, picker group **Airports**); fetched alone per date and direction and reused in confirmation. `--dest` stands alone, `--add-dest` adds to the broad selection. [ADR 0004](adr/0004-broad-destinations-in-batches-named-airports-alone.md). | `destinations.Selection.explicit` |
| Open jaw | An itinerary whose return leaves from or lands at a different airport of the same city or of the origins than the outbound. | `combine.combine_itineraries` |
| Origins | The airports a search starts from, in both modes; a round trip comes back to one of them. CLI `--origin`, browser field **Origins**, link `origin`; names per field: [ADR 0007](adr/0007-cli-option-names-are-the-one-field-vocabulary.md). In one request to Google, origins are the flight's departure airports: on a return leg those are the airports of the search's destinations. `leg_options.flight_airports` turns the search's sides (`trip_origins`, `trip_destinations`) into the flight's. | `origins`; per flight `fli_api.fetch_leg`, `leg_options.LegTransport`, `leg_options.flight_airports` |
| Outbound first | The browser result tab where the user picks an outbound flight first and then a compatible return ([behaviour](behaviour.md#results)). | `web_results.project_outbound_choices` |
| Region | A named set of destination airports: those on its continents (OurAirports codes), in its countries or within its `within_km` of home, searched as broad destinations. `europe` is the only built-in region, `config.EUROPE`; own regions with countries or `within_km` come from `config.toml` ([Configuration](behaviour.md#configuration)). [ADR 0008](adr/0008-airport-data-snapshot.md), [ADR 0016](adr/0016-destinations-are-the-union-of-regions-countries-and-airports.md). | `config.Region`, `destinations.in_region` |
| Request estimate | The number of provider requests a search will need, from the one planner; how the CLI and the browser count it: [architecture](architecture.md#request-estimate-and-cached-pairs). [ADR 0005](adr/0005-requests-are-the-scarce-resource.md). | `plan_batches`, `uncached_requests` |
| Run, revision | A run is one browser search job. Its snapshot carries status and progress and, once there is a result, the result payload with a revision that grows with each new result data (finish, deep-search merge). The browser ignores result data whose revision is not newer; deep-search actions update without a new revision ([flow](architecture.md#browser-search-with-polling), [ADR 0010](adr/0010-the-backend-sends-a-view-model-with-content-ids.md)). | `web._SearchRun`, `/api/searches/<id>`, `revision` |
| Separate tickets | Every result is two one-way tickets, priced and booked separately; a real round-trip fare is only a comparison (`--compare-roundtrip`). [ADR 0003](adr/0003-two-phase-search-for-separate-one-way-tickets.md). | |
| Shortlist | The candidates chosen for confirmation, capped per city by `--per-city` and overall by `--max-candidates`. The result is the best of the shortlist, not a proven optimum. | `candidates.select_candidates` |
| Single fetch | A request for one explicit destination airport alone. | `discover.SingleKey`, the "singles" of a plan |
| Round trip | The round-trip CLI command and browser mode **Round trip**. | `roundtrip` |
| One-way | The one-way CLI command, for onward and any other one-way flights; browser mode **One-way**. | `oneway` |
| Market | One Google Flights market, identified by the two-letter `gl` code (usually a country) and selected through `SearchSettings.country`. Distinct from the destination countries of a search. | `markets.csv`, `markets.Market` |
| Market comparison | An explicitly started browser job that prices one exact itinerary in every Google Flights market for the chosen adults and ranks the cheapest vendor/OTA total; the adult count: [Market comparison](behaviour.md#market-comparison). | `market_compare.py`, `booking_browser.py` |
| Vendor price | A bookable OTA or airline-direct price read from Google's booking page; the shopping price is the fallback when the browser lookup fails. | `fli_api.parse_booking_offers` |
| Thorough | The market-comparison option that always loads every eligible booking page a second time and merges both vendor lists. | `BookingBrowser(thorough=True)` |

## UI wording

The UI is English only, no translation layer ([ADR 0012](adr/0012-english-ui-with-errors-at-the-field.md)).

- **Formats**: en-GB through `web_assets/format.js` (day before month, 24-hour clock, British spelling); native date inputs keep the browser locale.
- **Error texts**: one English sentence, capital first letter and full stop, written once in the core and shown at the field in the browser and by the CLI.
- **Terms for new UI texts**: Origins, Destinations, Departure days, Return days, Outbound after/before, Return after, Arrive back before, Complete pairs, Outbound first, date pair, combination, Your combination, cheapest, Deep search, Confirm next n pairs, All days of this city, Fully searched, Price matrix, Departure airport, Destination city, Return flights, Compare markets, Market prices, Start comparison, Compare again, Cheapest market, current, Vendor, Google price, Adults, Thorough; matrix states Checked, Estimated, No flight, Excluded, Request failed; matrix views Destinations × outbound, Outbound × return.
- Not: "Matching return flights" (now "Return flights"), "weekend" as a browser mode.
