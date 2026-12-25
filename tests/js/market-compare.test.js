import assert from 'node:assert/strict';
import test from 'node:test';
import {
  confirmedLabel,
  deltaLabel,
  estimateDuration,
  isRanked,
  progressOf,
  statusOf,
  totalLabel,
  usesShoppingFallback,
  vendorAria,
  vendorLinks,
  vendorPagesLabel,
  winnerText,
} from '../../src/flight_search/web_assets/market-compare.js';
import {
  closeMarketCompare,
  createStore,
  currentRun,
  openMarketCompare,
  reopenMarketCompare,
  setMarketCompareAdults,
  setMarketCompareThorough,
  startMarketCompare,
} from '../../src/flight_search/web_assets/store.js';
import {
  answer,
  answerPoll,
  compareMarkets,
  held,
  openDialog,
  result,
  runState,
  searched,
  serveRun,
} from './fakes.js';

// The market comparison: the texts of its rows, then its dialog.

const market = {
  code: 'US',
  status: 'priced',
  ranked: true,
  total: 180,
  ranking_total: 160,
  confirmed_total: 160,
  confirmation_status: 'full',
  delta_to_current: -20,
  outbound: {
    confirmed: {
      status: 'full',
      offers: [{ vendor: 'OTA', original: null, click: null }],
    },
  },
};

test('market rows show a reason when they have no price', () => {
  assert.equal(statusOf({ status: 'not_seen', outbound: {} }), 'not seen');
  assert.equal(statusOf({ status: 'failed', outbound: {} }), 'failed');
  assert.equal(isRanked({ ranked: false }), false);
  assert.equal(isRanked({ ranked: true }), true);
});

test('market totals prefer the ranking total and mark partial confirmation', () => {
  assert.equal(totalLabel(market, 'EUR'), '€160');
  assert.equal(
    totalLabel({ ...market, ranking_total: null, total: 180 }, 'EUR'),
    '€180',
  );
  assert.equal(totalLabel({ status: 'not_seen' }, 'EUR'), 'not seen');
  assert.equal(deltaLabel(-20, 'EUR'), '-€20');
  assert.equal(deltaLabel(0, 'EUR'), 'current');
  assert.equal(confirmedLabel(market, 'EUR'), '€160');
  assert.equal(
    confirmedLabel({ ...market, confirmation_status: 'partial' }, 'EUR'),
    '€160 · partially confirmed',
  );
  assert.equal(
    usesShoppingFallback({ ...market, confirmation_status: 'none' }),
    true,
  );
  assert.equal(
    usesShoppingFallback({ ...market, confirmation_status: 'partial' }),
    true,
  );
  assert.equal(usesShoppingFallback(market), false);
});

test('the vendor column names every vendor with the amount it charges', () => {
  const click = (token) => ({
    url: 'https://www.google.com/travel/clk/f',
    fields: [
      ['u', token],
      ['v', '1'],
    ],
  });
  const pounds = (amount) => ({ amount, currency: 'GBP' });
  const column = (outbound, back) =>
    vendorLinks({
      outbound: { confirmed: { status: 'full', offers: outbound } },
      return: back && { confirmed: { status: 'full', offers: back } },
    });
  const airline = { vendor: 'Lufthansa', original: null, click: click('a') };
  const opodo = { vendor: 'Opodo', original: pounds(103), click: click('b') };

  // A vendor without an original amount charges the price of the row.
  assert.deepEqual(column([airline, opodo], null), [
    { label: 'Lufthansa', click: click('a') },
    { label: 'Opodo · £103', click: click('b') },
  ]);
  // Each flight has its own button; a vendor that is only named appears once.
  assert.deepEqual(column([opodo], [{ ...opodo, click: click('c') }]), [
    { label: 'Opodo · £103', click: click('b') },
    { label: 'Opodo · £103', click: click('c') },
  ]);
  const named = { ...opodo, click: null };
  assert.deepEqual(
    column([named], [named, { ...named, original: pounds(98.5) }]),
    [
      { label: 'Opodo · £103', click: null },
      { label: 'Opodo · £98.50', click: null },
    ],
  );
  assert.deepEqual(
    vendorLinks({ outbound: { confirmed: { status: 'failed', offers: [] } } }),
    [],
  );
});

