import {
  cancelDeepSearch,
  cancelMarketCompare as cancelMarketCompareRequest,
  cancelRefresh as cancelRefreshRequest,
  cancelSearch,
  deepSearchChoices,
  estimateSearch,
  json,
  marketCompareEstimate,
  pollSearch,
  pollWhile,
  refreshRequests,
  startDeepSearch,
  startMarketCompare as startMarketCompareRequest,
  startRefresh as startRefreshRequest,
  startSearch,
} from './api.js';
import { cabinLabel, countLabel, weekdays } from './format.js';
import { ADULT_COUNTS } from './market-compare.js';
import { staleCities } from './refresh-marks.js';
import {
  cityGroups,
  datePairRows,
  hasResults,
  onewayRows,
  outboundRows,
  shownPerCity,
} from './view-model.js';
import { computed, inject, reactive } from './vendor/vue.esm-browser.prod.js';

// The search form of each mode, kept in localStorage under its own key as the
// query of its link (see formLink).
export const formKeys = {
  roundtrip: 'flight-search:roundtrip-search-input',
  oneway: 'flight-search:oneway-search-input',
};
// The weekdays as [code, label] and the time fields, in the order of the form.
export const dayOptions = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'].map(
  (code, index) => [code, weekdays[(index + 1) % 7]],
);
export const timeFields = [
  { name: 'depart_after', label: 'Outbound after' },
  { name: 'depart_before', label: 'Outbound before' },
  { name: 'return_depart_after', label: 'Return after' },
  { name: 'return_arrive_before', label: 'Arrive back before' },
];
export const dayValues = dayOptions.map(([code]) => code);
const timeNames = timeFields.map(({ name }) => name);
// The form, the request body, the defaults of /api/catalogs and the link share
// the names of the fields (ADR 0007). The destination is three lists, in the
// order of the link and of the destination picker.
const destinationFields = ['region', 'countries', 'dest'];
const pickerFields = ['origin', ...destinationFields, 'airlines'];
const travelFields = ['adults', 'max_stops', 'cabin'];
const textFields = ['start', 'end', 'min_nights', 'max_nights'];
const commonFields = [
  ...pickerFields,
  'start',
  'end',
  'depart_after',
  'depart_before',
  'allow_codeshare',
  ...travelFields,
];
export const roundtripOnly = new Set([
  'return_days',
  'min_nights',
  'max_nights',
  'return_depart_after',
  'return_arrive_before',
]);
// The fields in the order of the link.
const fieldOrder = [
  'origin',
  'start',
  'end',
  ...destinationFields,
  'airlines',
  'depart_days',
  'return_days',
  'min_nights',
  'max_nights',
  ...travelFields,
  ...timeNames,
];

export function emptyForm() {
  const form = { allow_codeshare: false };
  for (const name of fieldOrder) form[name] = [];
  for (const name of [...textFields, ...travelFields, ...timeNames])
    form[name] = '';
  return form;
}

const text = (value) => (value == null ? '' : String(value));

// A time as `HH:MM`, the only value a time field shows; `7` and `9:5` are
// completed, anything else that is no time of day is dropped.
function timeValue(raw) {
  const match = /^(\d{1,2})(?::(\d{1,2}))?$/.exec(raw?.trim() ?? '');
  if (!match || Number(match[1]) > 23 || Number(match[2] ?? 0) > 59) return '';
  return `${match[1].padStart(2, '0')}:${(match[2] ?? '00').padStart(2, '0')}`;
}

// Days in week order, from short codes or names like `Fri` or `friday`.
function days(values) {
  return dayValues.filter((day) =>
    values.some((value) => value.toLowerCase().slice(0, 3) === day),
  );
}

// The entries of the query stored for `mode`, or null. A stored form without
// its `mode`, such as one in the former format, is not read: old formats are
// replaced, not migrated (ADR 0007).
function readSaved(mode) {
  try {
    const linked = linkedForm(localStorage.getItem(formKeys[mode]) ?? '');
    return linked?.mode === mode ? linked.entries : null;
  } catch {
    return null;
  }
}

// The picker fields whose saved codes stay even when the catalogs do not
// know them, so the form names them as an error at their field (ADR 0016
// decision 5). They restore upper-cased, as server and CLI read them.
const keptUnknown = new Set(['origin', 'countries', 'dest', 'airlines']);

function restoredForm(mode, defaults, choices, saved, source) {
  const form = emptyForm();
  for (const name of pickerFields) {
    const offered = new Set(choices[name]);
    form[name] = saved
      ? keptUnknown.has(name)
        ? saved.getAll(name).map((value) => value.toUpperCase())
        : saved.getAll(name).filter((value) => offered.has(value))
      : [...defaults[name]];
  }
  // Omitted text and time fields are empty. Travel settings use the CLI defaults (ADR 0007).
  for (const name of textFields)
    form[name] = text(saved ? saved.get(name) : defaults[name]);
  for (const name of travelFields)
    form[name] = text(
      saved
        ? (saved.get(name) ?? defaults.linkSettings?.[name])
        : defaults[name],
    );
  for (const name of timeNames)
    form[name] = timeValue(saved ? saved.get(name) : defaults[name]);
  for (const name of ['depart_days', 'return_days'])
    form[name] = days(
      saved?.getAll(name) ??
        (name === 'depart_days' && mode === 'oneway'
          ? dayValues
          : defaults[name]),
    );
  form.allow_codeshare = saved
    ? saved.has('allow_codeshare')
    : Boolean(defaults.allow_codeshare);
  if (!saved && source) {
    for (const name of commonFields)
      form[name] = Array.isArray(source[name])
        ? [...source[name]]
        : source[name];
  }
  return form;
}

