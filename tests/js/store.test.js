import assert from 'node:assert/strict';
import test, { mock } from 'node:test';
import {
  applyAnswer,
  bookingLink,
  createStore,
  destinationPick,
  formLink,
  linkedForm,
  openFolds,
  openMarketCompare,
  pickedDestination,
  reopenMarketCompare,
  restoreForm,
  sameComparisonTarget,
  searchFields,
  setMarketCompareAdults,
  setMarketCompareThorough,
  showRun,
  startCityDeepSearch,
  startMarketCompare,
  submitSearch,
  takeState,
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

test('a poll ignores an older terminal comparison while a fresh one runs', () => {
  const store = createStore();
  const state = { ...result(1, 'Rome'), actions: {} };
  showRun(store, RUN, state);
  const run = store.runs.roundtrip;
  run.warnings = null;
  run.comparison = {
    status: 'running',
    started_at: '2026-12-05T10:00:02+00:00',
    markets: [],
  };

  takeState(
    store,
    run,
    'roundtrip',
    {
      result: state,
      warnings: [],
      comparison: {
        status: 'done',
        started_at: '2026-12-05T10:00:00+00:00',
        markets: [],
      },
    },
    5,
  );
  assert.equal(run.comparison.status, 'running');

  takeState(
    store,
    run,
    'roundtrip',
    {
      result: state,
      warnings: [],
      comparison: {
        status: 'done',
        started_at: '2026-12-05T10:00:02+00:00',
        markets: [],
      },
    },
    6,
  );
  assert.equal(run.comparison.status, 'done');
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

// The chosen return flight lives beside the chosen
// outbound flight in the view of each mode.
test('a new run starts without a chosen return flight', () => {
  const store = createStore();
  showRun(store, RUN, result(1, 'Rome'));

  assert.equal(store.view.selectedReturn, null);

  store.view.selectedReturn = 'some-return-id';
  showRun(store, NEWER_RUN, result(1, 'Rome'));

  assert.equal(store.view.selectedReturn, null);
});

// The round-trip link of a combination asks the run
// for the booking of both flights, by their ids.
test('the round-trip link of a combination names the run and both flight ids', () => {
  assert.equal(
    bookingLink(RUN, 'out-1105', 'ret-0825'),
    `${RUN}/booking?outbound=out-1105&return=ret-0825`,
  );
});

// The chosen combination and the open
// list of each date pair live in the view, fresh for each run.
test('a new run starts without chosen or opened combinations', () => {
  const store = createStore();
  showRun(store, RUN, result(1, 'Rome'));

  assert.deepEqual(store.view.combinations, {});

  store.view.combinations['ROM|2027-03-26|2027-03-28'] = {
    open: true,
    chosen: 'cia-out:fco-ret',
  };
  showRun(store, NEWER_RUN, result(1, 'Rome'));

  assert.deepEqual(store.view.combinations, {});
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

// The shareable link and the saved form share one format: `?mode=<mode>&` plus
// the fields under the names of the CLI options in snake_case, lists separated
// by commas, empty fields left out; a missing field is empty. Opening a link
// restores the same form through restoreForm. The form, the request body and
// the defaults of /api/catalogs use the names of the link, and the form holds
// the destination as the three lists region, countries and dest.

const DEFAULTS = {
  origin: ['FRA'],
  region: ['europe'],
  countries: [],
  dest: [],
  airlines: [],
  start: '2027-03-19',
  end: '2027-04-04',
  min_nights: 2,
  max_nights: 2,
  depart_after: '06:00',
  depart_before: null,
  return_depart_after: null,
  return_arrive_before: null,
  depart_days: ['fri'],
  return_days: ['sun'],
  allow_codeshare: true,
};
const CHOICES = {
  origin: ['BCN', 'FRA', 'MUC'],
  region: ['europe', 'weekend'],
  countries: ['GR', 'IT'],
  dest: ['ATH'],
  airlines: ['A3', 'LH', 'OA'],
};
const EDITED =
  'origin=MUC,FRA&start=2027-03-20&end=2027-03-31&countries=GR&dest=ATH' +
  '&airlines=A3&depart_days=thu,fri&return_days=sun&min_nights=2' +
  '&max_nights=4&depart_after=07:30&return_arrive_before=23:00' +
  '&allow_codeshare=true';
// An example link of a round trip.
const EXAMPLE =
  '?mode=roundtrip&origin=MUC&start=2027-02-10&end=2027-03-01&countries=GR' +
  '&airlines=A3,OA&depart_days=thu,fri&return_days=mon,sun&min_nights=3' +
  '&max_nights=4';
const ROUNDTRIP_ONLY = [
  'return_days',
  'min_nights',
  'max_nights',
  'return_depart_after',
  'return_arrive_before',
];

// The form an address restores, or null for no link.
function opened(search) {
  const linked = linkedForm(search);
  if (!linked) return null;
  const store = createStore();
  store.mode = linked.mode;
  return restoreForm(store, DEFAULTS, CHOICES, linked.entries);
}

// The fields of `form` a link of `mode` carries.
function shown(form, mode) {
  const fields = { ...form };
  if (mode === 'oneway') for (const name of ROUNDTRIP_ONLY) delete fields[name];
  return fields;
}

const params = (link) => [...new URLSearchParams(link)];

test('the request body always sends the three destination lists', () => {
  const link =
    '?mode=roundtrip&origin=FRA&start=2027-03-19&end=2027-04-04&region=europe' +
    '&depart_days=fri&return_days=sun&min_nights=2&max_nights=2' +
    '&depart_after=06:00&allow_codeshare=true';

  assert.deepEqual(searchFields(opened(link)), {
    start: '2027-03-19',
    end: '2027-04-04',
    origin: ['FRA'],
    depart_days: ['fri'],
    return_days: ['sun'],
    min_nights: 2,
    max_nights: 2,
    airlines: [],
    allow_codeshare: true,
    region: ['europe'],
    countries: [],
    dest: [],
    depart_after: '06:00',
    depart_before: null,
    return_depart_after: null,
    return_arrive_before: null,
  });
  // A cleared destination is sent as empty lists, not left to the defaults.
  const cleared = searchFields(opened('?mode=oneway&origin=FRA'), 'oneway');
  assert.deepEqual(
    [cleared.region, cleared.countries, cleared.dest],
    [[], [], []],
  );
});

for (const mode of ['roundtrip', 'oneway']) {
  test(`a ${mode} link restores the same form`, () => {
    const form = opened(`?mode=${mode}&${EDITED}`);
    const link = formLink(form, mode);

    assert.equal(linkedForm(link).mode, mode);
    assert.deepEqual(shown(opened(link), mode), shown(form, mode));
  });
}

test('a link names the fields as the CLI and lists them with commas', () => {
  const form = opened(EXAMPLE);

  assert.deepEqual(form.origin, ['MUC']);
  assert.deepEqual(form.region, []);
  assert.deepEqual(form.countries, ['GR']);
  assert.deepEqual(form.dest, []);
  assert.deepEqual(form.airlines, ['A3', 'OA']);
  assert.deepEqual(form.depart_days, ['thu', 'fri']);
  assert.deepEqual(form.return_days, ['mon', 'sun']);
  // The commas stand unescaped and the fields keep the order of
  // the example.
  assert.equal(formLink(form, 'roundtrip'), EXAMPLE);
});

test('a link leaves out the empty fields', () => {
  const form = opened(EXAMPLE);
  const link = params(formLink(form, 'roundtrip'));

  assert.deepEqual(
    link.filter(([, value]) => value === ''),
    [],
  );
  const names = link.map(([name]) => name);
  for (const name of [
    'region',
    'dest',
    'depart_after',
    'depart_before',
    'return_depart_after',
    'return_arrive_before',
    'allow_codeshare',
  ])
    assert.ok(!names.includes(name), name);
});

test('a link names one parameter per kind of destination', () => {
  const form = opened(`?mode=roundtrip&${EDITED}`);
  form.region = ['europe'];
  form.countries = ['GR', 'IT'];
  form.dest = ['ATH'];
  const link = params(formLink(form, 'roundtrip'));

  assert.deepEqual(
    link.filter(([name]) => ['region', 'countries', 'dest'].includes(name)),
    [
      ['region', 'europe'],
      ['countries', 'GR,IT'],
      ['dest', 'ATH'],
    ],
  );
  assert.ok(!link.some(([name]) => name === 'destination'));
  const reopened = opened(formLink(form, 'roundtrip'));
  assert.deepEqual(
    [reopened.region, reopened.countries, reopened.dest],
    [['europe'], ['GR', 'IT'], ['ATH']],
  );
});

test('a field missing in a link is empty, not the default', () => {
  const form = opened('?mode=roundtrip&origin=BCN');

  assert.deepEqual(shown(form, 'roundtrip'), {
    allow_codeshare: false,
    origin: ['BCN'],
    start: '',
    end: '',
    region: [],
    countries: [],
    dest: [],
    airlines: [],
    depart_days: [],
    return_days: [],
    min_nights: '',
    max_nights: '',
    depart_after: '',
    depart_before: '',
    return_depart_after: '',
    return_arrive_before: '',
  });
});

test('an address without a valid mode is no link', () => {
  for (const search of ['', '?', '?origin=FRA', '?mode=multi&origin=FRA'])
    assert.equal(linkedForm(search), null, search);
});

test('unknown parameters of a link are ignored, the old names too', () => {
  // No conversion of the former names.
  assert.deepEqual(
    opened('?mode=oneway&watchlist=1&origin=BCN&from=FRA&utm_source=x'),
    opened('?mode=oneway&origin=BCN'),
  );
});

// A region keeps its name in the form and in the query; a region the
// catalogs do not offer drops.
const REGIONS = ['europe', 'levant', 'configured', '@levant'];

function regionTrip(region) {
  const store = createStore();
  store.mode = 'oneway';
  const form = restoreForm(
    store,
    DEFAULTS,
    { ...CHOICES, region: REGIONS },
    linkedForm(`?mode=oneway&region=${encodeURIComponent(region)}`).entries,
  );
  return { form, link: formLink(form, 'oneway') };
}

for (const region of REGIONS) {
  test(`the region ${region} keeps its name there and back`, () => {
    const { form, link } = regionTrip(region);

    assert.deepEqual(form.region, [region]);
    assert.deepEqual(new URLSearchParams(link).getAll('region'), [region]);
  });
}

test('a region the catalogs do not offer drops there and back', () => {
  const { form, link } = regionTrip('nowhere');

  assert.deepEqual(form.region, []);
  assert.deepEqual(new URLSearchParams(link).getAll('region'), []);
});

// Allowed codeshares are `allow_codeshare=true`, as in config.toml and the
// JSON API; off, the parameter is missing; only `true` reads as on.

test('a link writes allowed codeshares as allow_codeshare=true', () => {
  const form = opened(`${EXAMPLE}&allow_codeshare=true`);

  assert.equal(form.allow_codeshare, true);
  assert.deepEqual(
    new URLSearchParams(formLink(form, 'roundtrip')).getAll('allow_codeshare'),
    ['true'],
  );
});

test('a link without allowed codeshares has no allow_codeshare', () => {
  const form = opened(EXAMPLE);
  form.allow_codeshare = false;

  assert.ok(
    !new URLSearchParams(formLink(form, 'roundtrip')).has('allow_codeshare'),
  );
});

for (const value of ['on', 'off', 'false', '1', '']) {
  test(`allow_codeshare=${value} reads as no codeshares`, () => {
    assert.equal(
      opened(`${EXAMPLE}&allow_codeshare=${value}`).allow_codeshare,
      false,
    );
  });
}

// The destination picker shows the three lists of the form in one list of
// `<field>:<code>` values, and its choice sets the three lists again.

test('the destination pick lists region, countries and dest with their field names', () => {
  assert.deepEqual(
    destinationPick({
      region: ['europe'],
      countries: ['GR', 'IT'],
      dest: ['ATH'],
    }),
    ['region:europe', 'countries:GR', 'countries:IT', 'dest:ATH'],
  );
});

test('a picked destination sets the three lists of the form', () => {
  assert.deepEqual(
    pickedDestination(['dest:ATH', 'region:europe', 'countries:GR']),
    { region: ['europe'], countries: ['GR'], dest: ['ATH'] },
  );
  assert.deepEqual(pickedDestination([]), {
    region: [],
    countries: [],
    dest: [],
  });
});

test('a region named like a country code stays a region there and back', () => {
  const form = { region: ['GR', '@configured'], countries: ['GR'], dest: [] };

  assert.deepEqual(pickedDestination(destinationPick(form)), form);
});

test('a picked value splits at its first colon only', () => {
  assert.deepEqual(pickedDestination(['region:a:b']), {
    region: ['a:b'],
    countries: [],
    dest: [],
  });
});

test('a comparison target names the same row or combination and adult count', () => {
  assert.equal(
    sameComparisonTarget(
      { kind: 'pair', id: 'r', adults: 1 },
      { kind: 'pair', row: 'r', adults: 1 },
    ),
    true,
  );
  assert.equal(
    sameComparisonTarget(
      { kind: 'pair', id: 'r', adults: 1 },
      { kind: 'pair', row: 'x', adults: 1 },
    ),
    false,
  );
  assert.equal(
    sameComparisonTarget(
      { kind: 'combination', outbound_id: 'o', return_id: 'i', adults: 1 },
      { kind: 'combination', outbound: 'o', return: 'i', adults: 1 },
    ),
    true,
  );
  assert.equal(
    sameComparisonTarget(
      { kind: 'combination', outbound_id: 'o', return_id: 'i', adults: 1 },
      { kind: 'combination', outbound: 'o', return: 'x', adults: 1 },
    ),
    false,
  );
  assert.equal(
    sameComparisonTarget(
      { kind: 'pair', id: 'r', adults: 2 },
      { kind: 'pair', row: 'r', adults: 2 },
    ),
    true,
  );
  assert.equal(
    sameComparisonTarget(
      { kind: 'pair', id: 'r', adults: 2 },
      { kind: 'pair', row: 'r', adults: 1 },
    ),
    false,
  );
});

test('a second target is blocked while another comparison runs', async () => {
  const store = createStore();
  store.runs.roundtrip = {
    url: RUN,
    data: { adults: 1 },
    comparison: {
      status: 'running',
      target: { kind: 'pair', id: 'other', adults: 1 },
    },
  };

  await openMarketCompare(store, { kind: 'pair', row: 'mine' });

  assert.equal(store.marketDialog.blocked, true);
  assert.match(store.marketDialog.error, /already running/);
  assert.equal(store.marketDialog.estimate, undefined);
});

test('a finished comparison is visible before its estimate', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  const pending = [];
  globalThis.fetch = () => new Promise((resolve) => pending.push(resolve));
  const store = createStore();
  const target = { kind: 'pair', id: 'row', adults: 2, label: 'FRA → LIS' };
  const comparison = { status: 'done', target, markets: [] };
  store.runs.roundtrip = { url: RUN, data: { adults: 2 }, comparison };

  const opening = openMarketCompare(store, { kind: 'pair', row: 'row' });

  assert.equal(store.marketDialog.adults, 2);
  assert.equal(
    sameComparisonTarget(comparison.target, store.marketDialog),
    true,
  );
  assert.deepEqual(store.marketDialog.target, target);

  pending[0]({
    ok: true,
    json: async () => ({ markets: 2, target }),
  });
  await opening;
});

test('opening a running comparison of the same row adopts its count', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  const urls = [];
  globalThis.fetch = async (url) => {
    urls.push(String(url));
    return {
      ok: true,
      json: async () => ({
        markets: 3,
        target: { kind: 'pair', id: 'row', adults: 2 },
      }),
    };
  };
  const store = createStore();
  store.runs.roundtrip = {
    url: RUN,
    data: { adults: 1 },
    comparison: {
      status: 'running',
      target: { kind: 'pair', id: 'row', adults: 2 },
    },
  };

  await openMarketCompare(store, { kind: 'pair', row: 'row' });

  assert.equal(store.marketDialog.adults, 2);
  assert.equal(store.marketDialog.blocked, undefined);
  assert.equal(store.marketDialog.error, undefined);
  assert.equal(store.marketDialog.target.adults, 2);
  assert.match(urls.at(-1), /adults=2/);
});

test('a running comparison keeps an explicitly chosen count and blocks it', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  let calls = 0;
  globalThis.fetch = async () => {
    calls += 1;
    return { ok: true, json: async () => ({ markets: 3 }) };
  };
  const store = createStore();
  store.runs.roundtrip = {
    url: RUN,
    data: { adults: 1 },
    comparison: {
      status: 'running',
      target: { kind: 'pair', id: 'row', adults: 2 },
    },
  };

  await openMarketCompare(store, { kind: 'pair', row: 'row', adults: 1 });

  assert.equal(store.marketDialog.adults, 1);
  assert.equal(store.marketDialog.blocked, true);
  assert.equal(calls, 0);
});

test('a dialog starts at the search adult count before the estimate', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  const pending = [];
  globalThis.fetch = () => new Promise((resolve) => pending.push(resolve));
  const store = createStore();
  store.runs.roundtrip = {
    url: RUN,
    data: { adults: 2 },
    comparison: null,
  };

  const opening = openMarketCompare(store, { kind: 'pair', row: 'row' });

  assert.equal(store.marketDialog.adults, 2);

  pending[0]({ ok: true, json: async () => ({ markets: 2 }) });
  await opening;
});

test('changing the adults discards the old estimate and keeps the target', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  const pending = [];
  globalThis.fetch = (url) =>
    new Promise((resolve) => pending.push({ url: String(url), resolve }));
  const store = createStore();
  const target = { label: 'FRA → LIS · 2027-03-25' };
  store.marketDialog = {
    url: RUN,
    mode: 'roundtrip',
    kind: 'pair',
    row: 'row',
    adults: 1,
    thorough: false,
    estimate: { markets: 7 },
    target,
  };

  const changing = setMarketCompareAdults(store, 3);

  assert.equal(store.marketDialog.estimate, null);
  assert.deepEqual(store.marketDialog.target, target);

  pending[0].resolve({ ok: true, json: async () => ({ markets: 2 }) });
  await changing;

  assert.equal(store.marketDialog.adults, 3);
  assert.match(pending[0].url, /adults=3/);
  assert.equal(store.marketDialog.estimate.markets, 2);
  assert.deepEqual(store.marketDialog.target, target);
});

