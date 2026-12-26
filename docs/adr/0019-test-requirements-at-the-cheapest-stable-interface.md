# ADR 0019 · Test requirements at the cheapest stable interface that observes them

**Status:** Proposed

**Supersedes:** ADR 0001

## Context

Flight Search is a private tool (AGENTS.md, Goal and limits). Its tests serve
the developers and agents who change it: they show whether the code meets its
requirements, catch regressions and give fast feedback while editing. ADR 0001
put each test at the lowest layer that could observe it. Tests then often
followed internal functions, so a refactoring with unchanged behaviour meant
rewriting tests, and reviews argued about layers instead of requirements.

## Decision

- Test an important requirement at the cheapest stable interface that makes
  its effect observable. That can be a search with a fake transport, the CLI
  entry point or the Flask test client. Unit tests suit self-contained rules
  and important edge cases. Playwright checks chosen paths that need a real
  browser or the wiring between browser and server.
- Each boundary, the CLI, Flask and the wiring between browser and server,
  keeps one representative test even where a test of the search core already
  asserts the rule, because it shows that the input reaches the search core.
- A test shows which requirement it guards. Behind a stable interface it stays
  meaningful when the code is rebuilt with the same behaviour.
- A review finding that asks for another test names the requirement and the
  concrete regression path; a lower test level alone is no reason to move a
  test. A finding that removes, merges or renames a test needs no regression
  path; it names where each contract stays guarded.
- A rare case gets a test only if it would really hurt in use.
- Automated tests send no request to Google or a paid provider, download
  nothing and isolate their state, so each case runs alone and in parallel. They wait on events, not on time.
- pytest runs in parallel with pytest-xdist processes, because the provider
  fakes patch module state for the whole process (`tests/conftest.py`).
- Browser defects that only Safari shows run in WebKit inside the normal e2e
  suite and in CI. Node runs the browser-independent module tests and is a
  check tool only (ADR 0011).

Why: a requirement seen at a stable interface survives refactorings, and most
feedback comes without starting a browser.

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
