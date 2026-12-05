# ADR 0013 · Time zones from airportsdata

**Status:** Accepted

## Context

Google Flights returns departure and arrival as local times without a time
zone. The browser shows the stay at the destination,
which needs local times turned into instants across time zones and DST
switches. The airport snapshot ([ADR 0008](0008-airport-data-snapshot.md))
carries coordinates but no time zone. Tests and the first start must work
offline.

## Decision

- **Look the zone up in `airportsdata`.** `airport_timezones.airport_timezone`
  finds the airport by IATA code, or by ICAO code for the few codes
  `airportsdata` lacks or maps to another airport. It accepts the record
  only within 60 km of the snapshot coordinate and builds a
  `zoneinfo.ZoneInfo`; `tzdata` supplies the database where the operating
  system has none.
- **Compute in UTC, never guess.** Stays are computed in UTC. A time with an
  offset is taken as it is; a local time without one that is ambiguous,
  falls into a DST gap or has an unverified zone gives an unknown stay.

Why: an airport table with a plausibility check is small, offline and
sufficient; an unknown stay is honest where a guessed one would mislead.

## Considered options

- **timezonefinder with boundary polygons.** A larger dependency for a
  lookup that an airport table with a plausibility check already answers.
- **Store the zone in the airport snapshot.** OurAirports has no time zone
  column; the refresh would need the same lookup and a second data source
  in the package.

## Consequences

- `airportsdata` and `tzdata` are runtime dependencies.
- Stays are DST correct; some airports show no stay.
- Enforced by `tests/test_airport_timezones.py`.