// Restore the current mode from the given entries, by default the saved form,
// and fill missing fields from defaults. Drop a region that the catalogs no
// longer offer. Without entries, the form of the other mode
// supplies shared fields and one-way defaults to all seven days.
export function restoreForm(
  store,
  defaults,
  choices,
  entries = readSaved(store.mode),
) {
  const mode = store.mode;
  let source = null;
  if (!entries) {
    const otherMode = mode === 'oneway' ? 'roundtrip' : 'oneway';
    source = store.forms[otherMode];
    if (!source) {
      const otherSaved = readSaved(otherMode);
      if (otherSaved)
        source = restoredForm(otherMode, defaults, choices, otherSaved);
    }
  }
  const form = restoredForm(mode, defaults, choices, entries, source);
  store.forms[mode] = form;
  return form;
}

// The saved form keeps the query of its link, `mode` included.
export function saveForm(store) {
  try {
    localStorage.setItem(
      formKeys[store.mode],
      formLink(store.forms[store.mode], store.mode).slice(1),
    );
  } catch {
    // The form remains usable when storage is blocked or full.
  }
  showLink(store);
}

// The saved form and the shareable link share one query (ADR 0007):
// `mode` and the fields under the names of the CLI
// options in snake_case and lists separated by commas. An absent travel
// setting uses the CLI default. An explicit blank stays invalid (ADR 0007).

// The query of `form` in `mode` as a link, `?mode=…&origin=…`. Commas and
// colons stay unescaped, so that the address reads like the CLI.
export function formLink(form, mode) {
  const params = [['mode', mode]];
  for (const name of fieldOrder) {
    if (mode === 'oneway' && roundtripOnly.has(name)) continue;
    const values = [form[name]].flat().filter((value) => value != null);
    if (travelFields.includes(name)) {
      if (values.length) params.push([name, values[0]]);
    } else {
      const field = values.map(String).filter(Boolean).join(',');
      if (field) params.push([name, field]);
    }
  }
  // Codeshares are `allow_codeshare=true` while allowed.
  if (form.allow_codeshare) params.push(['allow_codeshare', 'true']);
  const query = new URLSearchParams(params).toString();
  return `?${query.replaceAll('%2C', ',').replaceAll('%3A', ':')}`;
}

// The mode of a query and its fields as the entries of the form, or null
// without a valid mode. Parameters the form does not know stay unread. Each
// value is trimmed, as server and CLI trim each code.
export function linkedForm(search) {
  const params = new URLSearchParams(search);
  const mode = params.get('mode');
  if (!Object.hasOwn(formKeys, mode)) return null;
  const entries = new URLSearchParams();
  for (const name of fieldOrder) {
    if (travelFields.includes(name)) {
      const value = params.get(name);
      // Upper-cased, as server and CLI read them.
      if (value !== null) entries.set(name, value.trim().toUpperCase());
      continue;
    }
    const values = params.getAll(name).flatMap((list) => list.split(','));
    for (const value of values.map((value) => value.trim()))
      if (value) entries.append(name, value);
  }
  // Only `true` allows codeshares; any other value is off.
  if (params.get('allow_codeshare') === 'true')
    entries.append('allow_codeshare', 'on');
  return { mode, entries };
}

// Mirror the current form in the address without a new history entry.
// The entry keeps the tab for a reload.
// Safari refuses more than 100 calls in 10 s; a refused call is repeated with
// the form of then until the address holds it.
const LINK_RETRY_MS = 1000;
const linkRetries = new WeakMap();

function linkedFlight(dialog) {
  return (
    dialog?.flight ??
    (dialog?.kind === 'combination'
      ? [dialog.outbound, dialog.return].join(',')
      : dialog?.row)
  );
}

// The query of the address and the flight it names, if any.
function addressOf(store) {
  const form = store.forms[store.mode];
  if (!form) return null;
  const dialog = store.marketDialog;
  const comparisonForm = dialog?.submitted ?? form;
  const search =
    dialog?.standaloneQuery ??
    formLink(comparisonForm, dialog?.mode ?? store.mode);
  const selected = store.selectedFlight;
  const flight =
    linkedFlight(dialog) ??
    (selected?.search === search ? selected.flight : undefined);
  let query = search;
  if (flight && !dialog?.standaloneQuery) {
    query += `&flight=${encodeURIComponent(flight)}`;
    if (dialog) {
      query += '&compare=true';
      if (dialog.adults !== Number(comparisonForm.adults)) {
        query += `&compare_adults=${encodeURIComponent(dialog.adults)}`;
      }
    }
  }
  return { query, flight };
}

// Whether the address names `id`, a flight or a combination; exactly these
// have a check. A combination names both of its flights.
export function isChecked(store, id) {
  const flight = store.address?.flight;
  return flight === id || Boolean(flight?.split(',').includes(id));
}

function showLink(store) {
  // Without history, as in tests, there is no address to mirror.
  if (!store.forms[store.mode] || typeof history === 'undefined') return;
  try {
    const { query } = addressOf(store);
    history.replaceState({ tab: store.view.tab }, '', query);
  } catch {
    if (linkRetries.has(store)) return;
    const retry = () => {
      linkRetries.delete(store);
      showLink(store);
    };
    linkRetries.set(store, setTimeout(retry, LINK_RETRY_MS));
  }
}

// The destination picker shows the three destination lists as one list of
// `<field>:<code>` values, so that a region named like a country code stays
// apart from it.
export function destinationValue(name, code) {
  return `${name}:${code}`;
}

// The field order is the order of the chips by kind, and so decides which
// chip Backspace marks first.
export function destinationPick(form) {
  return destinationFields.flatMap((name) =>
    form[name].map((code) => destinationValue(name, code)),
  );
}

// The three destination lists of the values a destination picker chose.
export function pickedDestination(values) {
  const lists = Object.fromEntries(destinationFields.map((name) => [name, []]));
  for (const value of values) {
    const colon = value.indexOf(':');
    lists[value.slice(0, colon)]?.push(value.slice(colon + 1));
  }
  return lists;
}

