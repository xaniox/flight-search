import assert from 'node:assert/strict';
import test from 'node:test';
import { datePairRows } from '../../src/flight_search/web_assets/view-model.js';

// Design note P4 §5.1: one row of `Complete pairs` per date pair of a city,
// over all its airports (LOG-DECISION-89), with every combination of an
// outbound flight of the departure day and a return flight of the return day
// that the run lists in `outbound_choices` (LOG-REQUIREMENT-22,
// LOG-DECISION-88). A combination is named `outboundId:returnId`
// (LOG-REQUIREMENT-26, LOG-DECISION-81). The card shows the first combination
// of the current sort (LOG-DECISION-90); combinations of the same price go
// by fewer stops, then shorter travel, then earlier outbound and return
// (LOG-DECISION-91).
const PRICE = { key: 'price', ascending: true };
const PRICE_DOWN = { key: 'price', ascending: false };
const TRAVEL = { key: 'travel', ascending: true };

function option(departure, price, { stops = 0, duration = 150 } = {}) {
  return { departure, price, stops, duration, legs: [], layovers: [] };
}

// The date pair 24–28 Mar 2027 of the design note's pictures, plus a second
// return day, 29 Mar, of the same departure day.
const options = {
  'out-1020': option('2027-03-24T10:20', 232, { stops: 1, duration: 315 }),
  'out-1105': option('2027-03-24T11:05', 236),
  'out-1825': option('2027-03-24T18:25', 382),
  'ret-0825': option('2027-03-28T08:25', 61, { duration: 160 }),
  'ret-1605': option('2027-03-28T16:05', 71, { duration: 160 }),
  'ret-0900': option('2027-03-29T09:00', 40, { duration: 160 }),
  'fco-out': option('2027-03-26T07:40', 47, { duration: 120 }),
  'cia-out': option('2027-03-26T07:10', 32, { duration: 130 }),
  'fco-ret': option('2027-03-28T20:05', 75, { duration: 120 }),
  'cia-ret': option('2027-03-28T20:05', 60, { duration: 130 }),
};

function entry(outboundId, returnId, keys = null) {
  const out = options[outboundId];
  const back = options[returnId];
  return {
    id: returnId,
    date: back.departure.slice(0, 10),
    keys: keys ?? {
      price: out.price + back.price,
      travel: out.duration + back.duration,
      stops: out.stops + back.stops,
    },
    rank: 0,
    stay_minutes: 5000,
  };
}

function group(cityKey, city, country, date, ids) {
  return { city_key: cityKey, city, country, date, options: ids };
}

const choices = {
  options,
  outbound_groups: [
    group('ATH', 'Athens', 'GR', '2027-03-24', [
      'out-1825',
      'out-1020',
      'out-1105',
    ]),
    group('ROM', 'Rome', 'IT', '2027-03-26', ['fco-out', 'cia-out']),
  ],
  returns_by_outbound: {
    'out-1020': ['ret-0825', 'ret-1605', 'ret-0900'].map((id) =>
      entry('out-1020', id),
    ),
    'out-1105': ['ret-0825', 'ret-1605', 'ret-0900'].map((id) =>
      entry('out-1105', id),
    ),
    'out-1825': ['ret-0825', 'ret-1605', 'ret-0900'].map((id) =>
      entry('out-1825', id),
    ),
    'fco-out': ['fco-ret', 'cia-ret'].map((id) => entry('fco-out', id)),
    'cia-out': ['fco-ret', 'cia-ret'].map((id) => entry('cia-out', id)),
  },
};

function pair(id, cityKey, city, country, outboundId, returnId, rank) {
  const out = options[outboundId];
  const back = options[returnId];
  const depart = out.departure.slice(0, 10);
  const ret = back.departure.slice(0, 10);
  return {
    id,
    city_key: cityKey,
    city,
    country,
    depart_date: depart,
    return_date: ret,
    nights: (Date.parse(ret) - Date.parse(depart)) / 86_400_000,
    total: out.price + back.price,
    currency: 'EUR',
    keys: entry(outboundId, returnId).keys,
    rank,
    outbound: out,
    return: back,
    stay_minutes: 5000,
  };
}

