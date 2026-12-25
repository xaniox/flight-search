import assert from 'node:assert/strict';
import test from 'node:test';
import * as storeModule from '../../src/flight_search/web_assets/store.js';
import {
  cancelCityDeepSearch,
  cancelMarketCompare,
  cityFullySearched,
  createStore,
  currentRun,
  emptyForm,
  openDeepSearch,
  prefetchDeepSearch,
  searchFields,
  startCityDeepSearch,
  submitSearch,
} from '../../src/flight_search/web_assets/store.js';
import {
  JOB,
  RUN,
  answer,
  answerPoll,
  compareMarkets,
  deepSearch,
  held,
  openDialog,
  refreshState,
  result,
  runState,
  searched,
  serveRun,
  settle,
  started,
} from './fakes.js';

// Searches, deep searches, refreshes and market comparisons as the page runs them: it
// starts them through the store, the fake server answers. The dialog of a
// market comparison is in market-compare.test.js.

const NEWER_RUN = '/api/searches/bbbb';

const refresh = (store, city) =>
  storeModule.startRefresh(store, 'city', { city });

test('a new search starts with a fresh view and without the loading cities and errors of the old run', async (t) => {
  serveRun(t, {
    start: (url) =>
      url.includes('/lisbon/')
        ? held().response
        : answer({ error: 'broken' }, 500),
  });
  const store = createStore();
  const copy = () => JSON.parse(JSON.stringify(store.view));
  await searched(store);
  const fresh = copy();

  store.view.sort = { key: 'travel', ascending: false };
  store.view.tab = 'outbound';
  store.view.selectedOutbound = 'some-option-id';
  store.view.selectedReturn = 'some-return-id';
  store.view.folds.pairs.rome = true;
  store.view.combinations['ROM|2027-03-26|2027-03-28'] = { open: true };
  store.view.revealed.rome = true;
  store.view.matrix.page = 1;
  for (const [name, value] of Object.entries(copy()))
    assert.notDeepEqual(value, fresh[name], `${name} is not changed above`);
  await deepSearch(store, 'rome');
  deepSearch(store, 'lisbon');
  await settle();
  const old = currentRun(store);
  assert.deepEqual(old.errors, { rome: 'broken' });
  assert.deepEqual(old.loading, { lisbon: true });

  await searched(store, result(1, 'Rome'), 'bbbb');

  const run = currentRun(store);
  assert.equal(run.url, NEWER_RUN);
  assert.deepEqual(copy(), fresh);
  assert.deepEqual(run.loading, {});
  assert.deepEqual(run.errors, {});
});

// A rejected search start (400) marks the field it names and holds the search
// back. The rejection belongs to the fields of its request: once the form
// holds other fields, a late answer marks nothing.
for (const [form, edit, field] of [
  ['the unchanged form', {}, 'start'],
  ['a form changed since', { start: '2027-03-20' }, undefined],
]) {
  test(`a rejected search start marks ${field ? 'the' : 'no'} field of ${form}`, async (t) => {
    const start = held();
    t.mock.method(globalThis, 'fetch', () => start.response);
    const store = createStore();
    store.forms.roundtrip = { ...emptyForm(), start: '2020-01-01' };

    const fields = searchFields(store.forms.roundtrip);
    const search = submitSearch(store, fields, () => true);
    Object.assign(store.forms.roundtrip, edit);
    start.release(answer({ error: 'Choose a date.', field: 'start' }, 400));
    await search;

    assert.equal(store.answer?.field, field);
    assert.equal(store.answer?.searched, field && true);
    assert.equal(store.statuses.roundtrip.shown, false);
  });
}

// A job the browser cancels because it leaves it behind is asked no more:
// its end shows at the next job end or page load.
test('a run replaced by a search of the other mode is not polled after its cancel', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let cancelled = false;
  let pollsAfterCancel = 0;
  const ids = ['aaaa', 'bbbb'];
  t.mock.method(globalThis, 'fetch', async (url, options = {}) => {
    if (url === '/api/searches') return answer({ id: ids.shift() });
    if (url === `${RUN}/cancel`) {
      cancelled = true;
      return answer({ status: 'cancelling' });
    }
    if (options.signal?.aborted) throw new DOMException('', 'AbortError');
    if (url === RUN) {
      if (!cancelled) return answer({ status: 'running', total: 0 });
      pollsAfterCancel += 1;
      return answer({ status: 'cancelled' });
    }
    return answer({
      status: 'done',
      result: { ...result(1, 'Rome'), actions: {} },
      warnings: [],
    });
  });
  const store = createStore();
  store.mode = 'oneway';
  const first = submitSearch(store, {}, () => true);
  await settle();
  store.mode = 'roundtrip';
  const second = submitSearch(store, {}, () => true);
  await settle();
  for (let tick = 0; tick < 3; tick += 1) {
    t.mock.timers.tick(350);
    await settle();
  }
  await Promise.all([first, second]);

  assert.equal(cancelled, true);
  assert.equal(pollsAfterCancel, 0);
  // The aborted run counts no end, the run replacing it does.
  assert.equal(store.endedJobs, 1);
});

