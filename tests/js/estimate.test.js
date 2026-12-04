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