// The body of search and estimate requests. The three destination lists
// always go along, so a cleared destination stays empty.
export function searchFields(form, mode = 'roundtrip') {
  const fields = {
    start: form.start,
    end: form.end,
    origin: [...form.origin],
    depart_days: [...form.depart_days],
    airlines: [...form.airlines],
    allow_codeshare: form.allow_codeshare,
  };
  if (mode === 'roundtrip') {
    fields.return_days = [...form.return_days];
    fields.min_nights = form.min_nights === '' ? null : Number(form.min_nights);
    fields.max_nights = form.max_nights === '' ? null : Number(form.max_nights);
  }
  for (const name of travelFields) fields[name] = form[name];
  for (const name of destinationFields) fields[name] = [...form[name]];
  for (const name of timeNames) {
    if (mode === 'roundtrip' || !roundtripOnly.has(name))
      fields[name] = form[name] || null;
  }
  return fields;
}

export function switchMode(store, mode, defaults, choices) {
  store.mode = mode;
  if (!store.forms[mode]) restoreForm(store, defaults, choices);
  showLink(store);
}

function defaultView() {
  return {
    sort: { key: 'price', ascending: true },
    tab: 'pairs',
    selectedOutbound: null,
    // The id of the return flight shown with the shown outbound flight.
    selectedReturn: null,
    // Open `n more` folds per panel, by city key.
    folds: { pairs: {}, outbound: {} },
    // The flight shown in a one-way city, or the shown combination and open
    // list of a round-trip date pair, by the id of its row.
    combinations: {},
    revealed: {},
    matrix: {
      origin: '',
      variant: 'overview',
      city: '',
      page: 0,
      showEmpty: false,
      showAll: false,
    },
  };
}

const hiddenStatus = { shown: false, progress: null };
const estimatesOnly = 'Only phase-1 estimates, see the price matrix.';

export function createStore() {
  const store = reactive({
    mode: 'roundtrip',
    forms: { oneway: null, roundtrip: null },
    runs: { oneway: null, roundtrip: null },
    // The last request count, kept while the next one is pending.
    estimate: null,
    estimatePending: false,
    // While pending: whether the shown count answered another mode or
    // destination, so that its warnings may concern codes no longer chosen.
    estimateStale: false,
    // The mode and destination of the request the shown count answered.
    estimateTarget: '',
    // The last error answer to the form: { mode, error, field, input }.
    answer: null,
    active: null,
    // The open deep-search dialog: { mode, url, cityKey, city, pair, choices }.
    dialog: null,
    // The open market-comparison dialog: { mode, url, kind, ... }.
    marketDialog: null,
    // An explicit choice and the search it belongs to; the address names it
    // only while it holds that search.
    selectedFlight: null,
    switchingSearch: false,
    // Counts the ends the store sets on runs, deep searches, refreshes and
    // market comparisons; the menu asks the status again on each
    // (docs/architecture.md, Status).
    endedJobs: 0,
    statuses: { oneway: { ...hiddenStatus }, roundtrip: { ...hiddenStatus } },
    views: { oneway: defaultView(), roundtrip: defaultView() },
    get view() {
      return this.views[this.mode];
    },
    // Cached, as every shown flight asks for it.
    address: computed(() => addressOf(store)),
  });
  return store;
}

export const storeKey = Symbol('search store');
export const useStore = () => inject(storeKey);

const cancelEstimates = new WeakMap();

// The answer of the server to `fields` (with their `mode`): an input error
// (400) with the form field it names, else a failure that does not hold the
// search back. `searched` marks the answer to a search start.
function answerOf(fields, error, searched = false) {
  return {
    mode: fields.mode,
    request: JSON.stringify(fields),
    searched,
    error: error.message,
    field: error.field ?? null,
    input: error.status === 400,
  };
}

// The mode and destination of the request `fields`, which the warnings of
// its estimate concern.
const estimateTarget = (fields) =>
  JSON.stringify([
    fields.mode,
    ...destinationFields.map((name) => fields[name]),
  ]);

// Estimate `fields` after 300 ms without edits. The last count stays while the
// new one is pending, so the count keeps its place; an invalid form gets no estimate, and
// the stale answer of the server goes.
export function updateEstimate(store, fields, invalid = false) {
  cancelEstimates.get(store)?.();
  cancelEstimates.delete(store);
  store.estimatePending = false;
  store.estimateStale = false;
  if (invalid) store.answer = null;
  if (!fields || invalid) return;

  store.estimatePending = true;
  store.estimateStale = store.estimateTarget !== estimateTarget(fields);
  const controller = new AbortController();
  const timer = setTimeout(async () => {
    let estimate = null;
    let answer = null;
    try {
      estimate = await estimateSearch(fields, controller.signal);
    } catch (error) {
      answer = answerOf(fields, error);
    }
    if (controller.signal.aborted) return;
    cancelEstimates.delete(store);
    store.estimatePending = false;
    store.estimateStale = false;
    // A count for the same fields does not undo the rejection of their search.
    const rejected =
      store.answer?.searched && store.answer.request === JSON.stringify(fields);
    if (answer || !rejected) store.answer = answer;
    if (estimate) {
      store.estimate = estimate;
      store.estimateTarget = estimateTarget(fields);
    }
  }, 300);

  cancelEstimates.set(store, () => {
    clearTimeout(timer);
    controller.abort();
  });
}

export function currentRun(store) {
  return store.runs[store.mode];
}

export function linkedParty(store, rowId) {
  const run = currentRun(store);
  if (run?.linkedCard !== rowId) return '';
  const { adults, cabin } = JSON.parse(run.submitted);
  return `${countLabel(Number(adults), 'adult', 'adults')} · ${cabinLabel(cabin)}`;
}