test('setting the same adult count sends no request and keeps the estimate', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  let calls = 0;
  globalThis.fetch = async () => {
    calls += 1;
    return { ok: true, json: async () => ({ markets: 2 }) };
  };
  const store = createStore();
  store.marketDialog = {
    url: RUN,
    mode: 'roundtrip',
    kind: 'pair',
    row: 'row',
    adults: 1,
    thorough: false,
    estimate: { markets: 7 },
  };

  await setMarketCompareAdults(store, 1);

  assert.equal(calls, 0);
  assert.equal(store.marketDialog.estimate.markets, 7);
});

test('changing adults while a comparison starts sends no request', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  let calls = 0;
  globalThis.fetch = async () => {
    calls += 1;
    return { ok: true, json: async () => ({ markets: 2 }) };
  };
  const store = createStore();
  store.marketDialog = {
    url: RUN,
    mode: 'roundtrip',
    kind: 'pair',
    row: 'row',
    adults: 1,
    thorough: false,
    starting: true,
  };

  await setMarketCompareAdults(store, 2);

  assert.equal(calls, 0);
  assert.equal(store.marketDialog.adults, 1);
});

test('a late first estimate does not replace a chosen adult count', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  const pending = [];
  globalThis.fetch = () => new Promise((resolve) => pending.push(resolve));
  const store = createStore();
  store.runs.roundtrip = {
    url: RUN,
    data: { adults: 1 },
    comparison: null,
  };

  const opening = openMarketCompare(store, { kind: 'pair', row: 'row' });
  const changing = setMarketCompareAdults(store, 2);
  pending[1]({ ok: true, json: async () => ({ markets: 2 }) });
  await changing;
  pending[0]({
    ok: true,
    json: async () => ({
      markets: 9,
      target: { kind: 'pair', id: 'row', adults: 1 },
    }),
  });
  await opening;

  assert.equal(store.marketDialog.adults, 2);
  assert.equal(store.marketDialog.estimate.markets, 2);
});

