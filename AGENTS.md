# AGENTS.md

Rules for every change to flight-search, by humans or agents.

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

- Per request to Google: at most 10 of the search's destinations and 14
  airports, the search's origins and destinations together, on outbound and
  return legs alike. The search's origins are never split across requests:
  round trip takes at most 8 origins, one-way at most 10 (ADR 0018).
- Send as few requests to Google as possible; more get the tool throttled
  (ADR 0005).
- Tests are always offline; agents run no real search and no download. A
  maintainer runs the live check of an fli update (ADR 0018) and
  `refresh-airports` deliberately. Fakes: `use_provider` in
  `tests/fake_flights.py` feeds project `FlightOption`s to CLI and Flask; the
  browser suite uses the `app_url` and `flight_gates` fixtures of
  `tests/e2e/conftest.py`.
- A change of a default, of the output or of the number of requests is named
  in the pull request description.
- No backward compatibility for stored formats, links, saved forms, browser
  data or APIs unless a maintainer asks: replace, do not migrate. The
  exception is data the tool keeps as history, the cache database: its
  schema migrates in numbered steps, and a step never changes once it is on
  `main` (ADR 0017).
- `fli` is imported only in `src/flight_search/fli_api.py` (Ruff TID251). fli
  objects never leave it; it returns and raises project types only (ADR 0018).

## Conventions

- Code says `roundtrip`.
- User-visible text of CLI and browser is English, with the terms of
  `docs/glossary.md` (ADR 0012).
- Browser code has no build step (ADR 0011); its conventions are in
  [`src/flight_search/web_assets/AGENTS.md`](src/flight_search/web_assets/AGENTS.md).
- Keep the browser server's local-only boundary (loopback, trusted hosts,
  Origin check; ADR 0009).
- No per-project Ruff settings without a reason.
- Before adding a dependency, compare the realistic options against primary
  sources; record the choice in an ADR when it shapes the architecture.
- Agent working notes (brainstorming, plans, task briefs, reports, ledgers,
  review packages) are ephemeral: keep them out of the repository or under the
  git-ignored `.superpowers/`; never commit them. Their decisions belong in an
  ADR or in the documents of the table above, not in the notes.

## Tests

- ADR 0019 is the test strategy: test a requirement at the cheapest stable
  interface that makes its effect observable; unit tests for self-contained
  rules and important edge cases; Playwright where real browser behaviour or
  the browser-server wiring matters.
- A test shows which requirement it guards and stays meaningful when the code
  behind its interface is rebuilt with the same behaviour.
- Each test guards a contract no other test guards; merge near-identical tests
  into one parametrised test.
- Tests state the current contract, never where they came from. A changed
  contract gets its test rewritten, not a second test beside it.
- No tests that only check wording; formatting rules go into `node --test`
  module tests.
- Delete tests together with dead code; retarget a test whose contract lives on
  in other code.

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

Plain `uv run pytest` skips the browser tests (`addopts` in `pyproject.toml`).
When the change touches `src/`, `tests/e2e/` or a dependency file
(`pyproject.toml`, `uv.lock`, `package.json`, `package-lock.json`), also run
`uv run pytest -m e2e -n 4`.

Green checks are not all: a new contract has its test, a user-visible change
its README or `docs/behaviour.md` update, a new decision its ADR, and the pull
request description names every behaviour change.

## Git and pull requests

- Every pull request review, by a human or an agent, follows the
  [review policy](docs/review-policy.md).
- Conventional Commits (`feat:`, `fix:`, `refactor:`, `docs:` ...); branches
  `<type>/<topic>`. A pure formatting commit stands alone.
- Refactoring and feature in separate commits, refactoring first. A refactor
  may change small visible details; its message names them.
- A review fix is a `git commit --fixup` into the commit that caused it, or the
  last commit touching the same lines, then autosquash. Never a fix commit on
  top.
- Force-push only with `--force-with-lease`, only on your own branches.
- The maintainer lands with rebase and keeps the commits; no squash.
- The description follows `.github/pull_request_template.md` and names every
  behaviour change, defaults included. Procedures: `docs/development.md`.
