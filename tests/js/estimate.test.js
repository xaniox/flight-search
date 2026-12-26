import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  createStore,
  updateEstimate,
} from '../../src/flight_search/web_assets/store.js';
import { answer, held, settle } from './fakes.js';

const FIELDS = { mode: 'roundtrip', max_nights: 2 };

// Replaces `fetch` with `respond` and mocks the timers.
function fakeFetch(t, respond) {
  t.mock.method(globalThis, 'fetch', respond);
  t.mock.timers.enable({ apis: ['setTimeout'] });
}

// A runtime failure of the estimate is no error of the form: its text is the
// server's error, else the fallback of api.js, and it holds no search back.
for (const [failure, respond, message] of [
  [
    'a server error',
    async () => answer({ error: 'Internal boom' }, 500),
    'Internal boom',
  ],
  [
    'a network error',
    async () => {
      throw new TypeError('fetch failed');
    },
    'The number of requests could not be estimated.',
  ],
]) {
  test(`${failure} of the estimate shows its message and is no input error`, async (t) => {
    const store = createStore();
    fakeFetch(t, respond);
    updateEstimate(store, FIELDS);
    t.mock.timers.tick(300);
    await settle();

    assert.equal(store.estimatePending, false);
    assert.equal(store.answer?.error, message);
    assert.equal(store.answer?.input, false);
    assert.equal(store.answer?.field, null);
  });
}

const count = (requests) => answer({ requests, over_limit: false });

// An edit waits for 300 ms without further edits; only the last fields are
// asked for.
test('the estimate waits for 300 ms without edits and asks for the last fields', async (t) => {
  const sent = [];
  const store = createStore();
  fakeFetch(t, async (url, options) => {
    sent.push(JSON.parse(options.body));
    return count(14);
  });
  updateEstimate(store, { ...FIELDS, max_nights: 3 });
  t.mock.timers.tick(150);
  updateEstimate(store, { ...FIELDS, max_nights: 4 });
  t.mock.timers.tick(299);
  assert.deepEqual(sent, []);
  t.mock.timers.tick(1);
  await settle();

  assert.deepEqual(
    sent.map((fields) => fields.max_nights),
    [4],
  );
  assert.equal(store.estimate?.requests, 14);
});

// The answer to older fields comes after the answer to newer ones: its
// request is aborted, and it does not replace the newer count.
test('a late estimate does not replace the count of newer fields', async (t) => {
  const pending = [];
  const store = createStore();
  fakeFetch(t, (url, options) => {
    const { response, release } = held();
    pending.push({ signal: options.signal, release });
    return response;
  });
  updateEstimate(store, { ...FIELDS, max_nights: 2 });
  t.mock.timers.tick(300);
  updateEstimate(store, { ...FIELDS, max_nights: 3 });
  t.mock.timers.tick(300);
  assert.equal(pending.length, 2);

  pending[1].release(count(22));
  await settle();
  assert.equal(store.estimate?.requests, 22);
  assert.equal(pending[0].signal.aborted, true);
  pending[0].release(count(11));
  await settle();

  assert.equal(store.estimate?.requests, 22);
});

// The warnings of the shown count concern its mode and destination: an edit
// of another field keeps them while its count is pending, a change of the
// mode or the destination makes them stale until its count answers.
test('a pending estimate makes the shown one stale only for another mode or destination', async (t) => {
  const store = createStore();
  const shown = { ...FIELDS, countries: ['ES'], dest: [] };
  fakeFetch(t, async () => count(4));
  updateEstimate(store, shown);
  t.mock.timers.tick(300);
  await settle();
  assert.equal(store.estimateStale, false);

  for (const [edit, stale] of [
    [{ max_nights: 5, start: '2027-01-02' }, false],
    [{ countries: ['GR'] }, true],
    [{ dest: ['LIS'] }, true],
    [{ mode: 'oneway' }, true],
  ]) {
    updateEstimate(store, { ...shown, ...edit });
    assert.equal(store.estimatePending, true);
    assert.equal(store.estimateStale, stale, JSON.stringify(edit));
  }
  t.mock.timers.tick(300);
  await settle();
  assert.equal(store.estimateStale, false);
});