const athens = pair('p-ath', 'ATH', 'Athens', 'GR', 'out-1020', 'ret-0825', 2);
const athensLater = pair(
  'p-ath-29',
  'ATH',
  'Athens',
  'GR',
  'out-1020',
  'ret-0900',
  0,
);
// The search core confirms one pair per airport of Rome on the same date pair.
const romeCiampino = pair(
  'p-cia',
  'ROM',
  'Rome',
  'IT',
  'cia-out',
  'cia-ret',
  7,
);
const romeFiumicino = pair(
  'p-fco',
  'ROM',
  'Rome',
  'IT',
  'fco-out',
  'fco-ret',
  3,
);

function rowOf(rows, ret) {
  return rows.find((row) => row.ret === ret);
}

function ids(row) {
  return row.combinations.map((combination) => combination.id);
}

test('a date pair lists every outbound of its day with every return of its return day', () => {
  const row = rowOf(
    datePairRows([athens, athensLater], choices, PRICE),
    '2027-03-28',
  );

  assert.deepEqual(
    ids(row).sort(),
    [
      'out-1020:ret-0825',
      'out-1020:ret-1605',
      'out-1105:ret-0825',
      'out-1105:ret-1605',
      'out-1825:ret-0825',
      'out-1825:ret-1605',
    ].sort(),
  );
});

test('a return of another day belongs to the row of its own date pair', () => {
  const rows = datePairRows([athens, athensLater], choices, PRICE);
  const later = rowOf(rows, '2027-03-29');

  assert.equal(rows.length, 2);
  assert.notEqual(rows[0].id, rows[1].id);
  assert.deepEqual(
    ids(later).sort(),
    ['out-1020:ret-0900', 'out-1105:ret-0900', 'out-1825:ret-0900'].sort(),
  );
});

test('a row names its city and its date pair', () => {
  const [row] = datePairRows([athens], choices, PRICE);

  assert.deepEqual(
    [row.cityKey, row.city, row.country, row.depart, row.ret, row.nights],
    ['ATH', 'Athens', 'GR', '2027-03-24', '2027-03-28', 4],
  );
});

test('a combination is named by the ids of its outbound and return flight and carries both', () => {
  const [row] = datePairRows([athens], choices, PRICE);
  const combination = row.combinations.find(
    (each) => each.id === 'out-1105:ret-1605',
  );

  assert.ok(combination, ids(row).join(', '));
  assert.equal(combination.outboundId, 'out-1105');
  assert.equal(combination.returnId, 'ret-1605');
  assert.deepEqual(combination.outbound, options['out-1105']);
  assert.deepEqual(combination.inbound, options['ret-1605']);
  assert.equal(combination.date, '2027-03-28');
  assert.deepEqual(combination.keys, { price: 307, travel: 310, stops: 0 });
  assert.equal(combination.stay_minutes, 5000);
});

test('the combinations follow the price sort and the row takes the keys of the first', () => {
  const [row] = datePairRows([athens], choices, PRICE);

  assert.deepEqual(ids(row), [
    'out-1020:ret-0825',
    'out-1105:ret-0825',
    'out-1020:ret-1605',
    'out-1105:ret-1605',
    'out-1825:ret-0825',
    'out-1825:ret-1605',
  ]);
  assert.deepEqual(row.keys, row.combinations[0].keys);
  assert.equal(row.price, 293);
});

// The head of a city says `from €…` and the fold `n more · €… – €…` from the
// price of each row, so the price is the cheapest combination of the date pair
// under any sort; the keys, which order the cards, stay those of the first
// combination (LOG-DECISION-90).
test('under the travel sort the fastest combination comes first and gives the row its keys', () => {
  const [row] = datePairRows([athens], choices, TRAVEL);

  // Four combinations take 310 minutes; the cheapest of them comes first.
  assert.equal(row.combinations[0].id, 'out-1105:ret-0825');
  assert.deepEqual(row.keys, { price: 297, travel: 310, stops: 0 });
  assert.equal(row.combinations.at(-1).id, 'out-1020:ret-1605');
  assert.equal(row.price, 293);
});

test('under the price sort turned around a row keeps the price of its cheapest combination', () => {
  const [row] = datePairRows([athens], choices, PRICE_DOWN);

  assert.equal(row.price, 293);
  assert.equal(row.keys.price, 453);
});

test('the airports of one date pair share one row with the best rank of its pairs', () => {
  const rows = datePairRows([romeCiampino, romeFiumicino], choices, PRICE);

  assert.equal(rows.length, 1);
  const [row] = rows;
  assert.equal(row.rank, 3);
  assert.deepEqual(ids(row), [
    'cia-out:cia-ret',
    'cia-out:fco-ret',
    'fco-out:cia-ret',
    'fco-out:fco-ret',
  ]);
});

