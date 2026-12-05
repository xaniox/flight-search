# ADR 0007 · CLI option names are the one field vocabulary

**Status:** Proposed

## Context

A search is described in five places: the command line, the config file,
the shareable browser link, the form saved in `localStorage`, and the JSON
bodies of `POST /api/estimate` and `POST /api/searches` (plus the `defaults`
of `GET /api/catalogs`). Each extra naming scheme needs a codec, tests and a
migration story, and drifts when an option is added. Only the maintainers use
flight-search, so stored data from an older format has no users to protect.

## Decision

The CLI options are the one vocabulary, in two spellings: the config file
uses their argparse `dest` names, the browser their flag names. They differ
where a flag sets another `dest`: round trip's `--from` is `home_airports`
in the config file, one-way's required `--from` (`origins`) has no config
key, and the browser calls both `from`.

- **Config file.** Top-level keys of `$XDG_CONFIG_HOME/flight-search/config.toml`
  are argparse `dest` names; `settings_file.apply_defaults` sets them as
  parser defaults, so precedence is CLI > file > built-in default without
  merge code. Lists may be TOML lists or comma strings. An unknown key, a
  wrong type or a reserved region name raises `ConfigError`, which `cli.main`
  turns into `parser.error` (exit 2). Two tables are not options:
  `[home]` (`lat`, `lon` of the home coordinate) and
  `[regions.<name>]` (own regions); `settings_file.load` takes them out
  before the keys are checked. The file is read only for the commands
  it configures (`CONFIGURED_COMMANDS` in `cli.py`), so the top-level
  `--help`, `--version` and `refresh-airports` work with a broken file;
  the help of a configured command, such as `roundtrip --help`, reads the
  file and fails with it. There is no `--config`;
  tests isolate `XDG_CONFIG_HOME`.
- **Browser.** Link (`formLink`/`linkedForm` in `web_assets/store.js`, a
  query string with comma lists, empty fields left out), saved form (one
  `localStorage` key per mode, carrying `mode`), form model, JSON bodies and
  catalog defaults all use the same flag names in snake_case (`from`, `start`, `end`,
  `region`, `countries`, `dest`, `airlines`, ...); README
  [Local browser](../../README.md#local-browser) describes how an opened link
  fills the form. The web defaults come from
  parsing a synthetic `roundtrip` command (`_run_web` in `cli.py`).
- **One exception: `dest` in the browser.** The browser has no exclusive
  destination: its `dest` field adds single airports to the chosen regions
  and countries, like `--add-dest` of the CLI, and a configured `add_dest`
  fills it. The exclusive `--dest`/`dest` exists only in the CLI and the
  config file. The shorter name stays, because the browser has nothing that
  `add_` would set it apart from.
- **Core names stay.** The core keeps its own attribute names; `web.py`
  translates once at its boundary (`_CORE_NAME`: `from` → `home`,
  `airlines` → `airline_codes`). An unknown body field answers 400
  `Unknown search field: <name>.`
- **Reserved regions.** `europe` and `weekend` are built in
  (`BUILT_IN_REGIONS`); `configured` is the browser's name for the
  config file's destination (`CONFIGURED_REGION`). The config file cannot
  define regions with these names.
- **No migration.** An older format is replaced, not converted: a stored
  form without `mode` is not read (`readSaved` in `store.js`), old field
  names get the 400 above.

Why: one name per field means a new CLI option is configurable and
linkable without a second schema, and a link reads like the command line.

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

- Renaming a CLI option renames a config key, a link parameter and an API
  field at once; old links and saved forms stop working.
- `apply_defaults` reads the private `parser._actions`; an argparse change
  there breaks the config file.
- The browser inherits `roundtrip` semantics for its defaults.
- Result fields such as `query.origins` keep their names; only form, request
  body, saved form and link share the option names.
- A missing destination field in the API takes its default, while a missing
  link field is empty (`_DESTINATION_FIELDS` in `web.py`).
- Enforced by `tests/test_web_field_names.py` and `tests/test_settings_file.py`; user
  documentation in README [Configuration](../../README.md#configuration).