test('reopening from the toast restores thorough, the adult count and the estimate', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({ markets: 3, requests: 6 }),
  });
  const store = createStore();
  store.runs.roundtrip = {
    url: RUN,
    comparison: {
      status: 'done',
      passes: 2,
      target: { kind: 'pair', id: 'row', adults: 2 },
      markets: [],
    },
  };
  const run = store.runs.roundtrip;

  await reopenMarketCompare(store, run);

  assert.equal(store.marketDialog.thorough, true);
  assert.equal(store.marketDialog.adults, 2);
  assert.equal(store.marketDialog.estimate.markets, 3);
});

test('a combination reopens with its outbound and return ids', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({ markets: 3 }),
  });
  const store = createStore();
  store.runs.roundtrip = {
    url: RUN,
    comparison: {
      status: 'done',
      passes: 1,
      target: {
        kind: 'combination',
        outbound_id: 'out',
        return_id: 'ret',
        adults: 1,
      },
      markets: [],
    },
  };
  const run = store.runs.roundtrip;

  await reopenMarketCompare(store, run);

  assert.equal(store.marketDialog.kind, 'combination');
  assert.equal(store.marketDialog.outbound, 'out');
  assert.equal(store.marketDialog.return, 'ret');
});

test('a late first estimate does not replace a newer thorough toggle', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  const pending = [];
  globalThis.fetch = () => new Promise((resolve) => pending.push(resolve));
  const store = createStore();
  store.runs.roundtrip = {
    url: RUN,
    data: { adults: 1 },
    comparison: null,
  };

  const opening = openMarketCompare(store, { kind: 'pair', row: 'row' });
  const toggling = setMarketCompareThorough(store, true);
  pending[1]({ ok: true, json: async () => ({ markets: 2 }) });
  await toggling;
  pending[0]({ ok: true, json: async () => ({ markets: 1 }) });
  await opening;

  assert.equal(store.marketDialog.thorough, true);
  assert.equal(store.marketDialog.estimate.markets, 2);
});

