import assert from 'node:assert/strict';
import test from 'node:test';
import {
  dialogView,
  endLine,
  estimateDuration,
  progressOf,
  resultView,
  stepsOf,
  ticketRows,
  vendorPagesLabel,
  winnerText,
} from '../../src/flight_search/web_assets/market-compare.js';
import {
  closeMarketCompare,
  createStore,
  currentRun,
  emptyForm,
  openMarketCompare,
  reopenMarketCompare,
  saveForm,
  searchFields,
  setMarketCompareAdults,
  setMarketCompareThorough,
  startMarketCompare,
  switchMode,
  comparisonInTheWay,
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
  writtenAddress,
} from './fakes.js';

// The market comparison: its result and its progress, then its dialog.

const click = (token) => ({
  url: 'https://www.google.com/travel/clk/f',
  fields: [['u', token]],
});
const offered = (vendor, original = null) => ({
  vendor,
  original: original && { amount: original, currency: 'GBP' },
  click: click(vendor),
});
const confirmed = (price, offers) => ({
  status: price == null ? 'partial' : 'full',
  price,
  currency: 'EUR',
  offers,
});
// One flight as the server sends it: Google's price, then the vendors' price.
const flight = (price, vendorPrice = null, ...offers) => ({
  status: 'priced',
  price,
  currency: 'EUR',
  booking_url: 'https://www.google.com/travel/flights/leg',
  confirmed: confirmed(vendorPrice, offers),
});
const roundTrip = (price = null, ...offers) => ({
  booking_url: 'https://www.google.com/travel/flights/both',
  confirmed: confirmed(price, offers),
});
const priced = (code, section, bestTotal, changes = {}) => ({
  code,
  section,
  status: 'priced',
  checked: true,
  one_ticket: false,
  best_total: bestTotal,
  outbound: flight(130, bestTotal - 100, offered('Opodo')),
  return: flight(110, 100, offered('Kiwi')),
  roundtrip: roundTrip(),
  ...changes,
});
const compared = (...markets) => ({
  status: 'done',
  current: 'DE',
  currency: 'EUR',
  markets,
});
const own = priced('DE', 'own', 250);
const codes = (group) =>
  group.sets.map((set) => set.map((market) => market.code));

test('one price is one group, in which equal offers stand behind the first market', () => {
  const outbound = (...offers) => ({ outbound: flight(130, 140, ...offers) });
  const { groups } = resultView(
    compared(
      priced('VG', 'cheaper', 240, outbound(offered('Kiwi'), offered('Opodo'))),
      priced('FR', 'cheaper', 240, outbound(offered('Aegean'))),
      // The same vendors, but in pounds and therefore in another order.
      priced(
        'GB',
        'cheaper',
        240,
        outbound(offered('Opodo', 103), offered('Kiwi', 103)),
      ),
      // The same vendors and total, but other prices per flight.
      priced('IT', 'cheaper', 240, {
        outbound: flight(130, 135, offered('Kiwi'), offered('Opodo')),
        return: flight(110, 105, offered('Kiwi')),
      }),
      // Only the round-trip ticket differs.
      priced('MS', 'cheaper', 240, {
        ...outbound(offered('Kiwi'), offered('Opodo')),
        roundtrip: roundTrip(260, offered('Kiwi')),
      }),
      priced('US', 'cheaper', 245),
      own,
    ),
  );

  assert.deepEqual(groups.map(codes), [
    [['VG', 'GB'], ['FR'], ['IT'], ['MS']],
    [['US']],
  ]);
});

test('a group tells its price, what it saves and how it is booked', () => {
  const told = (...markets) => {
    const view = resultView(compared(...markets));
    return [...view.groups, view.own]
      .filter(Boolean)
      .map(({ total, cheapest, saving, ticket }) => [
        total,
        cheapest,
        saving,
        ticket,
      ]);
  };
  const two = 'Two separate tickets';

  assert.deepEqual(
    told(
      priced('US', 'cheaper', 240, { one_ticket: true }),
      priced('FR', 'cheaper', 245),
      own,
    ),
    [
      ['€240', true, '€10 less than Germany', 'One round-trip ticket'],
      ['€245', false, '€5 less than Germany', two],
      ['€250', false, null, two],
    ],
  );
  // One market without all vendor prices makes the whole group uncertain.
  assert.deepEqual(
    told(
      priced('US', 'cheaper', 240),
      priced('FR', 'cheaper', 240, { checked: false }),
      own,
    )[0],
    ['€240', false, 'Potentially €10 less than Germany', two],
  );
  assert.deepEqual(
    told(priced('US', 'cheaper', 240), { ...own, checked: false })[0],
    ['€240', true, 'Potentially €10 less than Germany', two],
  );
  const oneway = { return: null, roundtrip: null };
  assert.deepEqual(told({ ...own, ...oneway }), [
    ['€250', false, null, 'One-way ticket'],
  ]);
});