test('where the round-trip ticket wins, a row shows its price and vendors', () => {
  const click = { url: 'https://www.google.com/travel/clk/f', fields: [] };
  const sold = (vendor) => ({
    confirmed: {
      status: 'full',
      offers: [{ vendor, original: null, click: { ...click } }],
    },
  });
  // No vendor sells the return flight alone, so Google's price counts for it.
  const row = {
    ...market,
    outbound: sold('Opodo'),
    return: { confirmed: { status: 'partial', offers: [] } },
    confirmation_status: 'partial',
    roundtrip: sold('Kiwi'),
    best_total: 150,
    one_ticket: true,
  };

  assert.equal(totalLabel(row, 'EUR'), '€150 · round-trip ticket');
  assert.equal(usesShoppingFallback(row), false);
  const links = vendorLinks(row);
  assert.deepEqual(
    links.map((link) => link.label),
    ['Kiwi'],
  );
  assert.match(
    vendorAria(row, links[0]),
    /^Kiwi.*round-trip ticket.*United States$/,
  );

  const separate = { ...row, best_total: 160, one_ticket: false };
  assert.equal(totalLabel(separate, 'EUR'), '€160');
  assert.equal(usesShoppingFallback(separate), true);
  assert.deepEqual(
    vendorLinks(separate).map((link) => link.label),
    ['Opodo'],
  );
});

test('the duration of a run reads as a range in steps of five minutes', () => {
  // A pair in all markets: 378 pages, 2.75 s apart, without and with the start.
  assert.equal(estimateDuration(1040), '15–30 minutes');
  assert.equal(estimateDuration(1100), '15–30 minutes');
  for (const seconds of [600, 1300, 2140, 4000]) {
    const text = estimateDuration(seconds);
    const [, low, high] = text.match(/^(\d+)–(\d+) minutes$/) ?? [];
    assert.ok(low % 5 === 0 && high % 5 === 0, text);
    assert.ok(low * 60 <= seconds && seconds < high * 60, text);
  }
});

test('the booking pages read as a range when some may load twice', () => {
  assert.equal(
    vendorPagesLabel({ vendor_requests: 6, vendor_requests_max: 12 }),
    '6–12',
  );
  assert.equal(
    vendorPagesLabel({ vendor_requests: 12, vendor_requests_max: 12 }),
    '12',
  );
});

test('progress follows the phase the server reports', () => {
  const comparison = {
    phase: 'searching',
    search: { done: 3, total: 9 },
    vendors: { done: 1, total: 6 },
    roundtrips: { done: 2, total: 5 },
  };
  assert.deepEqual(progressOf(comparison), { done: 3, total: 9 });
  assert.deepEqual(progressOf({ ...comparison, phase: 'vendors' }), {
    done: 1,
    total: 6,
  });
  assert.deepEqual(progressOf({ ...comparison, phase: 'roundtrip' }), {
    done: 2,
    total: 5,
  });
});

test('the winner text names the market and the saving', () => {
  const comparison = {
    winner: 'US',
    current: 'DE',
    currency: 'EUR',
    markets: [market],
  };
  assert.equal(
    winnerText(comparison),
    'Cheapest market: United States · €20 cheaper',
  );
  assert.equal(
    winnerText({
      ...comparison,
      winner: 'DE',
      markets: [{ ...market, code: 'DE', delta_to_current: 0 }],
    }),
    'Cheapest market: Germany · already cheapest',
  );
  assert.equal(
    winnerText({ ...comparison, winner: null }),
    'no market with a price',
  );
});

// The dialog of a comparison, opened from a card or from the notice of the
// run. Its estimate belongs to the chosen adults and thoroughness.

const PAIR = { kind: 'pair', row: 'row' };
const PAIR_TARGET = { kind: 'pair', id: 'row', adults: 2, label: 'FRA → LIS' };
const COMBINATION = { kind: 'combination', outbound: 'out', return: 'ret' };
const COMBINATION_TARGET = {
  kind: 'combination',
  outbound_id: 'out',
  return_id: 'ret',
  adults: 2,
  label: 'FRA → LIS → FRA',
};

// A server that starts comparisons of `target`, and a store whose finished
// search was for two adults.
async function comparing(t, target, options = {}) {
  const server = serveRun(t, {
    start: () => answer({ target, total: 6, passes: 2 }, 202),
    ...options,
  });
  const store = createStore();
  await searched(store, result(1, 'Rome', { adults: 2 }));
  return { server, store };
}