// The link that books a combination of the run as one round trip.
export function bookingLink(runUrl, outboundId, returnId) {
  const query = new URLSearchParams({ outbound: outboundId, return: returnId });
  return `${runUrl}/booking?${query}`;
}

function showRun(store, url, data, mode, submitted) {
  leaveRun(store.runs[mode]);
  // By city key: `loading` while a deep search or a refresh starts, `errors`
  // when a deep search could not start, `actions` its deep searches, local
  // starts merged with what the server reports, and `estimates` the ways of
  // its deep search as estimated ahead. By job id: `refreshes`, kept like
  // `actions`. `dismissed` holds the keys of both whose finished notice was
  // closed. They belong
  // to the run, so a start that answers late clears `loading` only in the run
  // it began in, not in a replacement that starts the same city.
  store.runs[mode] = {
    url,
    data,
    submitted,
    loading: {},
    errors: {},
    actions: {},
    refreshes: {},
    dismissed: {},
    estimates: {},
    comparison: null,
  };
  store.views[mode] = defaultView();
}

function applyAnswer(store, url, data) {
  const run = Object.values(store.runs).find((entry) => entry?.url === url);
  if (!run || data.revision <= run.data.revision) return false;
  run.data = data;
  return true;
}

function openFolds(store, cityKey, mode) {
  for (const folds of Object.values(store.views[mode].folds))
    folds[cityKey] = true;
}

// The click on the sort button of `key`: the active key turns its direction
// around, another key becomes active ascending.
export function toggleSort(store, key) {
  const { sort } = store.view;
  store.view.sort =
    sort.key === key
      ? { key, ascending: !sort.ascending }
      : { key, ascending: true };
}

export function setStatus(
  store,
  mode,
  title,
  note = '',
  progress = null,
  error = false,
) {
  store.statuses[mode] = { shown: true, title, note, progress, error };
}

// The status of a finished run, derived from its current data, so that a pair
// that a deep search confirms (`watchActions`) also ends the note on only
// estimates. A run owns the status while its `warnings` are set: from the end
// of its search until the next search of its mode starts.
function showEndStatus(store, mode) {
  const { data, warnings } = store.runs[mode];
  if (data.cache_coverage === 'empty' || data.cache_coverage === 'partial') {
    store.statuses[mode] = { ...hiddenStatus };
  } else if (!hasResults(mode, data)) {
    if (mode === 'oneway') {
      setStatus(store, mode, 'No one-way flights found', warnings);
    } else {
      setStatus(
        store,
        mode,
        'No confirmed pairs found',
        warnings || 'Adjust the search filters or the date range.',
      );
    }
  } else if (mode === 'roundtrip' && !data.pairs.length) {
    setStatus(
      store,
      mode,
      'No confirmed pairs found',
      [estimatesOnly, warnings].filter(Boolean).join(' '),
    );
  } else if (warnings) setStatus(store, mode, 'Search finished', warnings);
  else store.statuses[mode] = { ...hiddenStatus };
}

const activeSearches = new WeakMap();

export async function submitSearch(store, fields, confirmCancellation, link) {
  const mode = store.mode;
  const cacheOnly = link !== undefined;
  const previous = activeSearches.get(store);
  if (store.switchingSearch || previous?.mode === mode) return;
  if (previous) {
    if (!confirmCancellation()) return;
    store.switchingSearch = true;
    try {
      // A start POST already sent may create a job even if its fetch is aborted.
      // Get its ID before asking the server to stop that job.
      const url = await previous.started.catch(() => null);
      if (url) await cancelSearch(url);
      previous.controller.abort();
      if (activeSearches.get(store) === previous)
        setStatus(store, previous.mode, 'Search cancelled');
    } catch (error) {
      setStatus(store, mode, 'Search failed', error.message, null, true);
      return;
    } finally {
      store.switchingSearch = false;
    }
  }

  if (!cacheOnly) {
    store.selectedFlight = null;
    showLink(store);
  }
  if (store.runs[mode]) store.runs[mode].warnings = null;
  const controller = new AbortController();
  const started = startSearch({ mode, ...fields }, cacheOnly);
  const job = { mode, controller, started };
  activeSearches.set(store, job);
  store.active = { mode };
  setStatus(store, mode, 'Preparing', '', {});
  let url = null;
  try {
    url = await started;
    const state = await pollSearch(
      url,
      (running) => {
        if (controller.signal.aborted) return;
        setStatus(
          store,
          mode,
          running.phase,
          running.total > 0 ? `${running.done} / ${running.total}` : '',
          running,
        );
      },
      controller.signal,
    );
    if (controller.signal.aborted) return;
    if (!cacheOnly) store.endedJobs += 1;
    if (activeSearches.get(store) !== job) return;
    if (state.status === 'cancelled') {
      setStatus(store, mode, 'Search cancelled');
      return;
    }
    const { result } = state;
    showRun(store, url, result, mode, JSON.stringify(fields));
    const run = store.runs[mode];
    run.warnings = state.warnings.join(' ');
    run.formCollapsed = hasResults(mode, result);
    showEndStatus(store, mode);
    if (
      cacheOnly &&
      mode === store.mode &&
      JSON.stringify(searchFields(store.forms[mode], mode)) === run.submitted
    )
      restoreLinkedFlight(store, mode, link);
  } catch (error) {
    if (controller.signal.aborted) return;
    // A rejected start is no job; a failed poll ends the started one.
    if (url && !cacheOnly) store.endedJobs += 1;
    // The error stands in the form, so a folded one opens.
    if (store.runs[mode]) store.runs[mode].formCollapsed = false;
    // Invalid input stands at its field; the status keeps runtime failures.
    // A late rejection of fields the form no longer holds marks nothing.
    if (error.status === 400) {
      const current = searchFields(store.forms[mode], mode);
      if (JSON.stringify(current) === JSON.stringify(fields))
        store.answer = answerOf({ mode, ...fields }, error, true);
      store.statuses[mode] = { ...hiddenStatus };
    } else setStatus(store, mode, 'Search failed', error.message, null, true);
  } finally {
    if (activeSearches.get(store) === job) {
      activeSearches.delete(store);
      store.active = null;
    }
  }
}