test('three failed polls end the running comparison, deep search and refresh as errors', async (t) => {
  const server = serveRun(t);
  const store = createStore();
  await searched(store);
  await deepSearch(store, 'rome');
  await refresh(store, 'lisbon');
  await compareMarkets(store);
  const before = store.endedJobs;

  for (let failed = 0; failed < 3; failed += 1)
    await answerPoll(t, server, Promise.reject(new Error('network down')));

  const { comparison, actions, refreshes } = currentRun(store);
  assert.equal(comparison.status, 'error');
  assert.match(comparison.error, /could not be loaded/);
  assert.equal(actions.rome.status, 'error');
  assert.equal(refreshes[JOB].status, 'error');
  assert.match(refreshes[JOB].error, /could not be loaded/);
  assert.equal(store.endedJobs, before + 3);
  assert.deepEqual(server.polls, []);
});

// `url` with `/cancel` ends the job, `state` is what a poll of the run says about it.
const RUN_JOBS = [
  {
    job: 'deep search',
    url: `${RUN}/cities/rome/deep-search`,
    state: (status) => ({ actions: { rome: { status } } }),
    start: (store) => deepSearch(store, 'rome'),
    cancel: (store) => cancelCityDeepSearch(currentRun(store), 'rome'),
    shownError: (store) => currentRun(store).actions.rome.error,
  },
  {
    job: 'refresh',
    url: `${RUN}/refreshes/${JOB}`,
    state: (status) => ({ refreshes: { [JOB]: refreshState(status) } }),
    start: (store) => refresh(store, 'rome'),
    cancel: (store) => storeModule.cancelRefresh(currentRun(store), JOB),
    shownError: (store) => currentRun(store).refreshes[JOB].error,
  },
  {
    job: 'market comparison',
    url: `${RUN}/market-comparison`,
    state: (status) => ({ comparison: { status } }),
    start: compareMarkets,
    cancel: (store) => cancelMarketCompare(store),
    shownError: (store) => openDialog(store).error,
  },
];

test('the results of a deep search show in its run, and a late poll of a replaced run changes nothing', async (t) => {
  const server = serveRun(t);
  const store = createStore();
  await searched(store);
  await deepSearch(store, 'rome');
  const running = { rome: { status: 'running' } };
  await answerPoll(
    t,
    server,
    runState({ actions: running, data: result(2, 'Lisbon') }),
  );

  assert.partialDeepStrictEqual(currentRun(store).data, result(2, 'Lisbon'));

  await searched(store, result(1, 'Palma'), 'bbbb');
  const ended = store.endedJobs;
  const done = { rome: { status: 'done', new: 1 } };
  await answerPoll(
    t,
    server,
    runState({ actions: done, data: result(3, 'Oslo') }),
  );

  const run = currentRun(store);
  assert.equal(run.url, NEWER_RUN);
  assert.deepEqual(run.data, result(1, 'Palma'));
  assert.deepEqual(run.actions, {});
  assert.deepEqual(store.view.folds, { pairs: {}, outbound: {} });
  assert.equal(store.endedJobs, ended);
});

test('a poll sent before a comparison started again does not end the new one', async (t) => {
  const comparison = (status, second) => ({
    status,
    started_at: `2026-12-05T10:00:0${second}+00:00`,
  });
  const starts = [comparison('running', 0), comparison('running', 2)];
  const server = serveRun(t, {
    start: (url) =>
      answer(url.endsWith('/market-comparison') ? starts.shift() : {}),
  });
  const store = createStore();
  await searched(store);
  // The deep search keeps the polls going after the first comparison ended.
  const actions = { rome: { status: 'running' } };
  await deepSearch(store, 'rome');
  await compareMarkets(store);
  const ended = runState({ actions, comparison: comparison('done', 0) });
  await answerPoll(t, server, ended.clone());
  assert.equal(currentRun(store).comparison.status, 'done');

  await compareMarkets(store);
  await answerPoll(t, server, ended);
  assert.equal(currentRun(store).comparison.status, 'running');

  await answerPoll(
    t,
    server,
    runState({ actions, comparison: comparison('done', 2) }),
  );
  assert.equal(currentRun(store).comparison.status, 'done');
});

