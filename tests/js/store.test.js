import assert from 'node:assert/strict';
import test from 'node:test';
import {
  applyAnswer,
  createStore,
  openFolds,
  showRun,
  toggleSort,
} from '../../src/flight_search/web_assets/store.js';

const RUN = '/api/searches/aaaa';
const NEWER_RUN = '/api/searches/bbbb';

function result(revision, city) {
  return {
    pairs: [],
    pending: {
      [city.toLowerCase()]: {
        city,
        country: 'IT',
        low: 80,
      },
    },
    per_city: 1,
    currency: 'EUR',
    outbound_choices: {
      options: {},
      outbound_groups: [],
    },
    revision,
  };
}

test('the store discards an answer whose revision is not newer', () => {
  const store = createStore();
  const shown = result(3, 'Rome');
  showRun(store, RUN, shown);
  const equal = applyAnswer(store, RUN, result(3, 'Lisbon'));
  const lower = applyAnswer(store, RUN, result(2, 'Palma'));
  const run = store.runs.roundtrip;

  assert.equal(equal, false);
  assert.equal(lower, false);
  assert.equal(run.url, RUN);
  assert.deepEqual(run.data, result(3, 'Rome'));
});

test('the store accepts an answer with a higher revision', () => {
  const store = createStore();
  showRun(store, RUN, result(3, 'Rome'));
  const accepted = applyAnswer(store, RUN, result(4, 'Lisbon'));
  const run = store.runs.roundtrip;

  assert.equal(accepted, true);
  assert.equal(run.url, RUN);
  assert.deepEqual(run.data, result(4, 'Lisbon'));
});

test('the store discards a late answer of an older run', () => {
  const store = createStore();
  showRun(store, RUN, result(1, 'Rome'));
  showRun(store, NEWER_RUN, result(1, 'Palma'));
  const accepted = applyAnswer(store, RUN, result(5, 'Lisbon'));
  const run = store.runs.roundtrip;

  assert.equal(accepted, false);
  assert.equal(run.url, NEWER_RUN);
  assert.deepEqual(run.data, result(1, 'Palma'));
});

test('showing a new run resets the view and the loading cities', () => {
  const store = createStore();
  showRun(store, RUN, result(1, 'Rome'));

  assert.deepEqual(store.view.sort, { key: 'price', ascending: true });
  assert.equal(store.view.tab, 'pairs');
  assert.equal(store.view.selectedOutbound, null);

  store.view.sort = { key: 'travel', ascending: false };
  store.view.tab = 'outbound';
  store.view.selectedOutbound = 'some-option-id';
  openFolds(store, 'rome');
  store.runs.roundtrip.loading.rome = true;
  store.runs.roundtrip.errors = { rome: 'Load failed' };
  showRun(store, NEWER_RUN, result(1, 'Rome'));

  assert.deepEqual(store.view.sort, { key: 'price', ascending: true });
  assert.equal(store.view.tab, 'pairs');
  assert.equal(store.view.selectedOutbound, null);
  assert.deepEqual(store.view.folds, { pairs: {}, outbound: {} });
  assert.equal(store.runs.roundtrip.url, NEWER_RUN);
  assert.deepEqual(store.runs.roundtrip.loading, {});
  assert.deepEqual(store.runs.roundtrip.errors, {});
});

test('toggling the active sort key reverses it and a different key starts ascending', () => {
  const store = createStore();
  const seen = ['price', 'price', 'stops', 'stops', 'travel', 'price'].map(
    (key) => {
      toggleSort(store, key);
      return { ...store.view.sort };
    },
  );

  assert.deepEqual(seen, [
    { key: 'price', ascending: false },
    { key: 'price', ascending: true },
    { key: 'stops', ascending: true },
    { key: 'stops', ascending: false },
    { key: 'travel', ascending: true },
    { key: 'price', ascending: true },
  ]);
});
