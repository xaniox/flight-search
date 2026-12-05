import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createStore,
  emptyForm,
  searchFields,
  submitSearch,
} from '../../src/flight_search/web_assets/store.js';

// A rejected search start (400) marks the field it names and holds the search
// back (design note P2 §5). The rejection belongs to the fields of its
// request: once the form holds other fields, a late answer marks nothing.

// Starts a search of the form of `store` whose start POST waits; `edit`
// changes the form before the 400 naming `start` arrives.
async function rejectedStart(store, edit) {
  let answer;
  const original = globalThis.fetch;
  globalThis.fetch = () =>
    new Promise((resolve) => {
      answer = () =>
        resolve(
          new Response(
            JSON.stringify({ error: 'Choose a date.', field: 'start' }),
            { status: 400 },
          ),
        );
    });
  try {
    const search = submitSearch(
      store,
      searchFields(store.forms.roundtrip),
      () => true,
    );
    edit(store.forms.roundtrip);
    answer();
    await search;
  } finally {
    globalThis.fetch = original;
  }
}

function storeWithForm() {
  const store = createStore();
  store.forms.roundtrip = { ...emptyForm(), start: '2020-01-01' };
  return store;
}

test('a rejected search start marks the field of the unchanged form', async () => {
  const store = storeWithForm();
  await rejectedStart(store, () => {});

  assert.equal(store.answer?.field, 'start');
  assert.equal(store.answer?.searched, true);
  assert.equal(store.statuses.roundtrip.shown, false);
});

test('a late rejection of a search start marks no field of a changed form', async () => {
  const store = storeWithForm();
  await rejectedStart(store, (form) => {
    form.start = '2027-03-20';
  });

  assert.equal(store.answer, null);
  assert.equal(store.statuses.roundtrip.shown, false);
});