test('three failed polls end the running comparison and deep search as errors', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
    mock.timers.reset();
  });
  mock.timers.enable({ apis: ['setTimeout'] });
  let polls = 0;
  globalThis.fetch = async (url, options = {}) => {
    if (options.method === 'POST')
      return {
        ok: true,
        json: async () => ({
          target: { kind: 'pair', id: 'row', adults: 1 },
          total: 2,
          phase: 'searching',
        }),
      };
    polls += 1;
    throw new Error('network down');
  };
  const store = createStore();
  store.runs.roundtrip = {
    url: RUN,
    dismissed: {},
    actions: { rome: { status: 'running' } },
    comparison: null,
  };
  store.marketDialog = {
    mode: 'roundtrip',
    url: RUN,
    kind: 'pair',
    row: 'row',
    adults: 1,
    thorough: false,
  };

  await startMarketCompare(store);
  const run = store.runs.roundtrip;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await new Promise((resolve) => setImmediate(resolve));
    mock.timers.tick(350);
  }
  await new Promise((resolve) => setImmediate(resolve));

  assert.equal(polls, 3);
  assert.equal(run.comparison.status, 'error');
  assert.match(run.comparison.error, /could not be loaded/);
  assert.equal(run.actions.rome.status, 'error');
  // Each job the failed polls end counts as an ended job.
  assert.equal(store.endedJobs, 2);
});

