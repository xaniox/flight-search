# Browser conventions

Rules for the browser code in this folder, in addition to the root
[AGENTS.md](../../../AGENTS.md).

- Logic two components share goes into a pure module tested with
  `node --test` (ADR 0011).
- Keep native elements and ARIA roles of controls (`button[aria-pressed]`,
  `label`, combobox roles): the Playwright tests find controls by role and name.
- Selectable matrix cells are buttons in the normal tab order, with
  `aria-pressed` when selected; no roving tabindex, no native radios.
- Style controls through the app's classes (`outline`, `check`, `check-box`),
  not through container or element selectors such as `.price-matrix > button`.
- `--red` marks errors and `--amber` warnings; do not reuse one for the other.
- New views fit 390 and 402 px wide phones without sideways scrolling; wide
  content such as a matrix scrolls inside itself.
