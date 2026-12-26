# ADR 0016 · Destinations are the union of regions, countries and airports

**Status:** Accepted

## Context

A search chooses its destinations from regions, countries and airports named
by code, on the command line, in the config file and in the browser. Round
trip once replaced and cut these by precedence rules while one-way and the
browser united them, so one config file selected different airports per
command. How the user chooses: [behaviour](../behaviour.md#destinations).

## Decision

1. **One choice, one selection, a union.** Every mode and surface turns its
   destination options into one choice of regions, countries and airports,
   and one selection function unites their airports, so one choice selects
   the same airports everywhere. `--dest` alone and `--add-dest` uniting stay
   as ADR 0004 decides.
2. **No default destination.** A search or airport listing without a region,
   a country or an airport is a usage error, so no costly search hides
   behind a missing option; the browser form opens without a destination.
3. **The command line replaces the file's selection as a whole.** Once it
   names a destination option, the file's destination keys are dropped
   (ADR 0007); otherwise they apply in every mode.
4. **A region is data:** the airports on its continents, in its countries,
   within its radius of home and the airports it names, which count as named
   (ADR 0004). `europe` is the only built-in region (ADR 0008); own regions
   come from the config file, so a weekend radius is an ordinary own region.
5. **Names fail where they are used, the file where it is read; codes fail
   where they can be fixed and warn where not.** An unknown region name or a
   malformed own region is a usage error. An unknown airport, country,
   continent or airline code, chosen or excluded, is an error at its field
   where the user can fix it in place, as in an interactive form; a link
   carries it into the form instead of dropping it unseen. On the command
   line and in the config file it warns on every run and the rest is
   searched, because a refresh of the snapshot or the catalogue can drop a
   code ([Form and link](../behaviour.md#form-and-link)).
6. **The browser has no preset.** The config fills the browser form like the
   command line (ADR 0007); an own region names the same airports.

## Considered options

- **Replace and intersect.** Each command needed its own precedence rules,
  and a region with countries could not be expressed.
- **A default region `europe`.** Hides a costly search behind a missing
  option.
- **The radius as a filter, or a built-in weekend region.** Makes every
  region depend on home, or adds a second built-in rule.
- **Unknown codes rejected when the file is read.** Stops every run after a
  refresh that drops a code.
- **Every unknown code an error in an interactive form.** A typo in an own
  region or exclude of the config file would block a form that cannot
  change it.

## Consequences

Some selections cost more requests than under replacing rules; ADR 0005
keeps the count visible before a search.