test('a result without a cheaper market or without an own price says so', () => {
  const cheaper = priced('US', 'cheaper', 240);
  assert.equal(resultView(compared(cheaper, own)).notice, null);
  assert.equal(resultView(compared(own)).notice, 'No cheaper market found');

  const unpriced = { ...own, status: 'not_seen', best_total: null };
  // A market nobody asked could still be cheaper.
  for (const cut of [{ status: 'cancelled' }, { shopping_error: 'aborted' }])
    for (const market of [own, unpriced])
      assert.equal(resultView({ ...compared(market), ...cut }).notice, null);

  const view = resultView(compared(cheaper, unpriced));
  assert.equal(view.notice, 'No price for Germany. Savings are unavailable.');
  assert.equal(view.own, null);
  assert.equal(view.groups[0].saving, null);
});

test('five prices stand open, the other cheaper ones behind one line', () => {
  const cheaper = ['US', 'FR', 'GB', 'IT', 'ES', 'PT', 'CH'].map(
    (code, place) => priced(code, 'cheaper', 240 + place),
  );

  const view = resultView(compared(...cheaper, own));

  assert.equal(view.groups.length, 5);
  assert.equal(view.more.label, '2 more cheaper prices');
  assert.deepEqual(view.more.groups.map(codes), [[['PT']], [['CH']]]);
  assert.equal(resultView(compared(...cheaper.slice(2), own)).more, null);
});

test('the markets that are not cheaper are listed by price or by their reason', () => {
  const unpriced = (code, status) =>
    priced(code, 'unchecked', null, { status, checked: false });

  const { rest } = resultView(
    compared(
      own,
      priced('FR', 'same', 250),
      priced('AT', 'same', 250),
      priced('PT', 'unchecked', 255, { checked: false }),
      priced('CH', 'more', 260),
      priced('SE', 'more', 270),
      unpriced('ES', 'not_seen'),
      unpriced('GB', 'currency_mismatch'),
      unpriced('IT', 'failed'),
    ),
  );

  assert.deepEqual(rest, [
    {
      title: '2 at the same price',
      tiers: [{ label: '€250', names: ['Austria', 'France'] }],
    },
    {
      title: '2 cost more',
      tiers: [
        { label: '€260', names: ['Switzerland'] },
        { label: '€270', names: ['Sweden'] },
      ],
    },
    {
      title: '4 not fully checked',
      tiers: [
        { label: '€255', names: ['Portugal'] },
        { label: 'not seen', names: ['Spain'] },
        { label: 'different currency', names: ['United Kingdom'] },
        { label: 'failed', names: ['Italy'] },
      ],
    },
  ]);
});

test('each ticket of a market has its price, its vendors and its Google link', () => {
  const rows = (changes) =>
    ticketRows(priced('GB', 'cheaper', 240, changes), 'EUR');
  const told = (changes) =>
    rows(changes).map(({ label, price, note }) => [label, price, note]);

  const [outbound, back, both] = rows({
    outbound: flight(130, 122, offered('Lufthansa'), offered('Opodo', 103)),
    return: flight(118),
  });
  // A vendor with an original amount names it.
  assert.deepEqual(
    outbound.vendors.map((vendor) => [vendor.label, vendor.click]),
    [
      ['Lufthansa', click('Lufthansa')],
      ['Opodo · £103', click('Opodo')],
    ],
  );
  assert.deepEqual([outbound.price, outbound.note], ['€122', null]);
  // Without a vendor Google's price counts.
  assert.deepEqual(
    [back.price, back.note, back.vendors],
    ['€118', 'No vendor price', []],
  );
  assert.deepEqual([both.price, both.note], [null, 'No price found']);
  // A screen reader hears where a control leads, for which flight and market.
  for (const [name, parts] of [
    [outbound.vendors[1].aria, ['Opodo · £103', 'Outbound', 'United Kingdom']],
    [back.google.aria, ['Google Flights', 'Return', 'United Kingdom']],
    [both.google.aria, ['Google Flights', 'Round trip', 'United Kingdom']],
  ])
    for (const part of parts)
      assert.ok(name.includes(part), `${name}: ${part}`);
  assert.equal(both.google.url, roundTrip().booking_url);

  const unchecked = { ...roundTrip(), confirmed: null };
  assert.deepEqual(told({ roundtrip: unchecked }).at(-1), [
    'Round trip',
    null,
    'Not checked',
  ]);
  // The better ticket comes first.
  assert.deepEqual(
    told({ one_ticket: true, roundtrip: roundTrip(220, offered('Kiwi')) }),
    [
      ['Round trip', '€220', null],
      ['Outbound', '€140', null],
      ['Return', '€100', null],
    ],
  );
  assert.deepEqual(told({ return: null, roundtrip: null }), [
    ['Flight', '€140', null],
  ]);
});