const watchers = new WeakMap();
// Three failed polls in a row (about a second at the poll interval) bridge a
// short hiccup before a running job shows as failed.
const FAILED_POLLS_UNTIL_ERROR = 3;

// The jobs that change the flights of cities, by the field of the run that
// keeps them: the server ends one by its key, and it holds its cities.
const cityJobs = {
  actions: { cancel: cancelDeepSearch, cities: (cityKey) => [cityKey] },
  refreshes: {
    cancel: cancelRefreshRequest,
    cities: (_, refresh) => refresh.cities,
  },
};

const runningCityJobs = (run) =>
  Object.entries(cityJobs).flatMap(([kind, { cities }]) =>
    Object.entries(run[kind])
      .filter(([, job]) => job.status === 'running')
      .map(([key, job]) => ({ kind, key, job, cities: cities(key, job) })),
  );

// Whether a deep search or a refresh of the city starts or runs; the server
// refuses another one meanwhile (ADR 0009).
export const cityHeld = (run, cityKey) =>
  Boolean(run.loading[cityKey]) ||
  runningCityJobs(run).some(({ cities }) => cities.includes(cityKey));

export const cityRefreshing = (run, cityKey) =>
  runningCityJobs(run).some(
    ({ kind, cities }) => kind === 'refreshes' && cities.includes(cityKey),
  );

export const allRefreshing = (run) =>
  runningCityJobs(run).some(({ job }) => job.scope === 'all');

// A run that `showRun` replaces is no longer watched, and its running jobs
// end: no toast could show or cancel them any more. A 409 means the
// job ended already.
function leaveRun(run) {
  if (!run) return;
  watchers.get(run)?.abort();
  if (run.comparison?.status === 'running')
    cancelMarketCompareRequest(run.url).catch(() => {});
  for (const { kind, key } of runningCityJobs(run))
    cityJobs[kind].cancel(run.url, key).catch(() => {});
}

const running = (run) =>
  run.comparison?.status === 'running' || runningCityJobs(run).length > 0;

// Counts the starts of deep searches and refreshes; by run and the key of the
// job the count of its latest start. A poll remembers the count when it is sent.
let starts = 0;
const startedAt = new WeakMap();

// Takes a polled state into the run. Its deep searches and refreshes join
// those of the run instead of replacing them: an answer that left the server
// before a start does not know that job yet, and its local `running` entry
// stays.
// An answer to a poll sent before a city's latest start may still show that
// city's earlier job, so the city keeps its local entry.
// A poll sent before a new comparison started can still answer after its
// running stub is set. Such an older terminal comparison must not replace the
// fresh run, or the loop would stop while the server job keeps running.
function isStaleComparison(run, comparison) {
  const local = run.comparison;
  if (!local || local.status !== 'running') return false;
  const localStart = Date.parse(local.started_at);
  const serverStart = Date.parse(comparison.started_at);
  if (Number.isNaN(localStart) || Number.isNaN(serverStart)) return false;
  return serverStart < localStart;
}

function takeState(store, run, mode, { result, warnings, comparison }, sent) {
  if (comparison && !isStaleComparison(run, comparison)) {
    const ended =
      run.comparison?.status === 'running' && comparison.status !== 'running';
    run.comparison = comparison;
    if (ended) {
      store.endedJobs += 1;
      refreshStoredComparison(store, run);
    }
  }
  const before = runningCityJobs(run);
  const changed = applyAnswer(store, run.url, result);
  const latest = startedAt.get(run) ?? {};
  for (const kind of Object.keys(cityJobs)) {
    const polled = Object.entries(result[kind]).filter(
      ([key]) => !(latest[key] > sent),
    );
    run[kind] = { ...run[kind], ...Object.fromEntries(polled) };
  }
  // A merged result may confirm the first pair, end the only-estimates note
  // or repair failed fetches: the status follows the data and its warnings,
  // like after the search itself.
  if (changed && store.runs[mode] === run && run.warnings != null) {
    run.warnings = warnings.join(' ');
    showEndStatus(store, mode);
  }
  for (const { kind, key, cities } of before) {
    const job = run[kind][key];
    if (job.status === 'running') continue;
    store.endedJobs += 1;
    for (const cityKey of cities) {
      if (job.new) openFolds(store, cityKey, mode);
      // The ended job outdates the estimate ahead of the city's deep search.
      delete run.estimates[cityKey];
      estimatesAsked.get(run)?.delete(cityKey);
      if (store.runs[mode] === run) prefetchDeepSearch(store, cityKey, mode);
    }
  }
}

// Polls the run while one of its jobs runs, until `showRun` replaces
// the run. Progress comes with every state; a merged result only with a
// higher revision.
async function watchActions(store, run) {
  if (watchers.has(run)) return;
  const controller = new AbortController();
  watchers.set(run, controller);
  const mode = Object.keys(store.runs).find((key) => store.runs[key] === run);
  try {
    await pollWhile(
      run.url,
      (state, sent) => {
        if (controller.signal.aborted || !state.result) return false;
        takeState(store, run, mode, state, sent);
        return running(run);
      },
      {
        signal: controller.signal,
        stamp: () => starts,
        // A single failed poll is a hiccup; the job runs on in the server.
        failedPollsUntilError: FAILED_POLLS_UNTIL_ERROR,
      },
    );
  } catch (error) {
    if (controller.signal.aborted) return;
    if (run.comparison?.status === 'running') {
      Object.assign(run.comparison, {
        status: 'error',
        error: error.message,
        checked_at: new Date().toISOString(),
      });
      store.endedJobs += 1;
    }
    for (const { job } of runningCityJobs(run)) {
      Object.assign(job, { status: 'error', error: error.message });
      store.endedJobs += 1;
    }
  } finally {
    if (watchers.get(run) === controller) watchers.delete(run);
  }
}

