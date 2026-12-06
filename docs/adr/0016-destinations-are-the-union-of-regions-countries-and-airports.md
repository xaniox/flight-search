# ADR 0016 · Destinations are the union of regions, countries and airports

**Status:** Accepted

## Context

A search chooses its destinations from regions, countries and airports
named by code, on the command line, in the config file and in the browser.
Round trip and `airports` used to replace the default region `europe` by
countries and countries by codes, and cut countries by the radius of the
built-in region `weekend`; one-way and the browser united regions,
countries and airports. The same config file therefore selected different
airports per command, a lone `--add-dest` still searched all of Europe, and
a command without any destination searched `europe` (654 airports, 66
batches per date for the default origins). How the user chooses is in
[behaviour](../behaviour.md#destinations).

## Decision

1. **One choice, one selection, a union.** Every mode and surface turns its
   destination options into one choice of regions, countries and airports;
   one selection function selects the airports of every part and unites
   them. `--dest` standing alone and `--add-dest` uniting stay as ADR 0004
   decision 2 says.
2. **No default destination.** `roundtrip`, `oneway` and `airports` without
   a region, a country or an airport, also after empty lists are split, are
   a usage error; the browser form opens without a destination.
3. **The command line replaces the file's selection as a whole.** Once the
   command line names a destination option, the file's `region`,
   `countries`, `dest` and `add_dest` are dropped, so the two selections
   are never united (ADR 0007). A `dest` of the file together with another
   selection of the file is a conflict, as on the command line. The file's
   destination keys (`region`, `countries`, `dest`, `add_dest`, `exclude`,
   `exclude_countries`, `include_small`) apply wherever the destination
   options exist, so `oneway` reads the same file as `roundtrip`, `airports`
   and the browser.
4. **A region is data.** A region is the airports on its continents, in its
   countries and within its `within_km` of home (Karlsruhe without a
   `[home]`). `europe` is the only built-in region, a value of continents
   and countries (ADR 0008). Own regions in the config file take
   `countries` and `within_km`; `--region` takes a comma-separated list.
5. **Names are checked where they are used, the file where it is read.**
   An unknown region name is a usage error naming the known regions, and
   the file when the name came from there; the browser shows it at the
   destination field. Loading rejects an own region with an empty name, a
   comma or surrounding whitespace in its name, no countries and no
   `within_km`, or a `within_km` that is not a finite positive number.
6. **The browser has no preset.** The config's regions and countries are
   the form's region and country defaults, its `dest` and `add_dest` its
   airports (ADR 0007), so the browser and one-way take the same choice as
   the command line.

Why: one rule for every surface is easier to predict than replacement
rules that differ per command, and a radius as a region makes `weekend` an
ordinary own region instead of a special case.

## Considered options

- **Replace and intersect.** Countries replace the region, the radius cuts
  them; each command needed its own precedence rules, and a region with
  countries could not be expressed.
- **A default region `europe`.** Hides a costly search behind a missing
  option; a lone `--add-dest` searched Europe too.
- **The radius as a filter on the whole selection.** Makes every region
  depend on home; a radius region united with others says the same more
  plainly.
- **`weekend` built in as Europe within a radius.** A second built-in rule;
  the user writes `[regions.weekend] within_km = 1200` instead, which
  selects the same airports for a home in Europe.
- **`europe` as its own membership function.** A second form of a region
  beside the config regions.
- **One-way without the file's destination.** The same file then meant a
  destination in browser one-way and none in CLI `oneway`, for no reason.
- **A browser preset for the config's `dest` beside own regions.** A fourth
  form of a choice with its own selection rules, a reserved region name and
  a client that sent the destination only once it differed from the
  preset; an own region names the same airports.

## Consequences

- Some selections cost more requests than under the replacing rules (a
  region with countries), others fewer (a lone `--add-dest`, no
  destination); ADR 0005 keeps their count visible before a search.
- CLI `oneway` searches the file's destination when the command line names
  none, instead of stopping with a usage error.
- The JSON `query.regions` lists the chosen regions in their order, `null`
  without one.
- The union contract is enforced by `tests/test_destinations.py`.
