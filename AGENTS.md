# AGENTS.md

## Goal and limits

flight-search finds flights for its users' own trips, from the command line or
from a browser on the same machine or in their private network. It is a private
tool, not a product run by a company.

The bar is private use: results you can trust, fast feedback and little upkeep.
A rare case gets a test only if it would really hurt in use.

The rules below hold for every change, by humans or agents.

## How we build

This section gives direction with its reasons. It is not a review criterion,
and "a deviation is a defect" does not apply to it.

- Form a domain rule or a derived value in one place and pass the result on;
  a second copy falls behind on the next change.
- Tests share their fakes and helpers, go through public interfaces, write only
  under `tmp_path` and take expected text from the constant that produces it,
  so a refactoring or a reworded message leaves them green.
- Parse input at the boundary into typed values, make domain dependencies
  required parameters and send output to Rich through an escaping function;
  ty then reports what a reviewer would otherwise have to find.

## Where knowledge lives

| Question | Document |
|---|---|
| What the tool does for its user | `README.md`, details in `docs/behaviour.md` |
| How it is built | `docs/architecture.md`, see [Where to change what](docs/architecture.md#where-to-change-what) |
| What a term means | `docs/glossary.md` |
| Why it is built this way | `docs/adr/` (list in `docs/adr/INDEX.md`) |
| Setup, test selections, fixing checks | `docs/development.md` |
| Pull request reviews, risk scores and merge gates | [`docs/review-policy.md`](docs/review-policy.md) |
| Rules, definition of done, git practice | this file |

- Precedence: this file, the ADRs, README with `docs/behaviour.md` and
  `docs/architecture.md`, the code. A nested `AGENTS.md`
  (`src/flight_search/web_assets/AGENTS.md`) adds rules for its folder. A
  deviation is a defect: fix the lower one, or change the higher one in the
  same pull request.
- Each fact has one place. Link it; do not restate it.
- A code comment explains the local why and cites an ADR (`ADR 0004`) or a
  section of a document above, never private notes, tickets or code history.
- A rule a tool can check reliably is checked by a tool, not only written down.
- A lasting architecture decision gets an ADR; how: `docs/adr/INDEX.md`.

## Hard constraints

- Google's search page answers at most 10 destinations and 14 airports per
  request, on outbound and return legs alike (measured; ADR 0018). The tool
  never splits a search's origins across requests, so round trip takes at
  most 8 origins and one-way at most 10.
- Send as few requests to Google as possible; more get the tool throttled
  (ADR 0005).
- Tests send no request to Google or a paid provider and download nothing;
  agents run no real search. Fakes: `docs/development.md`.
- The cache database is history: its schema migrates in numbered steps
  (ADR 0017). Everything else the tool stores or links, such as saved forms,
  browser data and APIs, is replaced without migration unless a maintainer
  asks.

## Conventions

- User-visible text of CLI and browser is English, with the terms of
  `docs/glossary.md` (ADR 0012).
- Browser code follows
  [`src/flight_search/web_assets/AGENTS.md`](src/flight_search/web_assets/AGENTS.md).
- Keep the browser server bound to loopback and enforce trusted hosts and the
  same-origin check (ADR 0009).
- Before adding a dependency, compare the realistic options against primary
  sources; record the choice in an ADR when it shapes the architecture.
  Network access or a new tool is no reason against a dev tool or check;
  weigh benefit against upkeep.
- Agent working notes (brainstorming, plans, task briefs, reports, ledgers,
  review packages) are ephemeral. Keep them outside the repository or in a
  Git-ignored directory and out of version control. Record lasting decisions
  in an ADR or in the relevant document listed above.

## Tests

- ADR 0019 is the test strategy: by default a few integration tests through
  the command line or the browser server with a fake provider; a unit test
  only for a self-contained rule with many cases or an edge case that would
  really hurt, with the reason in its docstring; Playwright where real browser
  behaviour or the browser-server wiring matters.
- A test shows which requirement it guards and stays meaningful when the code
  behind its interface is rebuilt with the same behaviour.
- One requirement, one test: merge near-identical tests into one parametrised
  test, rewrite a test whose requirement changed, and delete tests together
  with the code they test.
- Tests describe the current behaviour, not how it came about.

## Definition of done

Python runs only through `uv`; Node 26 serves only the checks. All pass:

```sh
uv lock --check
uv run pytest -n 4
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run actionlint
npm run check        # Prettier, ESLint, Stylelint
npm run test:js
```

`uv run pytest` skips the browser tests. When the change touches `src/`,
`tests/e2e/` or a dependency file (`pyproject.toml`, `uv.lock`,
`package.json`, `package-lock.json`), also run `uv run pytest -m e2e -n 4`.

A change that makes a statement in the docs false corrects or cuts it. New
behaviour needs no entry by default; add one only for what a user must know and
neither the screen nor `--help` shows.

## Git and pull requests

- Every pull request review, by a human or an agent, follows the
  [review policy](docs/review-policy.md).
- Conventional Commits (`feat:`, `fix:`, `refactor:`, `docs:` ...); branches
  `<type>/<topic>`.
- A review fix is a `git commit --fixup` into the commit that caused it, or the
  last commit touching the same lines, then autosquash. Never a fix commit on
  top.
- Force-push only with `--force-with-lease`, only on your own branches.
- The maintainer lands with rebase and keeps the commits; no squash.
- Cut commits so a reviewer can follow each one on its own, usually one topic
  each: a behaviour change, a refactoring, a check, a pass over the docs or the
  ADRs. Many files changed for one reason are usually one commit. This is a
  guide for a readable history, not a count; use judgement.
- The description follows `.github/pull_request_template.md`. Procedures:
  `docs/development.md`.
