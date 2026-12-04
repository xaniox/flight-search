import assert from 'node:assert/strict';
import { mock, test } from 'node:test';
import {
  createStore,
  emptyForm,
  formLink,
  saveForm,
  searchFields,
  submitSearch,
} from '../../src/flight_search/web_assets/store.js';

// The address mirrors the form; after Search flights it holds the search,
// also when Safari refuses replaceState after more than 100 calls in 10 s
// (LOG-DECISION-48, LOG-DECISION-127).

// Runs `body` with a history that refuses replaceState while `refusing()` is
// true, a start POST that never answers and mocked timers; returns the
// address the history holds afterwards.
async function withHistory(refusing, body) {
  const address = { search: '?mode=roundtrip&start=2020-01-01' };
  const originals = { history: globalThis.history, fetch: globalThis.fetch };
  globalThis.history = {
    replaceState(state, title, url) {
      if (refusing()) throw new Error('SecurityError: too many calls');
      address.search = url;
    },
  };
  globalThis.fetch = () => new Promise(() => {});
  mock.timers.enable({ apis: ['setTimeout'] });
  try {
    await body();
  } finally {
    mock.timers.reset();
    for (const [name, value] of Object.entries(originals)) {
      if (value === undefined) delete globalThis[name];
      else globalThis[name] = value;
    }
  }
  return address.search;
}

function storeWithForm() {
  const store = createStore();
  store.forms.roundtrip = { ...emptyForm(), start: '2027-03-20' };
  return store;
}

const search = (store) =>
  submitSearch(store, searchFields(store.forms.roundtrip), () => true);

test('Search flights writes the address anew', async () => {
  const store = storeWithForm();
  const address = await withHistory(
    () => false,
    async () => {
      search(store);
    },
  );

  assert.equal(address, formLink(store.forms.roundtrip, 'roundtrip'));
});

test('a refused address update is repeated once the browser takes it', async () => {
  const store = storeWithForm();
  let refusing = true;
  const address = await withHistory(
    () => refusing,
    async () => {
      saveForm(store);
      search(store);
      refusing = false;
      mock.timers.tick(10_000);
    },
  );

  assert.equal(address, formLink(store.forms.roundtrip, 'roundtrip'));
});
