# ADR 0011 · Browser modules without a build step

**Status:** Accepted

## Context

The browser app (`src/flight_search/web_assets/`) is served as static files
by Flask from the installed Python package (ADR 0009). It has forms, a
shared store, result views and keyboard-driven pickers. A build toolchain
would add a second package ecosystem to install, run and keep current, and
a build step before every release.

## Decision

- **Vendored Vue 3, no build.** Vue's ESM browser build, which contains the
  template compiler, is vendored unchanged as
  `web_assets/vendor/vue.esm-browser.prod.js` with its source and integrity
  record in `vendor/README.md`. Components are ES modules with string
  templates marked `/* HTML */` (for Prettier). There are no `.vue` files,
  no Pinia and no router.
- **One store.** `store.js` creates one reactive store; `main.js` provides
  it and components read it with `useStore()` (`provide`/`inject`).
- **Shared logic goes into pure modules.** Logic two components share lives
  in a DOM-free module, not in a shared Vue component: `view-model.js`,
  `matrix.js`, `picker/core.js`, `results/combinations.js`, tested with
  `node --test` (`tests/js/`, `npm run test:js`).
- **One picker.** Every choice of airports, destinations and airlines uses
  one ARIA combobox (`picker/picker-field.js`) around the pure state core
  `picker/core.js`. The filters of the price matrix use the same component
  in single-select mode (`single`, `results/price-matrix.js`), so all
  choices share one keyboard model and its module tests.
- **Node only as a check tool.** Node runs Prettier, ESLint and Stylelint
  (pinned exactly in `package.json` and `package-lock.json`, `npm run check`)
  and the module tests. It is never a runtime or build dependency.

Why: Flask serves the files as they are, so a Python install is the whole
deployment. Vue's string templates give components and reactivity without a
compiler step. Pure modules make keyboard and matrix logic testable in
milliseconds instead of through Playwright (ADR 0001).

## Considered options

- **Preact + HTM.** HTM templates were not wanted; Preact with `h()` makes
  tables verbose and shared state needs signals.
- **Structured vanilla JS.** Store and diff rendering would be hand-built.
- **Vite and single-file components.** A build and release step that
  produces the assets, with Node needed to build them; adopted only when a
  demonstrated benefit outweighs that.
- **Biome.** Does not format HTML inside template strings.
- **Deno fmt/lint.** A large runtime for two checks.
- **A UI library for the picker** (Vue-Select, Headless UI). Needs a build
  or a further dependency; the old `details/summary` popover separated
  search and chips and broke keyboard flow.

## Consequences

- No TypeScript, no template type checking; templates are strings checked
  only by tests.
- Updating Vue is a manual vendoring step following `vendor/README.md`.
- Developers need Node (`engines` in `package.json`) for checks and module
  tests, not for running the app.
- CI job `web-assets` in `.github/workflows/ci.yml` runs `npm run check`
  and `npm run test:js`.