// The answer left the server before the start of Lisbon: it does not know the
// city yet, or shows the end of its earlier deep search.
for (const [scenario, earlier] of [
  ['the first deep search', {}],
  ['a repeated deep search', { lisbon: { status: 'done', new: 1 } }],
]) {
  test(`a poll sent before ${scenario} of a city does not end it`, async (t) => {
    const server = serveRun(t);
    const store = createStore();
    await searched(store);
    if (earlier.lisbon) {
      await deepSearch(store, 'lisbon');
      await answerPoll(t, server, runState({ actions: earlier }));
    }
    await deepSearch(store, 'rome');
    await deepSearch(store, 'lisbon');
    const rome = { status: 'done', new: 2 };
    await answerPoll(t, server, runState({ actions: { ...earlier, rome } }));

    const { actions } = currentRun(store);
    assert.deepEqual(actions.rome, rome);
    assert.equal(actions.lisbon.status, 'running');

    const lisbon = { status: 'done', new: 3 };
    await answerPoll(t, server, runState({ actions: { rome, lisbon } }));
    assert.deepEqual(currentRun(store).actions, { rome, lisbon });
  });
}

test('a poll sent before the refresh of a second city does not end it', async (t) => {
  const starts = [started('job-1', 'rome'), started('job-2', 'lisbon')];
  const server = serveRun(t, { start: () => starts.shift() });
  const store = createStore();
  await searched(store);
  await refresh(store, 'rome');
  await refresh(store, 'lisbon');
  const rome = refreshState('done', 'rome');
  await answerPoll(t, server, runState({ refreshes: { 'job-1': rome } }));

  const { refreshes } = currentRun(store);
  assert.deepEqual(refreshes['job-1'], rome);
  assert.partialDeepStrictEqual(refreshes['job-2'], {
    status: 'running',
    total: 2,
    cities: ['lisbon'],
  });

  const both = { 'job-1': rome, 'job-2': refreshState('done', 'lisbon') };
  await answerPoll(t, server, runState({ refreshes: both }));
  assert.deepEqual(currentRun(store).refreshes, both);
  assert.deepEqual(server.polls, []);
});

test('a refused refresh returns the reason of the server and is no job', async (t) => {
  const error = 'A deep search or refresh of this city is running.';
  const server = serveRun(t, { start: () => answer({ error }, 409) });
  const store = createStore();
  await searched(store);

  assert.equal(await refresh(store, 'rome'), error);

  await settle();
  assert.deepEqual(currentRun(store).refreshes, {});
  assert.deepEqual(server.polls, []);
});

// The estimate reads the cache, so its answer holds until the prices of the
// run change.
test('the requests of a refresh are estimated once per city and result', async (t) => {
  const counts = { requests: 3, over_limit: false };
  const server = serveRun(t, { estimate: () => answer(counts) });
  const store = createStore();
  await searched(store);
  const estimate = async (city) => {
    const cost = storeModule.refreshCost(store, 'city', { city });
    await settle();
    return cost;
  };
  const asked = () =>
    server.estimates.filter((url) => url.startsWith(`${RUN}/refresh?`));
  const url = (city) => `${RUN}/refresh?scope=city&city=${city}`;

  const together = await Promise.all([estimate('rome'), estimate('rome')]);
  assert.deepEqual(
    [...together, await estimate('rome')],
    Array(3).fill({ ...counts, error: null }),
  );
  await estimate('lisbon');
  assert.deepEqual(asked(), [url('rome'), url('lisbon')]);

  await refresh(store, 'rome');
  const refreshes = { [JOB]: refreshState('done') };
  await answerPoll(t, server, runState({ refreshes, data: result(2, 'Rome') }));
  await estimate('rome');
  assert.deepEqual(asked(), [url('rome'), url('lisbon'), url('rome')]);
});

