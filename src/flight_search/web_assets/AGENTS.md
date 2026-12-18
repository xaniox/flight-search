# Browser conventions

Rules for the browser code in this folder, in addition to the root
[AGENTS.md](../../../AGENTS.md) and its
[review policy](../../../docs/review-policy.md).

- No build step (ADR 0011): no `.vue` files, no Pinia, no router. Templates are
  strings marked `/* HTML */`. Logic two components share goes into a pure
  module tested with `node --test`.
- Keep native elements and ARIA roles of controls (`button[aria-pressed]`,
  `label`, combobox roles): the Playwright tests find controls by role and name.
- Selectable matrix cells are buttons in the normal tab order, with
  `aria-pressed` when selected; no roving tabindex, no native radios.
- What both `form/` and `results/` use lives in its own folder beside them
  (`picker/`) or at the top of `web_assets/`. Sibling folders do not import
  from each other (enforced by ESLint).
- Style controls through the app's classes (`outline`, `check`, `check-box`),
  not through container or element selectors such as `.price-matrix > button`.
- Every checkbox uses the app's own box (`label.check` with `.check-box`), not
  the native look.
- `--red` marks errors and `--amber` warnings; do not reuse one for the other.
- Layouts fit 390 px and 402 px wide phones without sideways page scrolling;
  360 px need not fit. Wide content such as a matrix scrolls inside itself.
