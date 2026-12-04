import {
  cancelDeepSearch,
  cancelSearch,
  deepSearchChoices,
  estimateSearch,
  pollSearch,
  pollWhile,
  startDeepSearch,
  startSearch,
} from './api.js';
import { weekdays } from './format.js';
import { hasResults } from './view-model.js';
import { inject, reactive } from './vendor/vue.esm-browser.prod.js';

// The search form of each mode, kept in localStorage under its own key as the
// entries the form would submit, in the order of its fields.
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
  { name: 'return_arrive_before', label: 'Arrive home before' },
];
export const dayValues = dayOptions.map(([code]) => code);
const timeNames = timeFields.map(({ name }) => name);
const pickerFields = ['home', 'destination', 'airline_codes'];
const textFields = ['start', 'end', 'min_nights', 'max_nights'];
const commonFields = [
  ...pickerFields,
  'start',
  'end',
  'depart_after',
  'depart_before',
  'allow_codeshare',
];
export const roundtripOnly = new Set([
  'return_days',
  'min_nights',
  'max_nights',
  'return_depart_after',
  'return_arrive_before',
]);
const fieldOrder = [
  'home',
  'start',
  'end',
  'destination',
  'airline_codes',
  'depart_days',
  'return_days',
  'min_nights',
  'max_nights',
  ...timeNames,
];

export function emptyForm() {
  const form = { allow_codeshare: false, destinationChanged: false };
  for (const name of fieldOrder) form[name] = [];
  for (const name of [...textFields, ...timeNames]) form[name] = '';
  return form;
}

const text = (value) => (value == null ? '' : String(value));

function timeValue(raw) {
  if (!raw) return '';
  const [hours, minutes = '00'] = raw.trim().split(':');
  return `${hours.padStart(2, '0')}:${minutes.padStart(2, '0')}`;
}

// Days in week order, from short codes or names like `Fri` or `friday`.
function days(values) {
  return dayValues.filter((day) =>
    values.some((value) => value.toLowerCase().slice(0, 3) === day),
  );
}

function readSaved(mode) {
  try {
    const entries = JSON.parse(localStorage.getItem(formKeys[mode]));
    return Array.isArray(entries) ? new URLSearchParams(entries) : null;
  } catch {
    return null;
  }
}

function restoredForm(mode, defaults, choices, saved, source) {
  const form = emptyForm();
  for (const name of pickerFields) {
    const offered = new Set(choices[name]);
    form[name] = saved
      ? saved.getAll(name).filter((value) => offered.has(value))
      : [...defaults[name]];
  }
  for (const name of textFields)
    form[name] = text(saved?.get(name) ?? defaults[name]);
  for (const name of timeNames)
    form[name] = saved?.get(name) ?? timeValue(defaults[name]);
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
  form.destinationChanged =
    form.destination.length !== defaults.destination.length ||
    form.destination.some((value) => !defaults.destination.includes(value));
  if (!saved && source?.destinationChanged) form.destinationChanged = true;
  return form;
}

// Restore the current mode from the given entries, by default the saved form,
// and fill missing fields from defaults. Drop picker values that the catalogs
// no longer offer. Without entries, the form of the other mode supplies shared
// fields and one-way defaults to all seven days.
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

// The entries the form submits, as `new FormData(form)` would list them.
export function formEntries(form, mode = 'roundtrip') {
  const entries = fieldOrder
    .filter((name) => mode === 'roundtrip' || !roundtripOnly.has(name))
    .flatMap((name) =>
      [form[name]].flat().map((value) => [name, String(value)]),
    );
  if (form.allow_codeshare) entries.push(['allow_codeshare', 'on']);
  return entries;
}

export function saveForm(store) {
  try {
    localStorage.setItem(
      formKeys[store.mode],
      JSON.stringify(formEntries(store.forms[store.mode], store.mode)),
    );
  } catch {
    // The form remains usable when storage is blocked or full.
  }
}

