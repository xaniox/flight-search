# ADR 0014 · Types checked with ty

**Status:** Accepted

## Context

The code and the tests carry type hints, but nothing checked them: a
missing `None` check or a wrong argument showed only at run time. Python
already runs through uv and is linted by Ruff.

## Decision

- **ty with its default rules**, pinned exactly in the dev group;
  `uv run ty check` is part of the definition of done (`AGENTS.md`) and of
  CI.
- **No baseline.** The whole tree passes; how to fix a report is in
  [docs/development.md](../development.md#fixing-type-errors).
- **The browser tests are checked too**, so the e2e group is a default group
  of uv; the browser tests stay opt-in through their marker.

Why: ty comes from the makers of uv and Ruff and needs no configuration
here; a run over the whole tree takes well under a second.

## Considered options

- **pyright.** Mature, but installs a Node runtime of its own; the fallback
  if ty reports too many false alarms.
- **mypy.** Slower, and its coverage of this tree would need settings the
  project has to keep.

## Consequences

- New code is checked from its first commit.
- Every `uv sync` installs the Python package of Playwright.
