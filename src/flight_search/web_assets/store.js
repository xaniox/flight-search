import { estimateSearch, loadMore } from './api.js';
import { inject, reactive } from './vendor/vue.esm-browser.prod.js';

// The search form of each mode, kept in localStorage under its own key as the
// entries the form would submit, in the order of its fields.
export const formKeys = { roundtrip: 'flight-search:weekend-search-input' };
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

function emptyForm() {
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

// Fills the form of the current mode from its saved entries, and every field
// without a saved entry from `defaults`. A saved picker choice that `choices`
// no longer offers is dropped; a saved empty selection stays empty.
export function restoreForm(store, defaults, choices) {
  const saved = readSaved(store.mode);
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
    form[name] = days(saved?.getAll(name) ?? defaults[name]);
  form.allow_codeshare = saved
    ? saved.has('allow_codeshare')
    : Boolean(defaults.allow_codeshare);
  form.destinationChanged =
    form.destination.length !== defaults.destination.length ||
    form.destination.some((value) => !defaults.destination.includes(value));
  store.forms[store.mode] = form;
  return form;
}

// The entries the form submits, as `new FormData(form)` would list them.
export function formEntries(form) {
  const entries = fieldOrder.flatMap((name) =>
    [form[name]].flat().map((value) => [name, String(value)]),
  );
  if (form.allow_codeshare) entries.push(['allow_codeshare', 'on']);
  return entries;
}

export function saveForm(store) {
  try {
    localStorage.setItem(
      formKeys[store.mode],
      JSON.stringify(formEntries(store.forms[store.mode])),
    );
  } catch {
    // The form remains usable when storage is blocked or full.
  }
}

// The body of search and estimate requests. Regions and countries go along only once
// the destination differs from, or was changed away from, the configured one.
export function searchFields(form) {
  const fields = {
    start: form.start,
    end: form.end,
    home: [...form.home],
    depart_days: [...form.depart_days],
    return_days: [...form.return_days],
    min_nights: form.min_nights === '' ? null : Number(form.min_nights),
    max_nights: form.max_nights === '' ? null : Number(form.max_nights),
    airline_codes: [...form.airline_codes],
    allow_codeshare: form.allow_codeshare,
  };
  if (form.destinationChanged) {
    fields.regions = form.destination
      .filter((value) => value.startsWith('region:'))
      .map((value) => value.slice(7));
    fields.countries = form.destination
      .filter((value) => value.startsWith('country:'))
      .map((value) => value.slice(8));
  }
  for (const name of timeNames) fields[name] = form[name] || null;
  return fields;
}

function defaultView() {
  return {
    sort: { key: 'price', ascending: true },
    tab: 'pairs',
    selectedOutbound: null,
    // Open `n weitere` folds per panel, by city key.
    folds: { pairs: {}, outbound: {} },
  };
}

export function createStore() {
  return reactive({
    mode: 'roundtrip',
    forms: { oneway: null, roundtrip: emptyForm() },
    runs: { oneway: null, roundtrip: null },
    estimate: null,
    view: defaultView(),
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

export function showRun(store, url, data) {
  store.runs[store.mode] = { url, data, loading: {}, errors: {} };
  store.view = defaultView();
}

export function clearRun(store) {
  store.runs[store.mode] = null;
}

export function applyAnswer(store, url, data) {
  const run = currentRun(store);
  if (!run || run.url !== url || data.revision <= run.data.revision)
    return false;
  run.data = data;
  return true;
}

export function openFolds(store, cityKey) {
  for (const folds of Object.values(store.view.folds)) folds[cityKey] = true;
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

export async function loadMoreForCity(store, cityKey) {
  const started = currentRun(store);
  started.loading[cityKey] = true;
  delete started.errors[cityKey];
  try {
    const answer = await loadMore(started.url, cityKey);
    applyAnswer(store, started.url, answer);
    if (currentRun(store)?.url === started.url) openFolds(store, cityKey);
  } catch (error) {
    started.errors[cityKey] = error.message;
  } finally {
    delete started.loading[cityKey];
  }
}