test('a row takes its keys from its first combination, not from the pair of the search core', () => {
  // The core's pair of Fiumicino costs €122; the row starts with the cheapest
  // combination of all airports of the date pair.
  const [row] = datePairRows([romeFiumicino], choices, PRICE);

  assert.equal(row.combinations[0].id, 'cia-out:cia-ret');
  assert.deepEqual(row.keys, { price: 92, travel: 260, stops: 0 });
  assert.equal(row.rank, 3);
});

// Combinations of the same price (LOG-QUESTION-01, LOG-DECISION-91): fewer
// stops first, then shorter travel, then the earlier outbound, then the
// earlier return, by the local departure. The keys are set
// by hand, as the backend sends them.
const tieOptions = {
  A: option('2027-04-02T07:00', 100, { duration: 100 }),
  D: option('2027-04-02T08:00', 100, { duration: 100 }),
  B: option('2027-04-02T09:00', 100, { stops: 1, duration: 200 }),
  C: option('2027-04-02T12:00', 100, { duration: 130 }),
  R1: option('2027-04-04T10:00', 100, { duration: 100 }),
  R2: option('2027-04-04T20:00', 100, { duration: 100 }),
};
const tieKeys = {
  'A:R1': [200, 200, 0],
  'A:R2': [200, 200, 0],
  'D:R1': [200, 200, 0],
  'D:R2': [260, 200, 0],
  'B:R1': [200, 300, 1],
  'B:R2': [250, 300, 1],
  'C:R1': [200, 230, 0],
  'C:R2': [190, 230, 0],
};
const tieChoices = {
  options: tieOptions,
  outbound_groups: [
    group('TIE', 'Thessaloniki', 'GR', '2027-04-02', ['C', 'B', 'D', 'A']),
  ],
  returns_by_outbound: Object.fromEntries(
    ['A', 'B', 'C', 'D'].map((out) => [
      out,
      ['R2', 'R1'].map((back) => {
        const [price, travel, stops] = tieKeys[`${out}:${back}`];
        return {
          id: back,
          date: '2027-04-04',
          keys: { price, travel, stops },
          rank: 0,
          stay_minutes: 3000,
        };
      }),
    ]),
  ),
};
const tiePair = {
  id: 'p-tie',
  city_key: 'TIE',
  city: 'Thessaloniki',
  country: 'GR',
  depart_date: '2027-04-02',
  return_date: '2027-04-04',
  nights: 2,
  total: 190,
  currency: 'EUR',
  keys: { price: 190, travel: 230, stops: 0 },
  rank: 0,
  outbound: tieOptions.C,
  return: tieOptions.R2,
  stay_minutes: 3000,
};

test('at the same price fewer stops come first, then shorter travel, then the earlier outbound and return', () => {
  const [row] = datePairRows([tiePair], tieChoices, PRICE);

  assert.deepEqual(ids(row), [
    'C:R2',
    'A:R1',
    'A:R2',
    'D:R1',
    'C:R1',
    'B:R1',
    'B:R2',
    'D:R2',
  ]);
});

test('the order of the same price holds when the price sort turns around', () => {
  const [row] = datePairRows([tiePair], tieChoices, PRICE_DOWN);

  assert.deepEqual(ids(row), [
    'D:R2',
    'B:R2',
    'A:R1',
    'A:R2',
    'D:R1',
    'C:R1',
    'B:R1',
    'C:R2',
  ]);
});

test('a confirmed pair without combinations stays as the only combination of its row', () => {
  // Design note P4 §5.2: never drop a confirmed pair silently. Its id and
  // links stay open.
  // No outbound group of Lisbon lists these flights.
  const lisbon = pair(
    'p-lis',
    'LIS',
    'Lisbon',
    'PT',
    'out-1105',
    'ret-0825',
    5,
  );
  const [row] = datePairRows([lisbon], choices, PRICE);

  assert.equal(row.combinations.length, 1);
  const [only] = row.combinations;
  assert.deepEqual(only.outbound, lisbon.outbound);
  assert.deepEqual(only.inbound, lisbon.return);
  assert.deepEqual(only.keys, lisbon.keys);
  assert.deepEqual(row.keys, lisbon.keys);
  assert.equal(row.rank, 5);
});
