# ADR 0001 · Test each contract at the lowest suitable layer

**Status:** Accepted

## Context

Flight Search has a Python search core, CLI and Flask adapters, and a
browser application. Local test feedback matters because developers and
agents run tests repeatedly while editing. Starting Chromium and a local
server for rules that can run directly makes that feedback slower. Some
contracts need real browser behavior or the full browser-to-server path.

## Decision

Place each new test at the lowest layer that can observe the behavior it
asserts. Keep representative tests at the boundaries between layers.

| Contract | Test layer |
| --- | --- |
| Date and price rules, ranking, cache behavior, batching, and outbound request counts | Python with pytest. Use a transport recorder for the arguments and requests sent to the flight provider. |
| CLI parsing, defaults, output streams, and exit codes | Invoke the CLI entry point under pytest with deterministic inputs. Use representative golden outputs for public formats. |
| HTTP request and response shape, status codes, job state, and revisions | Use the Flask test client with a local transport fake. |
| Store transitions, sorting, and matrix data transforms independent of browser behavior | Import the production JavaScript modules directly. Use Node's built-in test runner for the browser-independent suite. |
| Browser input, focus, keyboard interaction, layout, and real storage | Use Playwright with the relevant component or page. |
| Browser-to-server wiring, including a real search and a cancellation | Use Playwright against the local Flask app with a fake flight provider. |

Keep external services offline in automated tests. Isolate mutable state
such as application data, browser contexts, configuration, and caches.
When testing concurrency, synchronize on explicit events or observable
requests and responses. Exercise timer behavior with a controlled clock.
Bound waits and include the last observed state in a timeout failure.
Release test gates and finish background jobs before restoring their fakes.

Use test names and comments to describe the behavior the test verifies.

Run focused tests during local development and the complete applicable
suites before PR review. Choose the worker count based on measured startup
and elapsed time. Each worker must isolate temporary data and ports. The run
must execute each selected case once and report failures.

Run pytest in parallel with pytest-xdist (in the `dev` group of
`pyproject.toml`): `-n 4` locally, serial in CI. xdist runs its workers
as separate processes, which the tests need: the guard against live
provider calls and the provider fakes patch module state for the whole
process (`tests/conftest.py`), so tests must not run concurrently inside
one process, as a thread-based runner would do. `tests/conftest.py` gives each
worker its own Playwright output directory. Browser cases for defects that
only Safari shows run in WebKit inside the normal e2e suite and in CI, not
behind a deselected marker. Node is a check tool only (ADR 0011) and only the
version in `package.json` `engines` is supported. Do not write Playwright
tests that only check wording, and consolidate tests that cover the same
contract.

## Considered options

- **Run all frontend tests in Playwright.** One runner simplifies
  invocation. Direct module assertions then also pay for browser and
  server startup.
- **Test every case through the full application.** This exercises more
  wiring on each run and makes individual failures slower to reproduce
  and diagnose. Representative integration cases cover that wiring.
- **Use a shared application across tests to reduce setup.** Shared runs
  and background jobs can outlive a case and affect the next one.
  Per-test isolation keeps failures reproducible and supports parallel
  processes.
- **Two fixed pytest processes instead of xdist.** Each new test would need
  to be assigned to a process by hand.
- **WebKit cases skipped when WebKit is missing, or behind a marker the
  default run deselects.** Safari-only defects would go unchecked.
- **Support Node 20 to 24.** More versions to test for tools that never run
  in production.

## Consequences

The JavaScript module suite adds a local test entry point and belongs in
the full verification workflow. Browser-dependent contracts still require
Chromium, and the WebKit cases WebKit. Event-driven tests need explicit
cleanup, including on failure.
Performance work can change test placement while preserving coverage of
the behavior and the relevant integration boundaries.
CI installs WebKit with its system libraries (`playwright install
--with-deps`), and every worker must keep temporary files, ports and
Playwright artefacts apart.