test('the line of an ended comparison tells its end, time and size', () => {
  const ended = {
    ...compared(own, priced('US', 'cheaper', 240)),
    checked_at: '2026-12-25T17:22:00+00:00',
    target: { adults: 1 },
  };
  assert.equal(
    endLine(ended, 'Europe/Berlin'),
    'Finished 18:22 · 2 markets · 1 adult',
  );
  assert.equal(
    endLine(
      { ...ended, status: 'cancelled', markets: [own], target: { adults: 2 } },
      'Europe/Berlin',
    ),
    'Cancelled 18:22 · 1 market · 2 adults',
  );
});

test('the line of a stored comparison tells its day, with the year only when it is another one', (t) => {
  t.mock.timers.enable({ apis: ['Date'], now: Date.UTC(2026, 11, 28) });
  const line = (storedAt) =>
    endLine(
      {
        ...compared(own, priced('US', 'cheaper', 240)),
        checked_at: storedAt,
        stored_at: storedAt,
        target: { adults: 1 },
      },
      'Europe/Berlin',
    );
  assert.equal(
    line('2026-12-25T17:22:00+00:00'),
    'From 25 Dec, 18:22 · 2 markets · 1 adult',
  );
  assert.equal(
    line('2025-12-25T17:22:00+00:00'),
    'From 25 Dec 2025, 18:22 · 2 markets · 1 adult',
  );
});

// `comparison` is the one of this session for the chosen flights and adults,
// `stored` the earlier one the server offers for them.
for (const [name, state, view] of [
  ['nothing to show', {}, 'options'],
  ['a stored comparison', { stored: { status: 'done' } }, 'stored'],
  [
    'a finished and a stored comparison',
    { comparison: { status: 'done' }, stored: { status: 'done' } },
    'result',
  ],
  [
    'a comparison that stopped at the own market and a stored one',
    {
      comparison: { status: 'done', stopped: true },
      stored: { status: 'done' },
    },
    'stopped',
  ],
  [
    'a running and a stored comparison',
    { comparison: { status: 'running' }, stored: { status: 'done' } },
    'running',
  ],
  [
    'a stored comparison after the user went to the options',
    { stored: { status: 'done' }, choosing: true },
    'options',
  ],
  [
    'a running comparison after the user went to the options',
    { comparison: { status: 'running' }, choosing: true },
    'running',
  ],
]) {
  test(`with ${name} the dialog shows the view ${view}`, () => {
    assert.equal(
      dialogView({ comparison: null, stored: null, choosing: false, ...state }),
      view,
    );
  });
}

for (const [phase, progress, pair, oneway] of [
  [
    'searching',
    { done: 3, total: 9 },
    ['running', 'waiting', 'waiting'],
    ['running', 'waiting'],
  ],
  [
    'vendors',
    { done: 1, total: 6 },
    ['done', 'running', 'waiting'],
    ['done', 'running'],
  ],
  ['roundtrip', { done: 2, total: 5 }, ['done', 'done', 'running'], null],
]) {
  test(`in the phase ${phase} its progress shows and each step is done, running or waiting`, () => {
    const comparison = {
      phase,
      target: { outbound: {}, return: {} },
      search: { done: 3, total: 9 },
      vendors: { done: 1, total: 6 },
      roundtrips: { done: 2, total: 5 },
    };
    const states = (value) => stepsOf(value).map((step) => step.state);
    assert.deepEqual(progressOf(comparison), progress);
    assert.deepEqual(states(comparison), pair);
    // A one-way flight has no round-trip ticket to price.
    if (oneway)
      assert.deepEqual(
        states({ ...comparison, target: { outbound: {}, return: null } }),
        oneway,
      );
  });
}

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

