# ADR 0019 · Test requirements at the cheapest stable interface that observes them

**Status:** Accepted

**Supersedes:** ADR 0001

## Context

Flight Search is a private tool (AGENTS.md, Goal and limits). Its tests serve
the developers and agents who change it: they show whether the code meets its
requirements, catch regressions and give fast feedback while editing. ADR 0001
put each test at the lowest layer that could observe it. Tests then often
followed internal functions, so a refactoring with unchanged behaviour meant
rewriting tests, and reviews argued about layers instead of requirements.

## Decision

- The default is an integration test: it enters at the cheapest stable
  interface that makes the effect of a requirement observable, which is a
  search with a fake transport, the CLI entry point or the Flask test client.
  A few tests over a whole path are worth more than many small ones.
- A unit test is the exception. It needs a self-contained rule with many cases,
  such as dates or time windows, or an edge case that would really hurt and
  that no integration test can reach at a reasonable cost, such as a second
  purchase. A rule an integration test already shows gets no unit test.
- Playwright checks chosen paths that need a real browser, in WebKit where only
  Safari shows the defect. Node runs the browser-independent modules and is a
  check tool only (ADR 0011).
- The folders under `tests/` show the level: `integration/`, `unit/`, `e2e/`
  (Playwright), `js/` (Node), `project/` (checks of the repository itself) and
  `support/` (shared fakes and helpers, no tests).
- Each boundary, the CLI, Flask and the wiring between browser and server,
  keeps one representative test that its input reaches the search core.
- A test shows which requirement it guards and stays meaningful when the code
  behind its interface is rebuilt with the same behaviour.
- A review finding that asks for another test names the requirement and the
  concrete regression path; a lower test level alone is no reason to move a
  test. A finding that removes, merges or renames a test needs no regression
  path; it names where each contract stays guarded.
- A rare case gets a test only if it would really hurt in use.
- Automated tests send no request to Google or a paid provider, download
  nothing, isolate their state and wait on events, not on time.
- pytest runs in parallel with pytest-xdist processes, because the provider
  fakes patch module state for the whole process (`tests/conftest.py`).

Why: a requirement seen at a stable interface survives refactorings.

## Considered options

- **Lowest layer that observes the behaviour (ADR 0001).** Tests couple to
  internal functions and break on refactorings that keep the behaviour.
- **Every requirement through the full browser application.** Slow feedback
  and failures that are hard to localise.
- **A test for every rare case.** Upkeep without benefit for private use.
- **Threads instead of processes for parallel runs.** The process-wide fakes
  would leak between tests.

## Consequences

The commands and worker counts are in AGENTS.md, Definition of done.