// The body of search and estimate requests. Regions, countries and airports go
// along only once the destination differs from, or was changed away from, the
// configured one.
export function searchFields(form, mode = 'roundtrip') {
  const fields = {
    start: form.start,
    end: form.end,
    home: [...form.home],
    depart_days: [...form.depart_days],
    airline_codes: [...form.airline_codes],
    allow_codeshare: form.allow_codeshare,
  };
  if (mode === 'roundtrip') {
    fields.return_days = [...form.return_days];
    fields.min_nights = form.min_nights === '' ? null : Number(form.min_nights);
    fields.max_nights = form.max_nights === '' ? null : Number(form.max_nights);
  }
  if (form.destinationChanged) {
    fields.regions = form.destination
      .filter((value) => value.startsWith('region:'))
      .map((value) => value.slice(7));
    fields.countries = form.destination
      .filter((value) => value.startsWith('country:'))
      .map((value) => value.slice(8));
    fields.airports = form.destination
      .filter((value) => value.startsWith('airport:'))
      .map((value) => value.slice(8));
  }
  for (const name of timeNames) {
    if (mode === 'roundtrip' || !roundtripOnly.has(name))
      fields[name] = form[name] || null;
  }
  return fields;
}

export function switchMode(store, mode, defaults, choices) {
  store.mode = mode;
  if (!store.forms[mode]) restoreForm(store, defaults, choices);
}

function defaultView() {
  return {
    sort: { key: 'price', ascending: true },
    tab: 'pairs',
    selectedOutbound: null,
    // Open `n more` folds per panel, by city key.
    folds: { pairs: {}, outbound: {} },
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
  return reactive({
    mode: 'roundtrip',
    forms: { oneway: null, roundtrip: null },
    runs: { oneway: null, roundtrip: null },
    // The last request count, kept while the next one is pending.
    estimate: null,
    estimatePending: false,
    // The last error answer to the form: { mode, error, field, input }.
    answer: null,
    active: null,
    // The open deep-search dialog: { mode, url, cityKey, city, pair, choices }.
    dialog: null,
    switchingSearch: false,
    statuses: { oneway: { ...hiddenStatus }, roundtrip: { ...hiddenStatus } },
    views: { oneway: defaultView(), roundtrip: defaultView() },
    get view() {
      return this.views[this.mode];
    },
  });
}

export const storeKey = Symbol('search store');
export const useStore = () => inject(storeKey);

const cancelEstimates = new WeakMap();

// The answer of the server to `fields` (with their `type`): an input error
// (400) with the form field it names, else a failure that does not hold the
// search back. `searched` marks the answer to a search start.
function answerOf(fields, error, searched = false) {
  return {
    mode: fields.type,
    request: JSON.stringify(fields),
    searched,
    error: error.message,
    field: error.field ?? null,
    input: error.status === 400,
  };
}

// Estimate `fields` after 300 ms without edits. The last count stays while the
// new one is pending (LOG-DECISION-47); an invalid form gets no estimate, and
// the stale answer of the server goes.
export function updateEstimate(store, fields, invalid = false) {
  cancelEstimates.get(store)?.();
  cancelEstimates.delete(store);
  store.estimatePending = false;
  if (invalid) store.answer = null;
  if (!fields || invalid) return;

  store.estimatePending = true;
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
    // A count for the same fields does not undo the rejection of their search.
    const rejected =
      store.answer?.searched && store.answer.request === JSON.stringify(fields);
    if (answer || !rejected) store.answer = answer;
    if (estimate) store.estimate = estimate;
  }, 300);

  cancelEstimates.set(store, () => {
    clearTimeout(timer);
    controller.abort();
  });
}

export function currentRun(store) {
  return store.runs[store.mode];
}

export function showRun(store, url, data, mode = store.mode, submitted = null) {
  leaveRun(store.runs[mode]);
  // By city key: `loading` while a deep search starts, `errors` when it could
  // not start, `actions` its deep searches, local starts merged with what the
  // server reports, and `dismissed` once its finished notice was closed.
  store.runs[mode] = {
    url,
    data,
    submitted,
    loading: {},
    errors: {},
    actions: {},
    dismissed: {},
  };
  store.views[mode] = defaultView();
}

export function applyAnswer(store, url, data) {
  const run = Object.values(store.runs).find((entry) => entry?.url === url);
  if (!run || run.url !== url || data.revision <= run.data.revision)
    return false;
  run.data = data;
  return true;
}

