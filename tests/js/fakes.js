import {
  openDeepSearch,
  openMarketCompare,
  startCityDeepSearch,
  startMarketCompare,
  submitSearch,
} from '../../src/flight_search/web_assets/store.js';

// Fakes the tests of the store share. `t.mock.method(globalThis, 'fetch', …)`
// puts them in place of `fetch` until the end of the test.

// The run `searched` shows, with the id `aaaa`.
export const RUN = '/api/searches/aaaa';

// The server's JSON response.
export const answer = (body, status = 200) =>
  new Response(JSON.stringify(body), { status });

// A response that waits until `release` is called with the answer.
export function held() {
  const { promise: response, resolve: release } = Promise.withResolvers();
  return { response, release };
}

// Lets pending promises and fake fetches settle, also with mocked timers.
export async function settle() {
  for (let round = 0; round < 10; round += 1)
    await new Promise((resolve) => setImmediate(resolve));
}

// The parameters of the address the store writes until the end of the test.
// While `refused()` holds, the browser takes no update.
export function writtenAddress(t, refused = () => false) {
  let address = '';
  // Node has no `history` a mock could replace.
  globalThis.history = {
    replaceState(state, title, url) {
      if (refused()) throw new Error('SecurityError: too many calls');
      address = url;
    },
  };
  t.after(() => delete globalThis.history);
  return () => new URLSearchParams(address);
}

// The result of a round trip without a confirmed pair; `city` is left to
// confirm, under its name in lower case.
export function result(revision, city, changes = {}) {
  return {
    pairs: [],
    pending: { [city.toLowerCase()]: { city, country: 'IT', low: 80 } },
    per_city: 1,
    currency: 'EUR',
    adults: 1,
    outbound_choices: { options: {}, outbound_groups: [] },
    revision,
    ...changes,
  };
}

// Searches with `store` in its mode and lets the server answer `found`, so
// that the run `/api/searches/<id>` shows it. Every other request goes to the
// `fetch` in place before.
export async function searched(
  store,
  found = result(1, 'Rome'),
  id = 'aaaa',
  fields = {},
) {
  const others = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    if (url === '/api/searches') return answer({ id });
    if (url === `/api/searches/${id}`)
      return answer({ status: 'done', result: found, warnings: [] });
    return others(url, options);
  };
  try {
    await submitSearch(store, fields, () => true);
  } finally {
    globalThis.fetch = others;
  }
}

// The jobs of a finished run, its deep searches, its refreshes and its market
// comparison: the browser polls the run while one of them runs.

// The job a refresh gets unless a test says otherwise.
export const JOB = 'job-1';

// The server's answer to the start of a job; a refresh reads its id there.
export const started = (job = JOB, city = 'rome') =>
  answer({ total: 2, job, cities: [city], skipped: [] }, 202);

// What a poll of the run says about the refresh of a city.
export const refreshState = (status, city = 'rome') => ({
  status,
  done: 0,
  total: 2,
  cities: [city],
  skipped: [],
  scope: 'city',
});

// Serves the jobs of the run RUN with mocked timers. Each poll of the run
// waits in `polls`; `estimates` and `cancels` list the requests of a dialog
// and to cancel. `estimate`, `start` and `cancel` answer with the url.
export function serveRun(
  t,
  {
    estimate = () => answer({ choices: [], markets: 1 }),
    start = () => started(),
    cancel = () => answer({ status: 'cancelling' }, 202),
  } = {},
) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const server = { polls: [], estimates: [], cancels: [] };
  t.mock.method(globalThis, 'fetch', async (url, { method } = {}) => {
    if (url === RUN) {
      const poll = held();
      server.polls.push(poll);
      return poll.response;
    }
    if (url.endsWith('/cancel')) {
      server.cancels.push(url);
      return cancel(url);
    }
    if (method === 'POST') return start(url);
    server.estimates.push(url);
    return estimate(url);
  });
  return server;
}

// The answer to a poll of the run RUN with the state of its jobs.
export function runState({
  actions = {},
  refreshes = {},
  comparison = null,
  data = result(1, 'Rome'),
}) {
  return answer({
    status: 'done',
    result: { ...data, actions, refreshes },
    comparison,
    warnings: [],
  });
}

// Answers the waiting poll and lets the pause before the next one pass.
export async function answerPoll(t, server, response) {
  server.polls.shift().release(response);
  await settle();
  t.mock.timers.tick(1000);
  await settle();
}

// The dialog the page shows over the results: of a deep search or of a market
// comparison, or null.
export const openDialog = (store) => store.dialog ?? store.marketDialog;

export async function deepSearch(store, cityKey) {
  await openDeepSearch(store, cityKey, cityKey);
  await startCityDeepSearch(store, { kind: 'all' });
}

export async function compareMarkets(store, fields) {
  await openMarketCompare(store, fields ?? { kind: 'pair', row: 'row' });
  await startMarketCompare(store);
}