// Opens the dialog of a city's deep search, with the date pair to check if
// one is given, and loads the estimate of each way.
export async function openDeepSearch(store, cityKey, city, pair = null) {
  const run = store.runs[store.mode];
  if (!run) return;
  store.dialog = { mode: store.mode, url: run.url, cityKey, city, pair };
  const dialog = store.dialog;
  try {
    const { choices } = await deepSearchChoices(run.url, cityKey, pair);
    dialog.choices = choices;
  } catch (error) {
    dialog.error = error.message;
  }
}

// A way of a deep search with neither requests nor pairs left has nothing
// left to search; the dialog greys it out.
export function nothingLeft({ requests, pairs }) {
  return requests === 0 && !pairs;
}

// A city whose every way has nothing left is fully searched.
export function fullySearched(choices) {
  return (
    Array.isArray(choices) && choices.length > 0 && choices.every(nothingLeft)
  );
}

export function cityFullySearched(run, cityKey) {
  return fullySearched(run?.estimates[cityKey]);
}

// Counts the estimates ahead; by run, the count of the latest one of each
// city key. Only the answer to the latest one counts.
let estimatesSent = 0;
const estimatesAsked = new WeakMap();

// Estimates the ways of a city's deep search ahead, once per run and city,
// so that its card can tell a city with nothing left to search. Without the
// estimate, while it is on its way or after it failed, the dialog estimates
// on its own.
export async function prefetchDeepSearch(store, cityKey, mode = store.mode) {
  const run = store.runs[mode];
  if (!run) return;
  if (!estimatesAsked.has(run)) estimatesAsked.set(run, new Map());
  const asked = estimatesAsked.get(run);
  if (asked.has(cityKey)) return;
  const sent = (estimatesSent += 1);
  asked.set(cityKey, sent);
  try {
    const { choices } = await deepSearchChoices(run.url, cityKey);
    if (store.runs[mode] === run && asked.get(cityKey) === sent)
      run.estimates[cityKey] = choices;
  } catch {
    // The card keeps offering the deep search.
  }
}

export function closeDeepSearch(store) {
  store.dialog = null;
}

// Starts a job of `cityJobs` for cities and polls the run while it runs.
// `start` sends the request, `entry` gives the key and further fields of the
// job from its answer. Returns the reason if the job could not start, else
// null.
async function startCityJob(store, run, kind, cityKeys, start, entry) {
  for (const cityKey of cityKeys) run.loading[cityKey] = true;
  let answer;
  try {
    answer = await start();
  } catch (error) {
    return error.message;
  } finally {
    for (const cityKey of cityKeys) delete run.loading[cityKey];
  }
  const { key, ...fields } = entry(answer);
  // `showRun` replaced the run while the start was on its way: no toast could
  // show or cancel the job, so it ends at once, like in `leaveRun`.
  if (!Object.values(store.runs).includes(run)) {
    cityJobs[kind].cancel(run.url, key).catch(() => {});
    return null;
  }
  delete run.dismissed[key];
  run[kind][key] = {
    status: 'running',
    done: 0,
    total: answer.total,
    ...fields,
  };
  startedAt.set(run, { ...startedAt.get(run), [key]: (starts += 1) });
  watchActions(store, run);
  return null;
}

async function cancelCityJob(run, kind, key) {
  try {
    await cityJobs[kind].cancel(run.url, key);
  } catch (error) {
    // 409: the job ended before the cancel came; the next poll shows how.
    if (error.status === 409) return;
    run[kind][key].error = error.message;
  }
}

export async function startCityDeepSearch(store, choice) {
  const dialog = store.dialog;
  const { cityKey } = dialog;
  const run = store.runs[dialog.mode];
  if (!run || run.url !== dialog.url || run.loading[cityKey]) return;
  delete run.errors[cityKey];
  const error = await startCityJob(
    store,
    run,
    'actions',
    [cityKey],
    () =>
      startDeepSearch(run.url, cityKey, { kind: choice.kind, ...dialog.pair }),
    () => ({ key: cityKey }),
  );
  if (error) run.errors[cityKey] = error;
  else if (store.dialog === dialog) store.dialog = null;
}

export const cancelCityDeepSearch = (run, cityKey) =>
  cancelCityJob(run, 'actions', cityKey);

// The server's estimate of a refresh of the shown run: `requests` is null until
// it is there, and `error` is set if it failed. It costs no request to Google,
// and another search may have filled the cache meanwhile, so each call asks.
// `target` is `{ city }` for the scope `city`, `{ city, id }` for `card` and
// left out for `all`.
export function refreshCost(store, scope, target) {
  const cost = reactive({ requests: null, error: null });
  refreshRequests(currentRun(store).url, scope, target).then(
    (estimate) => Object.assign(cost, estimate),
    (error) => {
      cost.error = error.message;
    },
  );
  return cost;
}

// Starts a refresh of the shown run; returns null once it runs, else the
// reason of the server. The refresh of `all` leaves out the cities another job
// holds.
export async function startRefresh(store, scope, target) {
  const run = currentRun(store);
  const cityKeys =
    scope === 'all'
      ? staleCities(run.data)
          .map(({ key }) => key)
          .filter((key) => !cityHeld(run, key))
      : [target.city];
  return startCityJob(
    store,
    run,
    'refreshes',
    cityKeys,
    () => startRefreshRequest(run.url, scope, target),
    ({ job, cities }) => ({ key: job, scope, cities }),
  );
}

export const cancelRefresh = (run, job) => cancelCityJob(run, 'refreshes', job);

