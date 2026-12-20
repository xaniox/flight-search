# ADR 0011 · Browser modules without a build step

**Status:** Accepted

## Context

The browser app is served as static files by Flask from the installed Python
package (ADR 0009). It has forms, a shared store, result views and
keyboard-driven pickers. A build toolchain would add a second package
ecosystem to install, run and keep current, and a build step before every
release.

## Decision

- **Vendored Vue 3, no build.** Vue's ESM browser build, which contains the
  template compiler, is vendored unchanged with a record of its source and
  integrity. Components are ES modules with string templates; there are no
  `.vue` files, no Pinia and no router. Flask serves the files as they are,
  so a Python install is the whole deployment.
- **One store.** The app creates one reactive store and provides it to the
  components.
- **Shared logic goes into pure modules.** Logic two components share lives
  in a DOM-free module, not a shared component, and is tested with
  `node --test` in milliseconds instead of through Playwright (ADR 0019).
- **One picker.** Every choice of airports, destinations and airlines, and
  the price-matrix filters in single-select mode, use one ARIA combobox
  around a pure state core, so all choices share one keyboard model.
- **Node only as a check tool.** Node runs Prettier, ESLint, Stylelint and
  the module tests; it is never a runtime or build dependency.

## Considered options

- **Preact + HTM.** HTM templates were not wanted; Preact with `h()` makes
  tables verbose and shared state needs signals.
- **Structured vanilla JS.** Store and diff rendering would be hand-built.
- **Vite and single-file components.** A build and release step, with Node
  needed to build the assets.
- **Biome.** Does not format HTML inside template strings.
- **A UI library for the picker** (Vue-Select, Headless UI). Needs a build
  or a further dependency.

## Consequences

- No TypeScript and no template type checking; templates are strings
  checked only by tests.
- Updating Vue is a manual vendoring step following
  `web_assets/vendor/README.md`.
- CI runs `npm run check` and `npm run test:js`.