test('a started deep search counts against the total the server answered, not its estimate', async (t) => {
  const estimated = { kind: 'all', requests: 96, pairs: 3 };
  serveRun(t, {
    start: () => answer({ total: 6 }, 202),
    estimate: () => answer({ choices: [estimated] }),
  });
  const store = createStore();
  await searched(store);
  await openDeepSearch(store, 'rome', 'Rome');
  await startCityDeepSearch(store, openDialog(store).choices[0]);

  assert.partialDeepStrictEqual(currentRun(store).actions.rome, {
    status: 'running',
    done: 0,
    total: 6,
  });
});

test('failed polls between answered ones do not end the watch of a deep search', async (t) => {
  const server = serveRun(t);
  const store = createStore();
  await searched(store);
  await deepSearch(store, 'rome');
  for (const rome of [{ status: 'running' }, { status: 'done', new: 2 }]) {
    for (let failed = 0; failed < 2; failed += 1)
      await answerPoll(t, server, Promise.reject(new Error('network down')));
    await answerPoll(t, server, runState({ actions: { rome } }));

    assert.deepEqual(currentRun(store).actions.rome, rome);
  }
});

test('a failed new search leaves the deep search of the shown run watched', async (t) => {
  const server = serveRun(t, {
    start: (url) =>
      url === '/api/searches'
        ? answer({ error: 'broken' }, 500)
        : answer({ total: 2 }, 202),
  });
  const store = createStore();
  await searched(store);
  await deepSearch(store, 'rome');
  await submitSearch(store, {}, () => true);
  assert.equal(store.statuses.roundtrip.note, 'broken');

  const rome = { status: 'done', new: 2 };
  await answerPoll(t, server, runState({ actions: { rome } }));

  assert.deepEqual(currentRun(store).actions.rome, rome);
  assert.deepEqual(server.cancels, []);
});

// The menu asks for the status again (`main.js` watches `endedJobs`) after
// each search, deep search and market comparison the browser sees end.
for (const [scenario, start, status, ended] of [
  ['that is done', { id: 'aaaa' }, 'done', 1],
  ['that fails', { id: 'aaaa' }, 'error', 1],
  ['that is cancelled', { id: 'aaaa' }, 'cancelled', 1],
  ['the server does not start', { error: 'broken' }, null, 0],
]) {
  test(`a search ${scenario} counts ${ended} ended jobs`, async (t) => {
    t.mock.method(globalThis, 'fetch', async (url) =>
      url === '/api/searches'
        ? answer(start, start.id ? 202 : 500)
        : answer({
            status,
            error: 'Google failed.',
            result: result(1, 'Rome'),
            warnings: [],
          }),
    );
    const store = createStore();

    await submitSearch(store, {}, () => true);

    assert.equal(store.endedJobs, ended);
  });
}

for (const { job, start, state, url, cancel, shownError } of RUN_JOBS) {
  test(`a cancelled ${job} counts once as an ended job`, async (t) => {
    const server = serveRun(t);
    const store = createStore();
    await searched(store);
    const before = store.endedJobs;
    // Another deep search keeps the polls going after the job ended.
    await deepSearch(store, 'lisbon');
    await start(store);
    const polled = (status) => {
      const { actions, ...others } = state(status);
      const lisbon = { status: 'running' };
      return runState({ actions: { ...actions, lisbon }, ...others });
    };

    await answerPoll(t, server, polled('running'));
    assert.equal(store.endedJobs, before);
    await answerPoll(t, server, polled('cancelled'));
    assert.equal(store.endedJobs, before + 1);
    await answerPoll(t, server, polled('cancelled'));
    assert.equal(store.endedJobs, before + 1);
  });

  test(`cancelling a ${job} that just ended shows no error`, async (t) => {
    const server = serveRun(t, {
      cancel: () => answer({ error: 'Nothing is running.' }, 409),
    });
    const store = createStore();
    await searched(store);
    await start(store);

    await cancel(store);

    assert.deepEqual(server.cancels, [`${url}/cancel`]);
    assert.equal(shownError(store), undefined);
  });

  // An unseen job would go on sending requests to Google (ADR 0005).
  test(`a running ${job} left behind by a new run is cancelled and not polled`, async (t) => {
    const server = serveRun(t);
    const store = createStore();
    await searched(store);
    await start(store);
    await answerPoll(t, server, runState(state('running')));

    await searched(store, result(1, 'Palma'), 'bbbb');
    // The answer to the poll that was on its way.
    await answerPoll(t, server, runState(state('running')));

    assert.deepEqual(server.polls, []);
    assert.deepEqual(server.cancels, [`${url}/cancel`]);
    // Only the two searches ended.
    assert.equal(store.endedJobs, 2);
  });

  test(`a ${job} started while its run was replaced is cancelled and not polled`, async (t) => {
    const answered = held();
    const server = serveRun(t, { start: () => answered.response });
    const store = createStore();
    await searched(store);

    const starting = start(store);
    await settle();
    await searched(store, result(1, 'Palma'), 'bbbb');
    assert.deepEqual(server.cancels, []);
    answered.release(started());
    await starting;
    await settle();

    assert.deepEqual(server.polls, []);
    assert.deepEqual(server.cancels, [`${url}/cancel`]);
    // Only the two searches ended.
    assert.equal(store.endedJobs, 2);
  });
}

