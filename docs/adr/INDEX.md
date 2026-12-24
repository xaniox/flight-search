# Architecture decision records

- An ADR is needed for a decision that shapes structure or a cross-cutting
  concern, is expensive to reverse or had real alternatives. A detail needs a
  code comment.
- Copy [TEMPLATE.md](TEMPLATE.md) to `NNNN-<topic>.md` with the next free
  number and add its row to the table below.
- Status is `Proposed` while the ADR is drafted and `Accepted` once a
  maintainer accepts it, and `Superseded` once a newer ADR replaces it.
- An accepted ADR keeps its core decision. A change that leaves the core
  decision standing, such as a corrected consequence or a detail that changed
  with the code, is edited in place in the pull request that causes it and
  named in its description. A changed core decision gets a new ADR that
  supersedes the old one, both linked.
- One subject per ADR. No version numbers that go stale; point to the pin.

| Decision | Status |
| --- | --- |
| [ADR 0001 · Test each contract at the lowest suitable layer](0001-test-strategy.md) | Superseded |
| [ADR 0002 · Google Flights through a pinned fli, wrapped by fli_api](0002-google-flights-through-a-pinned-fli-wrapped-by-fli-api.md) | Superseded |
| [ADR 0003 · Two-phase search for separate one-way tickets](0003-two-phase-search-for-separate-one-way-tickets.md) | Accepted |
| [ADR 0004 · Broad destinations in batches, named airports alone](0004-broad-destinations-in-batches-named-airports-alone.md) | Accepted |
| [ADR 0005 · Requests are the scarce resource](0005-requests-are-the-scarce-resource.md) | Accepted |
| [ADR 0006 · One search core for CLI and browser](0006-one-search-core-for-cli-and-browser.md) | Accepted |
| [ADR 0007 · CLI option names are the one field vocabulary](0007-cli-option-names-are-the-one-field-vocabulary.md) | Accepted |
| [ADR 0008 · Airport data snapshot](0008-airport-data-snapshot.md) | Accepted |
| [ADR 0009 · Local browser app with server-side search jobs](0009-local-browser-app-with-server-side-search-jobs.md) | Accepted |
| [ADR 0010 · The backend sends a view model with content IDs](0010-the-backend-sends-a-view-model-with-content-ids.md) | Accepted |
| [ADR 0011 · Browser modules without a build step](0011-browser-modules-without-a-build-step.md) | Accepted |
| [ADR 0012 · English UI with errors at the field](0012-english-ui-with-errors-at-the-field.md) | Accepted |
| [ADR 0013 · Time zones from airportsdata](0013-time-zones-from-airportsdata.md) | Accepted |
| [ADR 0014 · Types checked with ty](0014-types-checked-with-ty.md) | Accepted |
| [ADR 0015 · Browser-based OTA vendor prices for one itinerary](0015-browser-ota-vendor-prices.md) | Proposed |
| [ADR 0016 · Destinations are the union of regions, countries and airports](0016-destinations-are-the-union-of-regions-countries-and-airports.md) | Accepted |
| [ADR 0017 · Provider answers are kept in SQLite as an append-only history](0017-provider-answers-kept-in-sqlite-as-an-append-only-history.md) | Proposed |
| [ADR 0018 · Flight data from a pinned fli, with paid fallbacks for empty single fetches](0018-flight-data-from-a-pinned-fli-with-paid-fallbacks-for-empty-single-fetches.md) | Proposed |
| [ADR 0019 · Test requirements at the cheapest stable interface that observes them](0019-test-requirements-at-the-cheapest-stable-interface.md) | Accepted |
