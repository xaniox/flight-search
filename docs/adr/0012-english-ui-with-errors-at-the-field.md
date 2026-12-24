# ADR 0012 · English UI with errors at the field

**Status:** Accepted

## Context

The CLI, README and search core speak English. The browser form shows the
core's input errors and its own checks of the input. Both kinds of error
must appear next to the field they concern, in one style and one language,
without a second copy of the validation rules.

## Decision

- **English only, en-GB formats.** The web UI is English like the CLI, with
  no translation layer for a two-person user base. Dates and prices are
  formatted as en-GB, for day-first dates with month names.
- **The core names the field.** An input error of either mode carries the
  query field it concerns where its check knows it; the browser server
  answers with the error and the form field it maps to. The core knows which
  input broke a rule, so the rule stays in one place.
- **The form validates itself.** It words each failed check in its own
  English text at its field, not in the browser's validation bubbles.
  Field-less errors stand below the form, runtime failures in the status
  line. While any field is invalid, the server's last error is not shown, as
  the server has not seen that value.
- **Core texts are the UI texts.** The browser shows the core's message
  unchanged.

## Considered options

- **German UI with a translation of core messages.** A translation layer and
  two texts per rule.
- **Browser validation bubbles.** System language and a second error style.
- **Map errors to fields by their text in the frontend, or by error type in
  the browser server.** Breaks on rewording or repeats the rules.

## Consequences

- Rewording a core error changes the CLI output and the UI at once.
- A new input rule reachable from the browser must name its field, or its
  error appears below the form.
- New texts use British spelling and the terms of `docs/glossary.md`.
- Enforced by `tests/integration/test_form_input.py` and
  `tests/js/field-errors.test.js`.
