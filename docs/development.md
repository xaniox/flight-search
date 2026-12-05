# Development

How to set up and run the checks. The rules and the definition of done are in
[AGENTS.md](../AGENTS.md).

## Setup

```sh
uv sync
npm ci
uv run --group e2e playwright install --only-shell chromium webkit
```

WebKit needs system libraries; on a fresh Linux machine add `--with-deps` to
the Playwright install, as CI does (ADR 0001).

## Running a selection

Run the smallest selection that covers the change, then the full suites before
review:

```sh
uv run pytest -n 4 tests/test_oneway.py                      # a file
uv run pytest -n 4 tests/test_web_deep_search.py -k cancel   # names matching a term
node --test tests/js/store.test.js                           # one JS module
uv run --group e2e pytest -m e2e -n 4 tests/e2e/test_browser_oneway_matrix.py
```

Locally pytest and Playwright run with `-n 4`; CI runs the same commands
serially, in separate jobs.

## Fixing format failures

- Ruff: `uv run ruff format .`
- Prettier: `npm run format`
- Stylelint: `npx stylelint --fix "src/flight_search/web_assets/**/*.css"`.
  Specificity-order and duplicate-selector findings need the rule moved or
  merged by hand. Moving a rule must not change which style wins; check the
  page. Where no order keeps the cascade, disable the rule on that selector
  with a comment that gives the reason.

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
