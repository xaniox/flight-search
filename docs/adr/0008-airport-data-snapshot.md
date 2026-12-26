# ADR 0008 · Airport data snapshot

**Status:** Accepted

## Context

Every search starts from a set of airports: regions, countries, a region's
radius, city grouping for open jaw, and display names. Google Flights
(through fli) can query only airports in fli's airport enum. The data ships
with the package, so neither a search nor a test downloads it. User view:
[Airport data](../behaviour.md#airport-data).

## Decision

- **Worldwide snapshot, regions at runtime.** A snapshot in the package
  holds scheduled-service, IATA-coded OurAirports airports worldwide
  that fli can query; the region `europe` is applied at runtime, because
  `--countries` and own regions need the world. A refresh command
  regenerates the snapshot; it is never downloaded at search time.
- **Curated metros and one distance rule, no exception lists.** A curated
  metro list groups multi-airport cities and fixes display names; outside a
  metro, airports sharing a country and city name within a fixed distance
  form one city. Both are reviewable data, where per-airport include or
  exclude lists in code grow silently.

## Considered options

- **Filter the snapshot to Europe at refresh time.** Was built and replaced:
  `--countries` and own regions outside Europe then find nothing.
- **Exception lists per airport.** Hide the rule behind single codes.
- **Download airport data at runtime.** Adds a download to a search and
  makes tests depend on a changing source.

## Consequences

- The snapshot goes stale; a refresh is a manual command and a commit, and
  it re-reads the queryable airports from fli.
- Enforced by `tests/integration/test_airport_data.py` (region) and
  `tests/unit/test_airports.py` (city groups).
