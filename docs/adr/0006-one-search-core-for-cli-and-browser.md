# ADR 0006 · One search core for CLI and browser

**Status:** Proposed

## Context

Flight Search has two front ends: the CLI (`cli.py`, argparse and rich)
and the local browser app (`web.py`, Flask and Waitress). Both run the same
round-trip and one-way searches, the browser additionally as background
jobs with progress, cancel and deep search (ADR 0009). Tests should reach
each contract at the lowest layer (ADR 0001). The module layout is in
`docs/architecture.md`.

## Decision

1. **No argparse, rich or Flask in the core.** Only `cli.py` and `web.py`
   parse input formats and print or serve.
2. **`prepare_*` validates and plans, `run_*` executes.**
   `roundtrip.prepare_roundtrip` and `oneway.prepare_oneway` need no
   cache, budget or request, only the airport catalogue (through
   `airport_loader`), and return a plan with its estimate; `search.run_search` and
   `oneway.run_oneway` take the cache, budget, cancel event and progress
   callback.
3. **Adapters own resources, job threads and progress.** They create the
   cache and budget, own the browser's job threads and registry and report
   progress. The core owns the thread pools of its fetches. The core takes an
   injectable `transport` (`leg_options.LegTransport`) and
   `airport_loader`, so tests run it offline.
4. **One-way is its own core** (`oneway.py`) that shares fetch, cache and
   filters (`leg_options.py`, `discover.py`, `combine.py`) with the round
   trip instead of being a flag on it.
5. **Input errors share one base.** `search_setup.SearchInputError`
   carries `field` (the form field it concerns, or none) and `warnings`;
   `RoundtripError`, `OnewayError` and `AirlineError` derive from it
   (ADR 0012). The catch sites differ: the CLI catches `SearchInputError`
   for round trip but `OnewayError` for one-way, and `web.py` catches
   `ValueError`, the base of `SearchInputError`. A new one-way input error
   must therefore derive from `OnewayError`.

## Considered options

- **A deep core behind a provider port with its own error hierarchy.**
  Premature with one provider and two adapters; ADR 0002 keeps the provider
  swappable in one module instead.
- **A CLI monolith.** The state before the split; the browser would have
  had to drive the CLI or duplicate its planning.

## Consequences

CLI and browser share one planner, so their estimates and results agree.
A new search option touches the core, both adapters and the field mapping
in `web.py` (ADR 0007). The core cannot print, so every progress message
goes through a callback. Tests inject a fake transport instead of patching
`fli`.
