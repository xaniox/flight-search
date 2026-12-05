# ADR 0008 · Airport data snapshot and time zones

**Status:** Proposed

## Context

Every search starts from a set of airports: regions, countries, the
`weekend` radius, city grouping for open jaw, and display names. Google
Flights (through fli) can query only airports in fli's airport enum. The
browser shows stay lengths at the destination, which need local times turned
into instants across time zones and DST switches. Tests and the first start
must work offline.

## Decision

- **Worldwide snapshot, region at runtime.** `src/flight_search/data/airports.csv`
  holds every scheduled-service, IATA-coded OurAirports airport of type
  large, medium or small worldwide that fli can query, one row per IATA
  code (`refresh.build_rows`); heliports and other types are left out. The default region is applied
  at runtime by `airports.in_default_region` (continent `EU`, North Africa,
  Turkey, the Caucasus, plus all of `GR`, `CY`, `ES`, `PT`; sets in
  `config.py`). `flight-search refresh-airports` regenerates the file; it is
  never downloaded at search time.
- **Curated metros, one distance rule, no exceptions.**
  `data/metros.toml` groups multi-airport cities and fixes display names.
  Outside a metro, airports sharing a city name form one city when they
  are connected by distances of at most `SAME_CITY_MAX_KM = 100` km
  (single linkage, `_split_far_apart`): two namesakes further apart still
  join when a third lies within 100 km of both.
  There are no per-airport include or exclude lists in code.
- **Time zones from airportsdata.** `airport_timezones.airport_timezone`
  looks the code up in `airportsdata` (by ICAO for the codes in
  `_ICAO_OVERRIDES`, which airportsdata lacks or maps to another airport),
  accepts the record only within 60 km of the snapshot coordinate, and
  builds a `zoneinfo.ZoneInfo` (`tzdata` supplies the database where the OS
  has none). Stays are computed in UTC (`arrival_utc`, `departure_utc`,
  `stay_minutes`); an ambiguous local time or an unverified zone gives an
  unknown stay, never a guessed one.

Why: `--countries` and named regions need the world, so filtering at refresh
time would lose airports; a runtime rule is one readable function. A fixed
distance rule and a curated metro list are reviewable data, where exception
lists grow silently. An airport table with checked exceptions is small and
sufficient for time zones.

## Considered options

- **Filter the snapshot to Europe at refresh time.** Was built and replaced:
  `--countries` and config regions outside Europe then find nothing.
- **Exception lists per airport** (include or drop single codes). Rejected:
  hides the rule; the default region is described by its visible content.
- **timezonefinder with boundary polygons.** A larger dependency for a
  lookup that an airport table with a plausibility check already answers.
- **Download airport data at runtime.** Breaks offline start and
  reproducible tests.

## Consequences

- The snapshot goes stale; a refresh is a manual command and a commit, and
  it writes into the package directory.
- An fli update can add or drop queryable airports; the refresh re-reads
  the list from fli's side.
- `airportsdata` and `tzdata` are runtime dependencies; stays are DST
  correct, and some airports show no stay.
- Enforced by `tests/test_airports.py`, `tests/test_region_airports.py`,
  `tests/test_refresh.py` and `tests/test_airport_timezones.py`. User-facing
  description: README [Airport data](../../README.md#airport-data).