test('a late thorough estimate does not replace the current toggle', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  const pending = [];
  globalThis.fetch = () => new Promise((resolve) => pending.push(resolve));
  const store = createStore();
  const dialog = {
    url: RUN,
    kind: 'pair',
    row: 'row',
    thorough: false,
    error: 'old failure',
  };
  store.marketDialog = dialog;

  const first = setMarketCompareThorough(store, true);
  const second = setMarketCompareThorough(store, false);
  pending[1]({ ok: true, json: async () => ({ markets: 2 }) });
  await second;
  pending[0]({ ok: true, json: async () => ({ markets: 1 }) });
  await first;

  assert.equal(dialog.estimate.markets, 2);
  assert.equal(dialog.error, undefined);
});

// Lets the pending promises and fake fetches settle; timers stay mocked.
async function settle() {
  for (let round = 0; round < 10; round += 1)
    await new Promise((resolve) => setImmediate(resolve));
}

// The menu asks for the status again (`main.js` watches `endedJobs`) after
// each run, deep search and market comparison the browser sees end, however
// it ends (docs/behaviour.md, Menu).
for (const ending of ['done', 'error', 'cancelled']) {
  test(`a run that ends ${ending} counts once as an ended job`, async (t) => {
    const originalFetch = globalThis.fetch;
    t.after(() => {
      globalThis.fetch = originalFetch;
    });
    globalThis.fetch = async (url) => ({
      ok: true,
      json: async () =>
        url === '/api/searches'
          ? { id: 'aaaa' }
          : {
              status: ending,
              error: 'Google failed.',
              result: { ...result(1, 'Rome'), actions: {} },
              warnings: [],
            },
    });
    const store = createStore();

    await submitSearch(store, {}, () => true);

    assert.equal(store.endedJobs, 1);
  });

  test(`a deep search that ends ${ending} counts once as an ended job`, () => {
    const store = createStore();
    showRun(store, RUN, result(1, 'Rome'));
    const run = store.runs.roundtrip;
    run.actions = { rome: { status: 'running' } };
    const answer = (action) => ({
      result: { ...result(1, 'Rome'), actions: { rome: action } },
      warnings: [],
    });

    takeState(store, run, 'roundtrip', answer({ status: 'running' }), 0);
    assert.equal(store.endedJobs, 0);
    takeState(store, run, 'roundtrip', answer({ status: ending }), 0);
    // A later poll of the ended deep search counts no second time.
    takeState(store, run, 'roundtrip', answer({ status: ending }), 0);

    assert.equal(store.endedJobs, 1);
  });

  test(`a market comparison that ends ${ending} counts once as an ended job`, () => {
    const store = createStore();
    const state = { ...result(1, 'Rome'), actions: {} };
    showRun(store, RUN, state);
    const run = store.runs.roundtrip;
    const comparison = (status) => ({
      status,
      started_at: '2026-12-05T10:00:00+00:00',
      markets: [],
    });
    run.comparison = comparison('running');
    const answer = (status) => ({
      result: state,
      warnings: [],
      comparison: comparison(status),
    });

    takeState(store, run, 'roundtrip', answer('running'), 0);
    assert.equal(store.endedJobs, 0);
    takeState(store, run, 'roundtrip', answer(ending), 0);
    // A later poll of the ended comparison counts no second time.
    takeState(store, run, 'roundtrip', answer(ending), 0);

    assert.equal(store.endedJobs, 1);
  });
}

