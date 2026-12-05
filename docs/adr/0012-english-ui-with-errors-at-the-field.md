# ADR 0012 · English UI with errors at the field

**Status:** Proposed

## Context

The CLI, README and search core speak English. The browser form shows the
core's input errors and its own checks of the input. Both kinds of error
must appear next to the field they concern, in one style and one language,
without a second copy of the validation rules.

## Decision

- **English only, en-GB formats.** The web UI is English like the CLI; there
  is no translation layer. Dates and prices are formatted as en-GB in
  `web_assets/format.js`; `index.html` declares `lang="en"`.
- **The core names the field.** Input errors are `SearchInputError`
  (`search_setup.py`) with `field` set to the query attribute; `OnewayError`
  derives from it, so both modes raise one hierarchy (ADR 0006).
  `DateError`, `TimeWindowError` and the plain `ValueError`s of
  `web._parse_fields` are no `SearchInputError`; they carry `field` where
  their check knows it, and `web._input_error` reads it from any `ValueError`.
  `web._input_error` answers `{error, field}` and maps core names to form
  names via `_FORM_FIELD` (`home`/`origins` → `from`, `regions` →
  `destination`, one field for the destination picker).
- **The form validates itself.** The form uses `novalidate`
  (`form/search-form.js`); `form/field-errors.js` words each `ValidityState`
  flag in its own English text. Errors stand at their field, field-less
  errors below the form, runtime failures in the status line. A current
  browser finding takes precedence over the last server error: while any
  field is invalid in the browser, the server's answer is not shown
  (`fieldErrors`), as the server has not seen that value.
- **Core texts are the UI texts.** The browser shows the core's message
  unchanged.

Why: the core already knows which input broke a rule, so mapping by field
keeps the rule in one place. Browser bubbles use the system language and a
second error style. One language removes a translation layer for a
two-person user base.

## Considered options

- **German UI with a translation of core messages.** A translation layer and
  two texts per rule.
- **Browser validation bubbles (`validationMessage`).** System language and a
  second error style.
- **Map errors to fields by their text in the frontend, or by error type in
  `web.py`.** Breaks on rewording or repeats the rules.
- **en-US formats.** Rejected for day-first dates with month names.

## Consequences

- Rewording a core error changes the CLI output and the UI at once.
- A new input rule reachable from the browser must set `field`, or its
  error appears below the form.
- Native date inputs keep the browser's locale.
- New texts use British spelling and the terms of `docs/glossary.md`.
- Enforced by `tests/test_web_field_errors.py` and
  `tests/js/field-errors.test.js`.