export function openFolds(store, cityKey, mode = store.mode) {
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
  if (!hasResults(mode, data)) {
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

export async function submitSearch(store, fields, confirmCancellation) {
  const mode = store.mode;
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

  if (store.runs[mode]) store.runs[mode].warnings = null;
  const controller = new AbortController();
  const started = startSearch({ type: mode, ...fields });
  const job = { mode, controller, started };
  activeSearches.set(store, job);
  store.active = { mode };
  setStatus(store, mode, 'Preparing', '', {});
  try {
    const url = await started;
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
    if (controller.signal.aborted || activeSearches.get(store) !== job) return;
    if (state.status === 'cancelled') {
      setStatus(store, mode, 'Search cancelled');
      return;
    }
    const { result } = state;
    showRun(store, url, result, mode, JSON.stringify(fields));
    store.runs[mode].warnings = state.warnings.join(' ');
    showEndStatus(store, mode);
  } catch (error) {
    if (controller.signal.aborted) return;
    // Invalid input stands at its field; the status keeps runtime failures.
    // A late rejection of fields the form no longer holds marks nothing.
    if (error.status === 400) {
      const current = searchFields(store.forms[mode], mode);
      if (JSON.stringify(current) === JSON.stringify(fields))
        store.answer = answerOf({ type: mode, ...fields }, error, true);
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
const FAILED_POLLS_UNTIL_ERROR = 3;

// A run that `showRun` replaces is no longer watched, and its running deep
// searches end: no toast could show or cancel them any more. A 409 means the
// job ended already.
function leaveRun(run) {
  if (!run) return;
  watchers.get(run)?.abort();
  for (const [cityKey, action] of Object.entries(run.actions)) {
    if (action.status === 'running')
      cancelDeepSearch(run.url, cityKey).catch(() => {});
  }
}

const running = (run) =>
  Object.values(run.actions).some((action) => action.status === 'running');

// Counts the starts of deep searches; by run and city key the count of the
// latest start. A poll remembers the count when it is sent.
let starts = 0;
const startedAt = new WeakMap();

// Takes a polled state into the run. Its actions join those of the run
// instead of replacing them: an answer that left the server before a city's
// start does not know that city yet, and its local `running` entry stays.
// An answer to a poll sent before a city's latest start may still show that
// city's earlier job, so the city keeps its local entry.
function takeState(store, run, mode, { result, warnings }, sent) {
  const before = run.actions;
  const changed = applyAnswer(store, run.url, result);
  const latest = startedAt.get(run) ?? {};
  const actions = Object.fromEntries(
    Object.entries(result.actions).filter(
      ([cityKey]) => !(latest[cityKey] > sent),
    ),
  );
  run.actions = { ...before, ...actions };
  // A merged result may confirm the first pair, end the only-estimates note
  // or repair failed fetches: the status follows the data and its warnings,
  // like after the search itself.
  if (changed && store.runs[mode] === run && run.warnings != null) {
    run.warnings = warnings.join(' ');
    showEndStatus(store, mode);
  }
  for (const [cityKey, action] of Object.entries(actions)) {
    if (before[cityKey]?.status === 'running' && action.new)
      openFolds(store, cityKey, mode);
  }
}

// Polls the run while one of its deep searches runs, until `showRun` replaces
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
    for (const action of Object.values(run.actions)) {
      if (action.status === 'running')
        Object.assign(action, { status: 'error', error: error.message });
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

export function closeDeepSearch(store) {
  store.dialog = null;
}

export async function startCityDeepSearch(store, choice) {
  const dialog = store.dialog;
  const { cityKey } = dialog;
  const run = store.runs[dialog.mode];
  if (!run || run.url !== dialog.url || run.loading[cityKey]) return;
  run.loading[cityKey] = true;
  delete run.errors[cityKey];
  let answer;
  try {
    answer = await startDeepSearch(run.url, cityKey, {
      kind: choice.kind,
      ...dialog.pair,
    });
  } catch (error) {
    run.errors[cityKey] = error.message;
    return;
  } finally {
    delete run.loading[cityKey];
  }
  // `showRun` replaced the run while the start was on its way: no toast could
  // show or cancel the job, so it ends at once, like in `leaveRun`.
  if (store.runs[dialog.mode] !== run) {
    cancelDeepSearch(run.url, cityKey).catch(() => {});
    return;
  }
  if (store.dialog === dialog) store.dialog = null;
  delete run.dismissed[cityKey];
  run.actions[cityKey] = {
    status: 'running',
    done: 0,
    total: answer.total,
  };
  startedAt.set(run, { ...startedAt.get(run), [cityKey]: (starts += 1) });
  watchActions(store, run);
}

export async function cancelCityDeepSearch(run, cityKey) {
  try {
    await cancelDeepSearch(run.url, cityKey);
  } catch (error) {
    // 409: the job ended before the cancel came; the next poll shows how.
    if (error.status === 409) return;
    run.actions[cityKey].error = error.message;
  }
}
