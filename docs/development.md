# Development

How to set up and run the checks. The rules and the definition of done are in
[AGENTS.md](../AGENTS.md).

## Setup

```sh
uv sync
npm ci
uv run playwright install --only-shell chromium webkit
```

WebKit needs system libraries; on a fresh Linux machine add `--with-deps` to
the Playwright install, as CI does (ADR 0019). The browser app's market
comparison needs a **headful** Chrome/Chromium window; its setup, limits and
fallback are in [Market comparison](behaviour.md#market-comparison)
([ADR 0015](adr/0015-browser-ota-vendor-prices.md)).

## Running a selection

Run the smallest selection that covers the change, then the full suites before
review:

```sh
uv run pytest -n 4 tests/test_oneway.py                      # a file
uv run pytest -n 4 tests/test_web_deep_search.py -k cancel   # names matching a term
node --test tests/js/store.test.js                           # one JS module
uv run ty check src/flight_search/web.py                     # types of one file
uv run pytest -m e2e -n 4 tests/e2e/test_browser_oneway_matrix.py
```

Locally pytest and Playwright run with `-n 4`; CI runs the same commands
serially, in separate jobs.

Tests reach no provider: `use_provider` in `tests/fake_flights.py` feeds
project `FlightOption`s to CLI and Flask, and the browser suite uses the
`app_url` and `flight_gates` fixtures of `tests/e2e/conftest.py`. A
maintainer runs the live check of an fli update (ADR 0018) and
`refresh-airports` deliberately.

To look for untested branches and dead code, run coverage by hand; it is no
check and has no threshold:

```sh
uv run pytest -n 4 --cov=flight_search --cov-branch --cov-report=term-missing:skip-covered
node --test --experimental-test-coverage --test-coverage-exclude='tests/**' --test-coverage-exclude='**/vendor/**' tests/js
```

One job runs in CI only: on a pull request, `migrations` fails when a
schema step under `src/flight_search/sql/migrations/` that is on `main`
changed; add a new step instead.

## New releases

`uv lock` takes a release of a Python package only once it is a week old
(`exclude-newer` in `pyproject.toml`), so a broken or hijacked release has
time to be pulled. To take a younger release on purpose, add the package
to `exclude-newer-package` with the day after the release's upload, and
drop the entry once the release is a week old.

## Fixing format failures

- Ruff: `uv run ruff format .`
- Prettier: `npm run format`
- Stylelint: `npx stylelint --fix "src/flight_search/web_assets/**/*.css"`.
  Specificity-order and duplicate-selector findings need the rule moved or
  merged by hand. Moving a rule must not change which style wins; check the
  page. Where no order keeps the cascade, disable the rule on that selector
  with a comment that gives the reason.

## Fixing type errors

`uv run ty check --fix` applies the fixes ty offers. The project keeps no
baseline, so `--baseline` and `--add-ignore` stay unused (ADR 0014). Narrow
the value where the code relies on it: an `isinstance` check, an
`assert value is not None` that states the invariant, a shared test helper
such as `bounds()` in `tests/e2e/geometry.py`, or an annotation such as
`dict[str, Any]` for a JSON payload. A test that breaks a type on purpose
suppresses the one rule with its reason on the same line:
`# ty: ignore[<rule>]  # <reason>`.

## Review fixes

After `git commit --fixup=<sha>`, squash without an editor:
`GIT_SEQUENCE_EDITOR=: git rebase -i --autosquash <base>`.

## Stacked pull requests and formatting commits

A stacked pull request is rebased when its base changes. The hash of a pure
formatting commit goes into `.git-blame-ignore-revs`; update it when a rebase
changes that commit.

## Blame

Without the formatting commits:
`git blame --ignore-revs-file .git-blame-ignore-revs src/flight_search/cli.py`.