for (const [other, fields, target, open] of [
  ['another pair', PAIR, PAIR_TARGET, { kind: 'pair', row: 'other' }],
  ['a combination', PAIR, PAIR_TARGET, COMBINATION],
  [
    'another return flight',
    COMBINATION,
    COMBINATION_TARGET,
    { ...COMBINATION, return: 'other' },
  ],
  ['another number of adults', PAIR, PAIR_TARGET, { ...PAIR, adults: 1 }],
]) {
  test(`while a comparison runs, the dialog of ${other} is blocked and names it`, async (t) => {
    const { server, store } = await comparing(t, target);
    await compareMarkets(store, fields);
    closeMarketCompare(store);
    const asked = server.estimates.length;

    await openMarketCompare(store, open);

    assert.equal(openDialog(store).blocked, true);
    assert.match(openDialog(store).error, /already running/);
    assert.ok(openDialog(store).error.includes(target.label));
    assert.equal(server.estimates.length, asked);
  });
}

test('the dialog of a running comparison opens with the adults it runs for', async (t) => {
  const target = { ...PAIR_TARGET, adults: 3 };
  const { server, store } = await comparing(t, target);
  await openMarketCompare(store, PAIR);
  await setMarketCompareAdults(store, 3);
  await startMarketCompare(store);
  closeMarketCompare(store);

  await openMarketCompare(store, PAIR);

  assert.equal(openDialog(store).adults, 3);
  assert.equal(openDialog(store).blocked, undefined);
  assert.match(server.estimates.at(-1), /adults=3/);
});

for (const [fields, target] of [
  [PAIR, PAIR_TARGET],
  [COMBINATION, COMBINATION_TARGET],
]) {
  test(`a finished comparison of a ${fields.kind} reopens with its choices, before its estimate answers`, async (t) => {
    const late = held();
    const { server, store } = await comparing(t, target, {
      estimate: () =>
        server.estimates.length > 2 ? late.response : answer({ markets: 1 }),
    });
    await openMarketCompare(store, fields);
    await setMarketCompareThorough(store, true);
    await startMarketCompare(store);
    closeMarketCompare(store);
    const comparison = { status: 'done', target, passes: 2, markets: [] };
    await answerPoll(t, server, runState({ comparison }));

    const reopening = reopenMarketCompare(store, currentRun(store));

    assert.partialDeepStrictEqual(openDialog(store), {
      ...fields,
      adults: 2,
      thorough: true,
      target,
    });
    late.release(answer({ markets: 3 }));
    await reopening;
    assert.equal(openDialog(store).estimate.markets, 3);
  });
}

test('changing the adults discards the old estimate and keeps the itinerary', async (t) => {
  const late = held();
  const { server, store } = await comparing(t, PAIR_TARGET, {
    estimate: () =>
      server.estimates.length > 1
        ? late.response
        : answer({ markets: 7, target: PAIR_TARGET }),
  });
  await openMarketCompare(store, PAIR);
  assert.equal(openDialog(store).estimate.markets, 7);

  const changing = setMarketCompareAdults(store, 3);

  assert.equal(openDialog(store).estimate, null);
  assert.deepEqual(openDialog(store).target, PAIR_TARGET);
  late.release(answer({ markets: 2 }));
  await changing;
  assert.equal(openDialog(store).estimate.markets, 2);
  assert.deepEqual(openDialog(store).target, PAIR_TARGET);
  assert.match(server.estimates.at(-1), /adults=3/);
});

// The answer to the current choice clears the error of an earlier one, and an
// answer to an earlier choice arrives without effect.
for (const [name, field, choose, earlier, current] of [
  ['adult count', 'adults', setMarketCompareAdults, 1, 3],
  ['thorough toggle', 'thorough', setMarketCompareThorough, true, false],
]) {
  test(`the dialog shows the estimate of the current ${name}, not an old error or a late estimate`, async (t) => {
    const waiting = [held(), held()];
    const { server, store } = await comparing(t, PAIR_TARGET, {
      estimate: () =>
        server.estimates.length === 1
          ? answer({ error: 'old failure' }, 500)
          : waiting[server.estimates.length - 2].response,
    });
    await openMarketCompare(store, PAIR);
    assert.equal(openDialog(store).error, 'old failure');

    const outdated = choose(store, earlier);
    const latest = choose(store, current);
    waiting[1].release(answer({ markets: 2 }));
    await latest;
    waiting[0].release(answer({ markets: 9 }));
    await outdated;

    assert.equal(openDialog(store)[field], current);
    assert.equal(openDialog(store).estimate.markets, 2);
    assert.equal(openDialog(store).error, undefined);
  });
}
