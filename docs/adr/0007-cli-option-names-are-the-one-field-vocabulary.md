# ADR 0007 · CLI option names are the one field vocabulary

**Status:** Accepted

## Context

A search is described on the command line, in the config file, in the
shareable browser link, in the form saved in the browser and in the JSON
bodies the browser sends. Each extra naming scheme needs a codec, tests and a
migration story, and drifts when an option is added. Only the maintainers use
flight-search, so old stored data has no users to protect.

## Decision

- **The CLI options are the one vocabulary, in two spellings.** The config
  file uses their argparse `dest` names; the browser's link, saved form, JSON
  bodies and form defaults use their flag names in snake_case. So no second
  schema is needed, and a link reads like the command line.
- **Config keys are parser defaults**, so precedence is command line, then
  file, then built-in default without merge code; the browser's form
  defaults come from the `roundtrip` parser the same way. Once the command
  line names a destination option, the file's destination keys are dropped
  together (ADR 0016). A key that is no option is an error, except a few data tables
  such as the home coordinate, own regions and a paid provider's key with
  its option defaults ([Configuration](../behaviour.md#configuration)).
- **Links carry the travel settings.** A link that omits `adults`,
  `max_stops` or `cabin` uses the CLI's built-in defaults, independently of
  the receiver's configuration.
- **The browser's `dest` adds like `--add-dest`.** The browser has no
  replacing destination, so the shorter name sets nothing apart.
- **The core keeps its own names, translated once at each adapter:**
  `origins` and `destinations` in both modes
  ([glossary](../glossary.md#terms)). An unknown body field is rejected.
- **No migration.** An older stored form, link or body field is replaced,
  not converted: it is not read or is rejected.

## Considered options

- **Own config schema, profiles, `--config` option.** A second schema to
  keep in sync with argparse; `XDG_CONFIG_HOME` already picks a file.
- **Form-oriented names with repeated link parameters.** Unreadable links
  and a third vocabulary.
- **JSON or Base64 in the URL hash.** Not readable or editable by hand.
- **Separate API names with a codec in the store.** Was built and removed:
  two vocabularies for one form.

## Consequences

- The names are shared by convention, not generated: renaming a CLI option
  means renaming its link parameter, API field and, when its `dest` changes,
  its config key by hand; old links and saved forms then stop working.
- The config defaults rely on argparse internals.
- Enforced for input names by `tests/integration/test_form_input.py`, for output
  names by the JSON goldens of `tests/integration/test_output.py`.