// The target fields of a comparison dialog: only IDs, never flight data.
function targetFields({
  kind,
  row,
  outbound,
  return: returnId,
  thorough,
  adults,
}) {
  return {
    kind,
    row,
    outbound,
    return: returnId,
    thorough: Boolean(thorough),
    adults,
  };
}

function fieldsForTarget(target) {
  if (!target) return null;
  if (target.kind === 'combination')
    return {
      kind: 'combination',
      outbound: target.outbound_id,
      return: target.return_id,
      adults: target.adults,
    };
  return { kind: target.kind, row: target.id, adults: target.adults };
}

// The same row or combination, without the adult count. A running comparison
// of the same row supplies the count when the caller passes none; the count
// alone does not make it a different itinerary.
function sameTarget(target, dialog) {
  if (!target || target.kind !== dialog.kind) return false;
  if (dialog.kind === 'combination')
    return (
      target.outbound_id === dialog.outbound &&
      target.return_id === dialog.return
    );
  return target.id === dialog.row;
}

export function sameComparisonTarget(target, dialog) {
  return sameTarget(target, dialog) && target.adults === dialog.adults;
}

// What runs instead of the comparison of the dialog, by its label, or null: one
// comparison runs at a time, in either mode, so a start has to wait for it.
export function comparisonInTheWay(runs, dialog) {
  const other = Object.values(runs)
    .map((run) => run?.comparison)
    .find(
      (comparison) =>
        comparison?.status === 'running' &&
        !sameComparisonTarget(comparison.target, dialog),
    );
  return other ? (other.target?.label ?? 'another selection') : null;
}

// Refreshes the estimate of the open dialog for its current adults and
// thorough. The answer only lands when the dialog still holds the values the
// request was sent with, so a slow answer for an earlier count or toggle does
// not overwrite the current one.
async function refreshMarketEstimate(store, dialog) {
  const { adults, thorough } = dialog;
  try {
    const estimate = await marketCompareEstimate(
      dialog.url,
      targetFields(dialog),
    );
    if (
      store.marketDialog === dialog &&
      dialog.adults === adults &&
      dialog.thorough === thorough
    ) {
      dialog.estimate = estimate;
      dialog.target = estimate.target ?? dialog.target;
      delete dialog.error;
    }
  } catch (error) {
    if (
      store.marketDialog === dialog &&
      dialog.adults === adults &&
      dialog.thorough === thorough
    )
      dialog.error = error.message;
  }
}

// An ended comparison may be the stored one now, which comes with the estimate.
function refreshStoredComparison(store, run) {
  const dialog = store.marketDialog;
  if (
    dialog?.url === run.url &&
    sameComparisonTarget(run.comparison.target, dialog)
  )
    refreshMarketEstimate(store, dialog);
}

export async function setMarketCompareAdults(store, value) {
  const dialog = store.marketDialog;
  const adults = Number(value);
  if (!dialog || !ADULT_COUNTS.includes(adults)) return;
  // The same count is already priced, and a start on its way keeps the count
  // alone, so neither clears the estimate nor fetches for a count that is not
  // changing.
  if (dialog.adults === adults || dialog.starting) return;
  dialog.adults = adults;
  showLink(store);
  // The old estimate belongs to the old count; drop it so no total or
  // start button stands for the wrong party size while the new one loads.
  dialog.estimate = null;
  await refreshMarketEstimate(store, dialog);
}

const linkedFlightId = (params) => params.get('flight')?.replaceAll(' ', '+');

export function chooseFlight(store, flight) {
  const run = currentRun(store);
  if (!run?.submitted) return;
  const search = formLink(JSON.parse(run.submitted), store.mode);
  store.selectedFlight = { search, flight };
  showLink(store);
}

export function showTab(store, tab) {
  store.view.tab = tab;
  showLink(store);
}

export const combinationFlightId = (combination) =>
  combination.pair?.id ??
  [combination.outboundId, combination.returnId].join(',');

// What a market comparison of the combination asks for.
export const comparisonTarget = ({ pair, outboundId, returnId }) =>
  pair
    ? { kind: 'pair', row: pair.id }
    : { kind: 'combination', outbound: outboundId, return: returnId };

// `tab` is the one a reload left, if any.
function restoreLinkedFlight(store, mode, { search, tab }) {
  if (tab) showTab(store, tab);
  const params = new URLSearchParams(search);
  const flight = linkedFlightId(params);
  if (!flight) return;
  const run = store.runs[mode];
  const view = store.views[mode];
  let target;
  if (mode === 'oneway') {
    const options = onewayRows(run.data);
    const row = options.find((row) => row.id === flight);
    if (row) {
      view.combinations[row.cityKey] = { chosen: row.id };
      const { rows } = cityGroups(options, view.sort).find(
        (city) => city.key === row.cityKey,
      );
      const index = rows.findIndex((entry) => entry.id === flight);
      view.revealed[row.cityKey] = Math.max(
        0,
        index + 1 - shownPerCity(run.data),
      );
      run.linkedCard = row.id;
      target = { kind: 'oneway', row: row.id };
    }
  } else {
    for (const row of datePairRows(
      run.data.pairs,
      run.data.outbound_choices,
      view.sort,
    )) {
      const combination = row.combinations.find(
        (each) => combinationFlightId(each) === flight,
      );
      if (!combination) continue;
      view.combinations[row.id] = { chosen: combination.id, open: true };
      view.folds.pairs[row.cityKey] = true;
      run.linkedCard = row.id;
      target = comparisonTarget(combination);
      break;
    }
    const [outboundId, returnId] = flight.split(',');
    if (!returnId || (target && tab === 'outbound')) {
      const row = outboundRows(run.data.outbound_choices).find(
        (row) => row.id === outboundId,
      );
      if (row) {
        if (!tab) view.tab = 'outbound';
        view.selectedOutbound = row.id;
        if (returnId) view.selectedReturn = returnId;
        view.folds.outbound[row.cityKey] = true;
        run.linkedCard = row.id;
      }
    }
  }
  chooseFlight(store, flight);
  if (!run.linkedCard) {
    // An empty cache says so itself and tells nothing about one flight.
    run.linkedFlightMissing = run.data.cache_coverage !== 'empty';
    return;
  }
  if (!target || params.get('compare') !== 'true') return;
  const adults = params.has('compare_adults')
    ? Number(params.get('compare_adults'))
    : undefined;
  openMarketCompare(store, { ...target, adults, mode });
}

