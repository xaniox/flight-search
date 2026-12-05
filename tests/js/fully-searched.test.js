import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createStore,
  openDeepSearch,
  showRun,
  startCityDeepSearch,
} from '../../src/flight_search/web_assets/store.js';
import * as store from '../../src/flight_search/web_assets/store.js';

// A city card estimates its deep search ahead, once its search is done, with
// the request the dialog sends. A city whose every way has nothing left is
// fully searched: its card offers no deep search. While the estimate is on its
// way or failed, the card offers the deep search and the dialog estimates on
// its own.

const RUN = '/api/searches/aaaa';
const NEWER_RUN = '/api/searches/bbbb';
const LISBON = 'city:PT:lisbon';
const estimateUrl = (run, cityKey = LISBON) =>
  `${run}/cities/${encodeURIComponent(cityKey)}/deep-search`;

const workLeft = [
  { kind: 'next', requests: 2, pairs: 1 },
  { kind: 'all', requests: 6, pairs: 3 },
];
const nothingLeft = [{ kind: 'all', requests: 0, pairs: 0 }];

function result(revision, actions = {}) {
  return {
    pairs: [],
    pending: { [LISBON]: { city: 'Lisbon', country: 'PT', low: 80 } },
    per_city: 1,
    currency: 'EUR',
    outbound_choices: { options: {}, outbound_groups: [] },
    actions,
    revision,
  };
}

const answer = (body, status = 200) =>
  new Response(JSON.stringify(body), { status });

// Replaces `fetch` with `respond(url, method)`, which returns a Response or a
// promise of one, and records every request. `restore` puts `fetch` back.
function fakeFetch(respond) {
  const original = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url, options = {}) => {
    const method = options.method ?? 'GET';
    requests.push({ url, method });
    return respond(url, method);
  };
  return { requests, restore: () => (globalThis.fetch = original) };
}

// A response that waits until its `release` is called with a Response.
function held() {
  let release;
  const response = new Promise((resolve) => (release = resolve));
  return { response, release: (body) => release(body) };
}

const estimatesOf = (requests, run = RUN) =>
  requests.filter(
    ({ url, method }) => url === estimateUrl(run) && method === 'GET',
  );

// Waits for the store's pending promises and timers of zero delay.
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

async function until(condition, what) {
  for (let turn = 0; turn < 200; turn += 1) {
    if (condition()) return;
    await settle();
  }
  assert.fail(`${what} did not happen`);
}

function storeWithRun(url = RUN) {
  const shown = createStore();
  showRun(shown, url, result(1));
  return shown;
}

test('a city is fully searched when every way has neither requests nor pairs left', () => {
  assert.equal(store.fullySearched(nothingLeft), true);
  assert.equal(store.fullySearched([{ kind: 'all', requests: 0 }]), true);
});

test('a city with one way that has work left is not fully searched', () => {
  assert.equal(store.fullySearched(workLeft), false);
  assert.equal(
    store.fullySearched([
      { kind: 'next', requests: 2, pairs: 1 },
      { kind: 'all', requests: 0, pairs: 0 },
    ]),
    false,
  );
  // Pairs left to confirm are work, even without a request.
  assert.equal(
    store.fullySearched([{ kind: 'all', requests: 0, pairs: 2 }]),
    false,
  );
});

test('a city without an estimate is not fully searched', () => {
  assert.equal(store.fullySearched(undefined), false);
  assert.equal(store.fullySearched(null), false);
  assert.equal(store.fullySearched([]), false);
});

test('the estimate ahead is one GET of the dialog endpoint without a kind', async () => {
  const fake = fakeFetch(() => answer({ choices: nothingLeft }));
  try {
    const shown = storeWithRun();
    await Promise.all([
      store.prefetchDeepSearch(shown, LISBON),
      store.prefetchDeepSearch(shown, LISBON),
    ]);
    await store.prefetchDeepSearch(shown, LISBON);

    assert.deepEqual(fake.requests, [{ url: estimateUrl(RUN), method: 'GET' }]);
  } finally {
    fake.restore();
  }
});

test('a city whose ways have nothing left is fully searched after the estimate ahead', async () => {
  const fake = fakeFetch(() => answer({ choices: nothingLeft }));
  try {
    const shown = storeWithRun();
    await store.prefetchDeepSearch(shown, LISBON);

    assert.equal(store.cityFullySearched(shown.runs.roundtrip, LISBON), true);
  } finally {
    fake.restore();
  }
});

