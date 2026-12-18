# ADR 0007 · CLI option names are the one field vocabulary

**Status:** Accepted

## Context

A search is described in five places: the command line, the config file,
the shareable browser link, the form saved in `localStorage`, and the JSON
bodies the browser sends (plus the defaults the server hands the form).
Each extra naming scheme needs a codec, tests and a migration story, and
drifts when an option is added. Only the maintainers use flight-search, so
stored data from an older format has no users to protect.

## Decision

The CLI options are the one vocabulary, in two spellings: the config file
uses their argparse `dest` names, the browser their flag names. They differ
where a flag sets another `dest`: round trip's `--origin` is `home_airports`
in the config file, one-way's required `--origin` (`origins`) has no config
key, and the browser calls both `origin`. The search mode is the one name
outside the options: `mode` in link and saved form, `type` in the request
body.

- **Config file.** Its top-level keys are argparse `dest` names, set as
  parser defaults, so precedence is CLI > file > built-in default without
  merge code. The destination options are the one exception: a destination
  option on the command line drops the file's `region`, `countries`, `dest`
  and `add_dest` together, so the two selections are never united
  (ADR 0016). An unknown key, a wrong type or a reserved region name is an
  error. Two tables are not options: `[home]` (the home coordinate) and
  `[regions.<name>]` (own regions). A paid provider's table holds its
  secret key and the defaults of its options: `--<provider>-<name>` is
  `[<provider>] <name>`, never a top-level key. There is no `--config`;
  tests isolate `XDG_CONFIG_HOME`.
- **Browser.** Link, saved form, form model, JSON bodies and form defaults
  all use the same flag names in snake_case (`origin`, `start`, `end`,
  `region`, `countries`, `dest`, `airlines`, ...);
  [behaviour](../behaviour.md#form-and-link) describes how an opened link
  fills the form. The web defaults come from parsing a synthetic
  `roundtrip` command and reach the form as its plain fields.
- **One exception: `dest` in the browser.** The browser has no exclusive
  destination: its `dest` field adds single airports to the chosen regions
  and countries, like `--add-dest` of the CLI, and a configured `add_dest`
  fills it, as does a configured `dest`. The exclusive `--dest`/`dest` exists only in the CLI and the
  config file. The shorter name stays, because the browser has nothing that
  `add_` would set it apart from.
- **Core and output names.** The core calls the airports a search starts
  from `origins` and all its resolved targets `destinations`, the same in
  both modes; one request to Google names its own ends as the flight goes
  ([glossary](../glossary.md#terms)). The core's other attributes keep their
  own names. `web.py` translates once at its boundary (`origin` to
  `origins`), `cli.py` once from round trip's `home_airports`; an unknown
  body field is rejected. Output fields, in the JSON output and in the
  result data of the browser, use the core's names, the same name with the
  same meaning in both modes (`query.origins`). An output field that echoes
  an option the core has no shared name for keeps a name of its own that
  does not clash with the core's: `query.dest` holds the `--dest` codes,
  because `destinations` means every resolved target.
- **Reserved regions.** Only `europe` is built in (ADR 0016); the config
  file cannot define a region with this name.
- **No migration.** An older format is replaced, not converted: a stored
  form without `mode` is not read, a link parameter the form does not know
  is ignored, an old body field name is rejected.

Why: one name per field means config file and links need no second
schema, and a link reads like the command line.

## Considered options

- **Own config schema, profiles, `--config` option.** A second schema to keep
  in sync with argparse; profiles were not needed; `XDG_CONFIG_HOME` already
  lets tests and users pick a file.
- **Form-oriented names with repeated parameters in the link.** Unreadable
  links and a third vocabulary next to CLI and core.
- **JSON or Base64 in the URL hash.** Not readable or editable by hand.
- **Separate API names with a codec in the store.** Was built and removed:
  two vocabularies for the same form.
- **Convert old stored forms and links.** Code for data only the maintainers
  hold; rejected.

## Consequences

- The names are shared by convention, not generated: the browser lists its
  fields in `web_assets/store.js` and `web.py` parses them separately, so
  renaming a CLI option means renaming its link parameter and API field by
  hand, and its config key when its `dest` changes; old links and saved
  forms then stop working.
- The config defaults read argparse's private `parser._actions`; an
  argparse change there breaks the config file.
- The browser inherits `roundtrip` semantics for its defaults.
- Enforced for input names by `tests/test_web_field_names.py`, for output
  names by `test_both_modes_write_the_shared_query_keys_alike` in
  `tests/test_oneway_cli.py` and the JSON goldens of
  `tests/test_cli_golden.py`; user documentation in
  [Configuration](../behaviour.md#configuration) and
  [JSON output](../behaviour.md#json-output).