// A start the server rejects is no job; a started run whose poll fails ends.
for (const [name, startOk, ended] of [
  ['a rejected start', false, 0],
  ['a failed poll', true, 1],
]) {
  test(`a run that stops at ${name} counts ${ended} ended jobs`, async (t) => {
    const originalFetch = globalThis.fetch;
    t.after(() => {
      globalThis.fetch = originalFetch;
    });
    globalThis.fetch = async (url) => {
      if (url !== '/api/searches') throw new Error('network down');
      if (startOk) return { ok: true, json: async () => ({ id: 'aaaa' }) };
      return {
        ok: false,
        status: 500,
        json: async () => ({ error: 'The cache could not be opened.' }),
      };
    };
    const store = createStore();

    await submitSearch(store, {}, () => true);

    assert.equal(store.endedJobs, ended);
  });
}

// A job the browser cancels because it leaves it behind is asked no more:
// its end shows at the next job end or page load.
test('a run replaced by a search of the other mode is not polled after its cancel', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
    mock.timers.reset();
  });
  mock.timers.enable({ apis: ['setTimeout'] });
  let cancelled = false;
  let pollsAfterCancel = 0;
  const ids = ['aaaa', 'bbbb'];
  globalThis.fetch = async (url, options = {}) => {
    if (url === '/api/searches')
      return { ok: true, json: async () => ({ id: ids.shift() }) };
    if (url === `${RUN}/cancel`) {
      cancelled = true;
      return { ok: true, json: async () => ({ status: 'cancelling' }) };
    }
    if (options.signal?.aborted) throw new DOMException('', 'AbortError');
    if (url === RUN) {
      if (!cancelled)
        return {
          ok: true,
          json: async () => ({ status: 'running', total: 0 }),
        };
      pollsAfterCancel += 1;
      return { ok: true, json: async () => ({ status: 'cancelled' }) };
    }
    return {
      ok: true,
      json: async () => ({
        status: 'done',
        result: { ...result(1, 'Rome'), actions: {} },
        warnings: [],
      }),
    };
  };
  const store = createStore();
  store.mode = 'oneway';
  const first = submitSearch(store, {}, () => true);
  await settle();
  store.mode = 'roundtrip';
  const second = submitSearch(store, {}, () => true);
  await settle();
  for (let tick = 0; tick < 3; tick += 1) {
    mock.timers.tick(350);
    await settle();
  }
  await Promise.all([first, second]);

  assert.equal(cancelled, true);
  assert.equal(pollsAfterCancel, 0);
  // The aborted run counts no end, the run replacing it does.
  assert.equal(store.endedJobs, 1);
});