// A city card estimates its deep search ahead, once its search is done, with
// the request the dialog sends. A city whose every way has nothing left is
// fully searched: its card offers no deep search.

const LISBON = 'city:PT:lisbon';
const LISBON_ESTIMATE = `${RUN}/cities/city%3APT%3Alisbon/deep-search`;
const workLeft = [
  { kind: 'next', requests: 2, pairs: 1 },
  { kind: 'all', requests: 6, pairs: 3 },
];
const nothingLeft = [{ kind: 'all', requests: 0, pairs: 0 }];
const lisbonSearched = (store) => cityFullySearched(currentRun(store), LISBON);

for (const [scenario, choices, searchedOut] of [
  ['every way has neither requests nor pairs left', nothingLeft, true],
  ['the only way names no pairs', [{ kind: 'all', requests: 0 }], true],
  ['one of its ways has work left', [workLeft[0], nothingLeft[0]], false],
  ['pairs are left without a request', [{ requests: 0, pairs: 2 }], false],
  ['its estimate lists no way', [], false],
]) {
  test(`a city is ${searchedOut ? '' : 'not '}fully searched when ${scenario}`, async (t) => {
    serveRun(t, { estimate: () => answer({ choices }) });
    const store = createStore();
    await searched(store);
    await prefetchDeepSearch(store, LISBON);

    assert.equal(lisbonSearched(store), searchedOut);
  });
}

for (const [scenario, ahead] of [
  ['is on its way', () => held().response],
  ['failed', () => answer({ error: 'broken' }, 500)],
]) {
  test(`while the estimate ahead ${scenario}, it is not asked again and the dialog estimates on its own`, async (t) => {
    const server = serveRun(t, {
      estimate: () =>
        server.estimates.length === 1
          ? ahead()
          : answer({ choices: nothingLeft }),
    });
    const store = createStore();
    await searched(store);
    prefetchDeepSearch(store, LISBON);
    prefetchDeepSearch(store, LISBON);
    await settle();

    assert.equal(lisbonSearched(store), false);
    assert.deepEqual(server.estimates, [LISBON_ESTIMATE]);

    await openDeepSearch(store, LISBON, 'Lisbon');
    assert.deepEqual(openDialog(store).choices, nothingLeft);
  });
}

test('each run estimates its cities ahead on its own, and a late estimate of the old run is discarded', async (t) => {
  const ahead = held();
  serveRun(t, {
    estimate: (url) =>
      url === LISBON_ESTIMATE
        ? ahead.response
        : answer({ choices: nothingLeft }),
  });
  const store = createStore();
  await searched(store);
  const late = prefetchDeepSearch(store, LISBON);
  await settle();
  await searched(store, result(1, 'Rome'), 'bbbb');
  ahead.release(answer({ choices: nothingLeft }));
  await late;
  assert.equal(lisbonSearched(store), false);

  await prefetchDeepSearch(store, LISBON);
  assert.equal(lisbonSearched(store), true);
});

test('the end of a city deep search fetches its estimate ahead again', async (t) => {
  let choices = workLeft;
  const server = serveRun(t, { estimate: () => answer({ choices }) });
  const store = createStore();
  await searched(store);
  await prefetchDeepSearch(store, LISBON);
  await deepSearch(store, LISBON);
  assert.equal(lisbonSearched(store), false);

  choices = nothingLeft;
  const actions = { [LISBON]: { status: 'done', new: 2 } };
  await answerPoll(t, server, runState({ actions }));

  assert.equal(lisbonSearched(store), true);
});
