import assert from 'node:assert/strict';
import { mock, test } from 'node:test';
import {
  createStore,
  updateEstimate,
} from '../../src/flight_search/web_assets/store.js';

const FIELDS = { type: 'roundtrip', max_nights: 2 };

// Runs `body` with `answer` as fetch and mocked timers.
async function withFetch(answer, body) {
  const original = globalThis.fetch;
  globalThis.fetch = answer;
  mock.timers.enable({ apis: ['setTimeout'] });
  try {
    await body();
  } finally {
    mock.timers.reset();
    globalThis.fetch = original;
  }
}

// Lets the answer of a fetch reach the store.
const settle = () => new Promise((resolve) => setImmediate(resolve));

// A runtime failure of the estimate is no error of the form: its text is the
// server's error, else the fallback of api.js, and it holds no search back.
for (const [failure, answer, message] of [
  [
    'a server error',
    async () =>
      new Response(JSON.stringify({ error: 'Internal boom' }), { status: 500 }),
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
  test(`${failure} of the estimate shows its message and is no input error`, async () => {
    const store = createStore();
    await withFetch(answer, async () => {
      updateEstimate(store, FIELDS);
      mock.timers.tick(300);
      await settle();
    });

    assert.equal(store.estimatePending, false);
    assert.equal(store.answer?.error, message);
    assert.equal(store.answer?.input, false);
    assert.equal(store.answer?.field, null);
  });
}

const answer = (requests) =>
  new Response(JSON.stringify({ requests, over_limit: false }));

// An edit waits for 300 ms without further edits; only the last fields are
// asked for.
test('the estimate waits for 300 ms without edits and asks for the last fields', async () => {
  const sent = [];
  const store = createStore();
  await withFetch(
    async (url, options) => {
      sent.push(JSON.parse(options.body));
      return answer(14);
    },
    async () => {
      updateEstimate(store, { ...FIELDS, max_nights: 3 });
      mock.timers.tick(150);
      updateEstimate(store, { ...FIELDS, max_nights: 4 });
      mock.timers.tick(299);
      assert.deepEqual(sent, []);
      mock.timers.tick(1);
      await settle();
    },
  );

  assert.deepEqual(
    sent.map((fields) => fields.max_nights),
    [4],
  );
  assert.equal(store.estimate?.requests, 14);
});

// The answer to older fields comes after the answer to newer ones: its
// request is aborted, and it does not replace the newer count.
test('a late estimate does not replace the count of newer fields', async () => {
  const pending = [];
  const store = createStore();
  await withFetch(
    (url, options) =>
      new Promise((resolve) =>
        pending.push({
          signal: options.signal,
          resolve: (requests) => resolve(answer(requests)),
        }),
      ),
    async () => {
      updateEstimate(store, { ...FIELDS, max_nights: 2 });
      mock.timers.tick(300);
      updateEstimate(store, { ...FIELDS, max_nights: 3 });
      mock.timers.tick(300);
      assert.equal(pending.length, 2);

      pending[1].resolve(22);
      await settle();
      assert.equal(store.estimate?.requests, 22);
      assert.equal(pending[0].signal.aborted, true);
      pending[0].resolve(11);
      await settle();
    },
  );

  assert.equal(store.estimate?.requests, 22);
});

// The warnings of the shown count concern its mode and destination: an edit
// of another field keeps them while its count is pending, a change of the
// mode or the destination makes them stale until its count answers.
test('a pending estimate makes the shown one stale only for another mode or destination', async () => {
  const store = createStore();
  const shown = { ...FIELDS, countries: ['ES'], dest: [] };
  await withFetch(
    async () => answer(4),
    async () => {
      updateEstimate(store, shown);
      mock.timers.tick(300);
      await settle();
      assert.equal(store.estimateStale, false);

      for (const [edit, stale] of [
        [{ max_nights: 5, start: '2027-01-02' }, false],
        [{ countries: ['GR'] }, true],
        [{ dest: ['LIS'] }, true],
        [{ type: 'oneway' }, true],
      ]) {
        updateEstimate(store, { ...shown, ...edit });
        assert.equal(store.estimatePending, true);
        assert.equal(store.estimateStale, stale, JSON.stringify(edit));
      }
      mock.timers.tick(300);
      await settle();
      assert.equal(store.estimateStale, false);
    },
  );
});