test('a deep search left behind by a new run is not polled after its cancel', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  let cancelled = false;
  let pollsAfterCancel = 0;
  globalThis.fetch = async (url) => {
    if (url.endsWith('/deep-search/cancel')) cancelled = true;
    else if (url === RUN && cancelled) pollsAfterCancel += 1;
    return {
      ok: true,
      json: async () => ({
        status: 'done',
        result: {
          ...result(1, 'Rome'),
          actions: { rome: { status: cancelled ? 'cancelled' : 'running' } },
        },
        warnings: [],
      }),
    };
  };
  const store = createStore();
  showRun(store, RUN, result(1, 'Rome'));
  store.runs.roundtrip.actions = { rome: { status: 'running' } };

  showRun(store, NEWER_RUN, result(1, 'Palma'));
  await settle();

  assert.equal(cancelled, true);
  assert.equal(pollsAfterCancel, 0);
  assert.equal(store.endedJobs, 0);
});

test('a deep search started while its run was replaced is not polled after its cancel', async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => {
    globalThis.fetch = originalFetch;
  });
  let cancelled = false;
  let pollsAfterCancel = 0;
  let answerStart;
  globalThis.fetch = (url, options = {}) => {
    if (url.endsWith('/deep-search/cancel')) cancelled = true;
    else if (url === RUN && cancelled) pollsAfterCancel += 1;
    else if (url.endsWith('/deep-search') && options.method === 'POST')
      return new Promise((resolve) => {
        answerStart = () =>
          resolve({ ok: true, json: async () => ({ total: 2 }) });
      });
    return Promise.resolve({
      ok: true,
      json: async () => ({
        status: 'done',
        result: {
          ...result(1, 'Rome'),
          actions: { rome: { status: cancelled ? 'cancelled' : 'running' } },
        },
        warnings: [],
      }),
    });
  };
  const store = createStore();
  showRun(store, RUN, result(1, 'Rome'));
  store.dialog = {
    mode: 'roundtrip',
    url: RUN,
    cityKey: 'rome',
    city: 'Rome',
    pair: null,
  };

  const starting = startCityDeepSearch(store, { kind: 'all' });
  await settle();
  showRun(store, NEWER_RUN, result(1, 'Palma'));
  answerStart();
  await starting;
  await settle();

  assert.equal(cancelled, true);
  assert.equal(pollsAfterCancel, 0);
  assert.equal(store.endedJobs, 0);
});