export async function openLinkedMarketComparison(store, search) {
  const params = new URLSearchParams(search);
  const flight = linkedFlightId(params);
  if (params.get('compare') !== 'true' || !flight) return;
  const adults = params.get('compare_adults') ?? params.get('adults');
  const cabin = params.get('cabin');
  const fields = new URLSearchParams({ flight });
  if (adults !== null) fields.set('adults', adults);
  if (cabin !== null) fields.set('cabin', cabin);
  params.set('flight', flight);
  store.marketDialog = {
    standaloneQuery: `?${params}`,
    flight,
    adults: Number(adults ?? 1),
  };
  const dialog = store.marketDialog;
  try {
    const stored = await json(`/api/market-comparison?${fields}`);
    if (store.marketDialog === dialog) dialog.estimate = { stored };
  } catch (error) {
    if (store.marketDialog === dialog) dialog.error = error.message;
  }
}

export async function openMarketCompare(store, fields) {
  const mode = fields.mode ?? store.mode;
  const run = store.runs[mode];
  if (!run) return;
  const comparison = run.comparison;
  const targetKey = {
    kind: fields.kind,
    row: fields.row,
    outbound: fields.outbound,
    return: fields.return,
  };
  const running =
    comparison?.status === 'running' && sameTarget(comparison.target, targetKey)
      ? comparison
      : null;
  store.marketDialog = {
    mode,
    url: run.url,
    submitted: run.submitted ? JSON.parse(run.submitted) : null,
    kind: fields.kind,
    row: fields.row,
    outbound: fields.outbound,
    return: fields.return,
    thorough: false,
    // A passed count wins; otherwise a running comparison of this row owns the
    // dialog and supplies its count; otherwise the search's count from the
    // result payload. The count is known before the estimate, so a finished
    // comparison for it is visible at once.
    adults: fields.adults ?? running?.target.adults ?? run.data?.adults,
    target: null,
  };
  const dialog = store.marketDialog;
  showLink(store);
  // The itinerary does not depend on the adult count. Keep its summary so the
  // header and route stay while a new count loads; a comparison for this row
  // can supply it before the first estimate arrives.
  if (comparison && sameTarget(comparison.target, dialog)) {
    dialog.target = comparison.target;
    // A comparison that goes on or starts again does so as it was chosen.
    if (sameComparisonTarget(comparison.target, dialog))
      dialog.thorough = comparison.passes > 1;
  }
  await refreshMarketEstimate(store, dialog);
}

export function closeMarketCompare(store) {
  const dialog = store.marketDialog;
  if (dialog?.submitted && dialog.mode === store.mode)
    store.selectedFlight = {
      flight: linkedFlight(dialog),
      search: formLink(dialog.submitted, dialog.mode),
    };
  store.marketDialog = null;
  showLink(store);
}

export async function setMarketCompareThorough(store, value) {
  const dialog = store.marketDialog;
  if (!dialog) return;
  dialog.thorough = Boolean(value);
  await refreshMarketEstimate(store, dialog);
}

// `allMarkets` goes on although the own market does not list a flight.
export async function startMarketCompare(store, { allMarkets = false } = {}) {
  const dialog = store.marketDialog;
  if (!dialog || dialog.starting) return;
  const run = store.runs[dialog.mode];
  if (!run || run.url !== dialog.url) return;
  if (run.comparison?.status === 'running') {
    dialog.error = 'A market comparison is already running.';
    return;
  }
  dialog.starting = true;
  delete dialog.error;
  let answer;
  try {
    answer = await startMarketCompareRequest(run.url, {
      ...targetFields(dialog),
      ...(allMarkets && { all_markets: true }),
    });
  } catch (error) {
    dialog.error = error.message;
    return;
  } finally {
    delete dialog.starting;
  }
  if (store.runs[dialog.mode] !== run) {
    cancelMarketCompareRequest(run.url).catch(() => {});
    return;
  }
  delete run.dismissed.__comparison__;
  run.comparison = {
    status: 'running',
    target: answer.target,
    phase: answer.phase ?? 'searching',
    search: { done: 0, total: answer.total },
    vendors: { done: 0, total: 0 },
    roundtrips: { done: 0, total: 0 },
    vendor_requests: answer.vendor_requests ?? 0,
    estimated_seconds: answer.estimated_seconds ?? 0,
    passes: answer.passes ?? 1,
    vendor_error: null,
    requests: answer.requests,
    markets: [],
    winner: null,
    current: null,
    error: null,
    checked_at: null,
    started_at: answer.started_at ?? null,
  };
  watchActions(store, run);
}

export async function cancelMarketCompare(store, run = null) {
  const dialog = store.marketDialog;
  const target = run ?? (dialog ? store.runs[dialog.mode] : null);
  if (!target || target.comparison?.status !== 'running') return;
  try {
    await cancelMarketCompareRequest(target.url);
  } catch (error) {
    if (error.status === 409) return;
    if (dialog && store.runs[dialog.mode] === target)
      dialog.error = error.message;
  }
}

export function reopenMarketCompare(store, run) {
  const fields = fieldsForTarget(run.comparison?.target);
  if (!fields) return;
  const mode = Object.keys(store.runs).find((key) => store.runs[key] === run);
  if (!mode) return;
  return openMarketCompare(store, { ...fields, mode });
}
