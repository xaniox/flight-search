# ADR 0016 · Destinations are the union of regions, countries and airports

**Status:** Accepted

## Context

A search chooses its destinations from regions, countries and airports
named by code, on the command line, in the config file and in the browser.
Round trip and `airports` used to replace and cut these by precedence
rules while one-way and the browser united them, so one config file
selected different airports per command, and a command without a
destination searched all of `europe`. How the user chooses is in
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
   are never united (ADR 0007); a file `dest` beside another selection of
   the file is a conflict. The file's destination keys apply in every mode
   ([Configuration](../behaviour.md#configuration)).
4. **A region is data.** A region is the airports on its continents, in its
   countries, within its `within_km` of home and the `airports` it names,
   which count as named like `--add-dest` (ADR 0004). `europe` is the only
   built-in region (ADR 0008); own regions come from the config file.
5. **Names fail where they are used, the file where it is read; codes
   fail where they can be fixed and warn where not.** An unknown region name or a malformed own
   region is a usage error. An airport, country or continent code the
   snapshot does not know, chosen or excluded, or an airline code the
   provider's catalogue does not know, is an error at its field
   where the user can fix the input in place, as in an interactive form;
   input carried into such a form, as by a link, keeps the code, so it
   fails there instead of dropping unseen. Where they cannot, on the
   command line and in the config file with its
   regions and excludes, it warns on every run and the rest is searched,
   because a refresh of the snapshot or the catalogue can drop a code
   ([Destinations](../behaviour.md#destinations),
   [Airline filter](../behaviour.md#airline-filter),
   [Form and link](../behaviour.md#form-and-link)).
6. **The browser has no preset.** The config fills the browser form like
   the command line (ADR 0007).

Why: one rule for every surface is easier to predict than replacement
rules that differ per command, and a radius as a region makes `weekend` an
ordinary own region instead of a special case.

## Considered options

- **Replace and intersect.** Each command needed its own precedence rules,
  and a region with countries could not be expressed.
- **A default region `europe`.** Hides a costly search behind a missing
  option; a lone `--add-dest` searched Europe too.
- **The radius as a filter, or `weekend` built in.** Makes every region
  depend on home, or adds a second built-in rule; `[regions.weekend]
  within_km = 1200` selects the same airports for a home in Europe.
- **Unknown codes rejected when the file is read.** Stops every run after
  a refresh that drops a code, and leaves the command line and the browser
  to a second rule.
- **Every unknown code an error in an interactive form.** A typo in an own
  region or an exclude of the config file would block the form, which
  cannot change it.
- **A browser preset for the config's `dest`.** A fourth form of a choice
  with its own rules and a reserved region name; an own region names the
  same airports.

## Consequences

- Some selections cost more requests than under the replacing rules (a
  region with countries), others fewer (a lone `--add-dest`, no
  destination); ADR 0005 keeps their count visible before a search.
- CLI `oneway` searches the file's destination when the command line names
  none, instead of stopping with a usage error.