test('a city with work left stays open for its deep search after the estimate ahead', async () => {
  const fake = fakeFetch(() => answer({ choices: workLeft }));
  try {
    const shown = storeWithRun();
    await store.prefetchDeepSearch(shown, LISBON);

    assert.equal(store.cityFullySearched(shown.runs.roundtrip, LISBON), false);
  } finally {
    fake.restore();
  }
});

test('while the estimate ahead is on its way, the dialog estimates on its own', async () => {
  const ahead = held();
  const fake = fakeFetch(() =>
    fake.requests.length === 1 ? ahead.response : answer({ choices: workLeft }),
  );
  try {
    const shown = storeWithRun();
    const prefetch = store.prefetchDeepSearch(shown, LISBON);
    await settle();

    assert.equal(store.cityFullySearched(shown.runs.roundtrip, LISBON), false);
    await openDeepSearch(shown, LISBON, 'Lisbon');
    assert.equal(estimatesOf(fake.requests).length, 2);
    assert.deepEqual(shown.dialog.choices, workLeft);

    ahead.release(answer({ choices: workLeft }));
    await prefetch;
  } finally {
    fake.restore();
  }
});

test('a failed estimate ahead leaves the city open and the dialog estimates on its own', async () => {
  const fake = fakeFetch(() =>
    fake.requests.length === 1
      ? answer({ error: 'broken' }, 500)
      : answer({ choices: nothingLeft }),
  );
  try {
    const shown = storeWithRun();
    await assert.doesNotReject(store.prefetchDeepSearch(shown, LISBON));

    assert.equal(store.cityFullySearched(shown.runs.roundtrip, LISBON), false);
    await openDeepSearch(shown, LISBON, 'Lisbon');
    assert.equal(estimatesOf(fake.requests).length, 2);
    assert.deepEqual(shown.dialog.choices, nothingLeft);
  } finally {
    fake.restore();
  }
});

test('an estimate ahead that answers after its run was replaced is discarded', async () => {
  const ahead = held();
  const fake = fakeFetch((url) =>
    url === estimateUrl(RUN) ? ahead.response : answer({ choices: workLeft }),
  );
  try {
    const shown = storeWithRun();
    const prefetch = store.prefetchDeepSearch(shown, LISBON);
    await settle();
    showRun(shown, NEWER_RUN, result(1));
    ahead.release(answer({ choices: nothingLeft }));
    await prefetch;

    assert.equal(store.cityFullySearched(shown.runs.roundtrip, LISBON), false);
  } finally {
    fake.restore();
  }
});

test('a new run fetches the estimate of a city ahead again', async () => {
  const fake = fakeFetch((url) =>
    answer({ choices: url === estimateUrl(RUN) ? workLeft : nothingLeft }),
  );
  try {
    const shown = storeWithRun();
    await store.prefetchDeepSearch(shown, LISBON);
    showRun(shown, NEWER_RUN, result(1));
    await store.prefetchDeepSearch(shown, LISBON);

    assert.equal(estimatesOf(fake.requests, NEWER_RUN).length, 1);
    assert.equal(store.cityFullySearched(shown.runs.roundtrip, LISBON), true);
  } finally {
    fake.restore();
  }
});

test('the end of a city deep search fetches its estimate ahead again', async () => {
  const done = {
    status: 'done',
    result: result(2, {
      [LISBON]: { status: 'done', done: 6, total: 6, new: 2 },
    }),
    warnings: [],
  };
  const fake = fakeFetch((url, method) => {
    if (url === estimateUrl(RUN) && method === 'POST')
      return answer({ total: 6 }, 202);
    if (url === estimateUrl(RUN))
      return answer({
        choices:
          estimatesOf(fake.requests).length === 1 ? workLeft : nothingLeft,
      });
    if (url === RUN) return answer(done);
    return answer({ error: `unexpected ${method} ${url}` }, 500);
  });
  try {
    const shown = storeWithRun();
    await store.prefetchDeepSearch(shown, LISBON);
    assert.equal(store.cityFullySearched(shown.runs.roundtrip, LISBON), false);

    shown.dialog = {
      mode: 'roundtrip',
      url: RUN,
      cityKey: LISBON,
      city: 'Lisbon',
      pair: null,
      choices: workLeft,
    };
    await startCityDeepSearch(shown, workLeft[1]);

    await until(
      () => store.cityFullySearched(shown.runs.roundtrip, LISBON),
      'the estimate after the deep search',
    );
    assert.equal(estimatesOf(fake.requests).length, 2);
  } finally {
    fake.restore();
  }
});
