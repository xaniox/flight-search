import { reactive } from './vendor/vue.esm-browser.prod.js';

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
    runs: { oneway: null, roundtrip: null },
    view: defaultView(),
  });
}

export const store = createStore();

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