test('the notice of an ended comparison says what its dialog says', () => {
  const us = priced('US', 'cheaper', 230);
  const told = (winner, ...markets) =>
    winnerText({ ...compared(...markets), winner });

  assert.equal(
    told('US', us, own),
    'Cheapest market: United States · €20 less than Germany',
  );
  assert.equal(
    told('US', { ...us, checked: false }, own),
    'Cheapest market: United States · Potentially €20 less than Germany',
  );
  // Of the markets that cost the same as the own one, none is the winner.
  assert.equal(
    told('AF', priced('AF', 'same', 250), own),
    'No cheaper market found',
  );
  assert.equal(
    told('US', us, { ...own, best_total: null }),
    'Cheapest market: United States',
  );
  assert.equal(
    told(null, { ...own, best_total: null }),
    'no market with a price',
  );
  assert.equal(
    winnerText({ ...compared(own), winner: 'DE', shopping_error: 'aborted' }),
    'not all markets were checked',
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
  test(`while a comparison runs, the dialog of ${other} shows its stored one but names the running one`, async (t) => {
    const stored = { status: 'done', markets: [] };
    const { server, store } = await comparing(t, target, {
      estimate: () => answer({ markets: 1, stored }),
    });
    await compareMarkets(store, fields);
    closeMarketCompare(store);

    await openMarketCompare(store, open);

    assert.deepEqual(openDialog(store).estimate.stored, stored);
    assert.equal(
      comparisonInTheWay(store.runs, openDialog(store)),
      target.label,
    );
    // Once it ends, nothing is in the way of a start.
    const comparison = { status: 'done', target, markets: [] };
    await answerPoll(t, server, runState({ comparison }));
    assert.equal(comparisonInTheWay(store.runs, openDialog(store)), null);
  });
}

test('a running comparison of the other mode is in the way too', async (t) => {
  const { store } = await comparing(t, PAIR_TARGET);
  await compareMarkets(store, PAIR);
  closeMarketCompare(store);
  store.mode = 'oneway';
  await searched(store, result(1, 'Rome'), 'bbbb');

  await openMarketCompare(store, { kind: 'oneway', row: 'flight' });

  assert.equal(
    comparisonInTheWay(store.runs, openDialog(store)),
    PAIR_TARGET.label,
  );
});

test('the dialog of a running comparison opens with the adults it runs for', async (t) => {
  const target = { ...PAIR_TARGET, adults: 3 };
  const { server, store } = await comparing(t, target);
  await openMarketCompare(store, PAIR);
  await setMarketCompareAdults(store, 3);
  await startMarketCompare(store);
  closeMarketCompare(store);

  await openMarketCompare(store, PAIR);

  assert.equal(openDialog(store).adults, 3);
  assert.equal(comparisonInTheWay(store.runs, openDialog(store)), null);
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
    // Its card opens it like the notice does.
    closeMarketCompare(store);
    await openMarketCompare(store, fields);
    assert.equal(openDialog(store).thorough, true);
  });
}

// After the dialog closes, the address names its flight only beside the search
// that found it: a link with another search could not show the flight.
const editForm = (store) => {
  store.forms.roundtrip.adults = '3';
  saveForm(store);
};
const showOneway = (store) => switchMode(store, 'oneway');
for (const [name, { before = () => {}, after = () => {} }, flight] of [
  ['of the unchanged search', {}, 'row'],
  ['after the form was edited', { before: editForm }, null],
  ['before a switch to the other mode', { after: showOneway }, null],
]) {
  test(`closing the dialog ${name} ${flight ? 'keeps the' : 'leaves no'} flight in the address`, async (t) => {
    const address = writtenAddress(t);
    serveRun(t);
    const store = createStore();
    for (const mode of ['roundtrip', 'oneway'])
      store.forms[mode] = { ...emptyForm(), adults: '1', start: '2027-03-20' };
    const fields = searchFields(store.forms.roundtrip, 'roundtrip');
    await searched(store, result(1, 'Rome'), 'aaaa', fields);

    before(store);
    await openMarketCompare(store, { ...PAIR, mode: 'roundtrip' });
    assert.equal(address().get('flight'), 'row');
    assert.equal(address().get('compare'), 'true');
    closeMarketCompare(store);
    after(store);

    assert.equal(address().get('compare'), null);
    assert.equal(address().get('mode'), store.mode);
    assert.equal(address().get('adults'), store.forms[store.mode].adults);
    assert.equal(address().get('flight'), flight);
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
