# ADR 0008 · Airport data snapshot

**Status:** Accepted

## Context

Every search starts from a set of airports: regions, countries, the
`weekend` radius, city grouping for open jaw, and display names. Google
Flights (through fli) can query only airports in fli's airport enum. Tests
and the first start must work offline.

## Decision

- **Worldwide snapshot, region at runtime.** `src/flight_search/data/airports.csv`
  holds every scheduled-service, IATA-coded OurAirports airport of type
  large, medium or small worldwide that fli can query, one row per IATA
  code; heliports and other types are left out. The region `europe` is
  applied at runtime: one `config.Region` of continents and countries,
  `config.EUROPE`, matched by `destinations.in_region`.
  `flight-search refresh-airports` regenerates the file; it is never
  downloaded at search time.
- **Curated metros, one distance rule, no exceptions.**
  `data/metros.toml` groups multi-airport cities and fixes display names.
  Outside a metro, airports sharing a country and city name form one city when they
  are connected by distances of at most 100 km (single linkage): two
  namesakes further apart still join when a third lies within 100 km of
  both. There are no per-airport include or exclude lists in code.

Why: `--countries` and named regions need the world, so filtering at refresh
time would lose airports; a region is one readable value. A fixed
distance rule and a curated metro list are reviewable data, where exception
lists grow silently.

## Considered options

- **Filter the snapshot to Europe at refresh time.** Was built and replaced:
  `--countries` and config regions outside Europe then find nothing.
- **Exception lists per airport** (include or drop single codes). Rejected:
  hides the rule; the default region is described by its visible content.
- **Download airport data at runtime.** Breaks offline start and
  reproducible tests.

## Consequences

- The snapshot goes stale; a refresh is a manual command and a commit, and
  it writes into the package directory.
- An fli update can add or drop queryable airports; the refresh re-reads
  the list from fli's side.
- Enforced by `tests/test_region_airports.py` (region) and
  `tests/test_airports.py` (city groups). User-facing description:
  [Airport data](../behaviour.md#airport-data). Time zones of the airports:
  [ADR 0013](0013-time-zones-from-airportsdata.md).
