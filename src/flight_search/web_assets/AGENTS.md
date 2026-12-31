# Browser conventions

Rules for the browser code in this folder, in addition to the root
[AGENTS.md](../../../AGENTS.md).

- Logic two components share goes into a pure module tested with
  `node --test` (ADR 0011).
- Keep native elements and ARIA roles of controls (`button[aria-pressed]`,
  `label`, combobox roles) and the names of groups and cards (city, dates): the
  Playwright tests find elements by role and name. A `data-testid` only marks
  what no name for a user fits, such as a price.
- Selectable matrix cells are buttons in the normal tab order, with
  `aria-pressed`; no roving tabindex, no native radios.
- `aria-pressed` and the check mark a flight the address names
  (`store.isChecked`); `aria-current` marks one the page only shows.
- Style controls through the app's classes (`outline`, `check`, `check-box`),
  not through container or element selectors such as `.price-matrix > button`.
- `--red` marks errors and `--amber` warnings; do not reuse one for the other.
- New views fit 390 and 402 px wide phones without sideways scrolling; wide
  content such as a matrix scrolls inside itself.
