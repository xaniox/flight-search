# ADR 0006 · One search core for CLI and browser

**Status:** Accepted

## Context

Flight Search has two front ends: the CLI (`cli.py` with `render.py`,
argparse and rich) and the local browser app (`web.py`, Flask and
Waitress). Both run the same round-trip and one-way searches, the browser
additionally as background jobs with progress, cancel and deep search
(ADR 0009). Tests should reach each contract at the lowest layer
(ADR 0001). The module layout is in
[docs/architecture.md](../architecture.md).

## Decision

1. **No argparse, rich or Flask in the core.** Only the adapters parse
   input formats and print or serve: `cli.py` with its renderer
   `render.py`, and `web.py`.
2. **`prepare_*` validates and plans, `run_*` executes.**
   `roundtrip.prepare_roundtrip` and `oneway.prepare_oneway` need no
   cache, budget or request, only the airport catalogue, and return a plan
   with its estimate; `search.run_search` and `oneway.run_oneway` take the
   cache, budget, cancel event and progress callback.
3. **Adapters own resources, job threads and progress.** They create the
   cache and budget, own the browser's job threads and registry and report
   progress. The core owns the thread pools of its fetches. The core takes
   an injectable transport and airport loader, so tests run it offline.
4. **One-way is its own core** (`oneway.py`) that shares fetch, cache and
   filters (`leg_options.py`, `discover.py`, `combine.py`) with the round
   trip instead of being a flag on it.

## Considered options

- **A deep core behind a provider port with its own error hierarchy.**
  Premature with one provider and two adapters; ADR 0002 keeps the provider
  swappable in one module instead.
- **A CLI monolith.** The state before the split; the browser would have
  had to drive the CLI or duplicate its planning.

## Consequences

CLI and browser share one planner and one search, so the same query gets
the same estimate and the same search, and the same destination choice
selects the same airports in both adapters (ADR 0016). What the adapters add differs: the
CLI enforces a request budget and can add the round-trip fare comparison,
the browser only warns and adds deep search (ADR 0005). A new search
option touches the core, both adapters and the field mapping in `web.py`
(ADR 0007). The core cannot print, so every progress message goes through
a callback. Tests inject a fake transport instead of patching `fli`.
