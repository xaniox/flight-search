# ADR 0006 · One search core for CLI and browser

**Status:** Accepted

## Context

Flight Search has two front ends, the CLI and the local browser app. Both
run the same round-trip and one-way searches, the browser additionally as
background jobs with progress, cancel and deep search (ADR 0009). The module
layout is in [docs/architecture.md](../architecture.md).

## Decision

1. **No argparse, rich or Flask in the core.** Only the adapters, CLI and
   browser server, parse input and print or serve, so both share one core.
2. **Preparing validates and plans, running executes.** Preparing needs only
   the airport catalogue and returns a plan with its estimate, so an estimate
   sends no request; running takes the cache, budget, cancel event and
   progress callback.
3. **Adapters own resources, job threads and progress; the core owns the
   thread pools of its fetches.** The core takes an injectable transport and
   airport loader, so tests run it offline.
4. **One-way is its own core** that shares fetch, cache and filters with the
   round trip instead of being a flag on it.

## Considered options

- **A deep core behind a provider port with its own error hierarchy.**
  Premature with two adapters; the providers share one request seam instead
  (ADR 0018).
- **A CLI monolith.** The browser would have had to drive the CLI or
  duplicate its planning.

## Consequences

The same query gets the same estimate, the same search and the same airports
in CLI and browser (ADR 0016). A new search option touches the core, both
adapters and the browser's field mapping (ADR 0007). The core cannot print,
so progress goes through a callback. Tests inject a fake transport instead
of patching `fli`.
