import {
  cancelSearch,
  estimateSearch,
  loadMore,
  pollSearch,
  startSearch,
} from './api.js';
import { hasResults } from './view-model.js';
import { inject, reactive } from './vendor/vue.esm-browser.prod.js';

// The search form of each mode, kept in localStorage under its own key as the
// entries the form would submit, in the order of its fields.
export const formKeys = {
  roundtrip: 'flight-search:roundtrip-search-input',
  oneway: 'flight-search:oneway-search-input',
};
// The weekdays as [code, label] and the time fields, in the order of the form.
export const dayOptions = [
  ['mon', 'Mo'],
  ['tue', 'Di'],
  ['wed', 'Mi'],
  ['thu', 'Do'],
  ['fri', 'Fr'],
  ['sat', 'Sa'],
  ['sun', 'So'],
];
export const timeFields = [
  { name: 'depart_after', label: 'Hinflug ab' },
  { name: 'depart_before', label: 'Hinflug bis' },
  { name: 'return_depart_after', label: 'Rückflug ab' },
  { name: 'return_arrive_before', label: 'Rückkehr bis' },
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

// Restore the current mode from storage and fill missing fields from defaults.
// Drop saved picker values that the catalogs no longer offer. Without a saved
// form, `source` supplies shared fields and one-way defaults to all seven days.
export function restoreForm(store, defaults, choices, source) {
  const mode = store.mode;
  const saved = readSaved(mode);
  if (!saved && !source) {
    const otherMode = mode === 'oneway' ? 'roundtrip' : 'oneway';
    source = store.forms[otherMode];
    if (!source) {
      const otherSaved = readSaved(otherMode);
      if (otherSaved)
        source = restoredForm(otherMode, defaults, choices, otherSaved);
    }
  }
  const form = restoredForm(mode, defaults, choices, saved, source);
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

// The body of search and estimate requests. Regions and countries go along only once
// the destination differs from, or was changed away from, the configured one.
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
    // Open `n weitere` folds per panel, by city key.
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
const estimatesOnly = 'Nur Schätzungen aus Phase 1, siehe Preismatrix.';

export function createStore() {
  return reactive({
    mode: 'roundtrip',
    forms: { oneway: null, roundtrip: null },
    runs: { oneway: null, roundtrip: null },
    estimate: null,
    active: null,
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

export function updateEstimate(store, fields, validationMessage) {
  cancelEstimates.get(store)?.();
  cancelEstimates.delete(store);
  store.estimate = validationMessage ? { error: validationMessage } : null;
  if (!fields || validationMessage) return;

  const controller = new AbortController();
  const timer = setTimeout(async () => {
    let estimate;
    try {
      estimate = await estimateSearch(fields, controller.signal);
    } catch (error) {
      estimate = { error: error.message };
    }
    if (controller.signal.aborted) return;
    cancelEstimates.delete(store);
    store.estimate = estimate;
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
  abortLoads(store.runs[mode]);
  store.runs[mode] = { url, data, submitted, loading: {}, errors: {} };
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
// that `n weitere laden` confirms also ends the note on only estimates. A run
// owns the status while its `warnings` are set: from the end of its search
// until the next search of its mode starts.
function showEndStatus(store, mode) {
  const { data, warnings } = store.runs[mode];
  if (!hasResults(mode, data)) {
    if (mode === 'oneway') {
      setStatus(store, mode, 'Keine Einwegflüge gefunden', warnings);
    } else {
      setStatus(
        store,
        mode,
        'Keine bestätigten Paare gefunden',
        warnings || 'Passe die Suchfilter oder den Zeitraum an.',
      );
    }
  } else if (mode === 'roundtrip' && !data.pairs.length) {
    setStatus(
      store,
      mode,
      'Keine bestätigten Paare gefunden',
      [estimatesOnly, warnings].filter(Boolean).join(' '),
    );
  } else if (warnings) setStatus(store, mode, 'Suche abgeschlossen', warnings);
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
        setStatus(store, previous.mode, 'Suche abgebrochen');
    } catch (error) {
      setStatus(store, mode, 'Suche fehlgeschlagen', error.message, null, true);
      return;
    } finally {
      store.switchingSearch = false;
    }
  }

  abortLoads(store.runs[mode]);
  if (store.runs[mode]) store.runs[mode].warnings = null;
  const controller = new AbortController();
  const started = startSearch({ type: mode, ...fields });
  const job = { mode, controller, started };
  activeSearches.set(store, job);
  store.active = { mode };
  setStatus(store, mode, 'Suche wird vorbereitet', '', {});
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
      setStatus(store, mode, 'Suche abgebrochen');
      return;
    }
    const { result } = state;
    showRun(store, url, result, mode, JSON.stringify(fields));
    store.runs[mode].warnings = state.warnings.join(' ');
    showEndStatus(store, mode);
  } catch (error) {
    if (!controller.signal.aborted)
      setStatus(store, mode, 'Suche fehlgeschlagen', error.message, null, true);
  } finally {
    if (activeSearches.get(store) === job) {
      activeSearches.delete(store);
      store.active = null;
    }
  }
}

const loadsByRun = new WeakMap();

function abortLoads(run) {
  for (const load of loadsByRun.get(run) ?? []) load.abort();
}

export async function loadMoreForCity(store, cityKey) {
  const mode = store.mode;
  const run = store.runs[mode];
  if (!run || run.loading[cityKey]) return;
  const controller = new AbortController();
  if (!loadsByRun.has(run)) loadsByRun.set(run, new Set());
  const loads = loadsByRun.get(run);
  loads.add(controller);
  run.loading[cityKey] = true;
  delete run.errors[cityKey];
  try {
    const answer = await loadMore(run.url, cityKey, controller.signal);
    if (!controller.signal.aborted) {
      applyAnswer(store, run.url, answer);
      if (store.runs[mode] === run) {
        openFolds(store, cityKey, mode);
        if (run.warnings != null) showEndStatus(store, mode);
      }
    }
  } catch (error) {
    if (!controller.signal.aborted) run.errors[cityKey] = error.message;
  } finally {
    loads.delete(controller);
    delete run.loading[cityKey];
  }
}
