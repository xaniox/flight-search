import assert from 'node:assert/strict';
import test from 'node:test';
import {
  priceChange,
  refreshText,
  staleCount,
} from '../../src/flight_search/web_assets/refresh-marks.js';

// What the page says about a refresh: how many prices of a city are stale,
// how a price changed, and the notice of the job.

const keys = (price) => ({ price, travel: 200, stops: 0 });

const oneway = {
  mode: 'oneway',
  refreshable: true,
  options: {
    'lis-1': { stale: true },
    'lis-2': { stale: false },
    'lis-3': { stale: true },
    'rom-1': { stale: true },
  },
  cities: [
    ['LIS', ['lis-1', 'lis-2', 'lis-3']],
    ['ROM', ['rom-1']],
  ].map(([key, ids]) => ({
    key,
    name: key,
    country: 'XX',
    rows: ids.map((id, rank) => ({ id, rank, keys: keys(100) })),
    gone: [],
  })),
};

const FRIDAYS = ['2027-03-05', '2027-03-12', '2027-03-19'];
const SUNDAYS = ['2027-03-07', '2027-03-14', '2027-03-21'];

// A round trip on three weekends. Each weekend has one flight out and the
// flights back of `backs`, given as whether that combination is stale; the
// first is the cheapest. The first weekend is confirmed twice, over two
// airports.
function roundtrip(cityKey, backs) {
  const options = {};
  const returns = {};
  const groups = [];
  const pairs = [];
  for (const [week, stales] of backs.entries()) {
    const [depart, ret] = [FRIDAYS[week], SUNDAYS[week]];
    const out = `${cityKey}-out-${week}`;
    options[out] = { departure: `${depart}T09:00`, price: 50 };
    returns[out] = stales.map((stale, index) => {
      const id = `${cityKey}-back-${week}-${index}`;
      options[id] = { departure: `${ret}T1${index}:00`, price: 50 + index };
      return { id, date: ret, rank: index, keys: keys(100 + index), stale };
    });
    groups.push({
      city_key: cityKey,
      city: cityKey,
      country: 'XX',
      date: depart,
      options: [out],
    });
    for (const airport of week === 0 ? ['a', 'b'] : ['a'])
      pairs.push({
        id: `${out}-${airport}`,
        city_key: cityKey,
        city: cityKey,
        country: 'XX',
        depart_date: depart,
        return_date: ret,
        nights: 2,
        rank: pairs.length,
        keys: keys(100),
        stale: stales[0],
      });
  }
  return {
    mode: 'roundtrip',
    refreshable: true,
    pairs,
    outbound_choices: {
      options,
      outbound_groups: groups,
      returns_by_outbound: returns,
    },
  };
}

// The second weekend is stale only in its dearer combination.
const weekends = roundtrip('LIS', [
  [true, true],
  [false, true],
  [false, false],
]);

for (const [scenario, data, city, count] of [
  ['one-way counts its flights', oneway, 'LIS', 2],
  ['one-way counts no other city', oneway, 'ROM', 1],
  ['a round trip counts its date pairs, not combinations', weekends, 'LIS', 2],
  ['a round trip counts no other city', weekends, 'ROM', 0],
  [
    'one-way without the cache counts none',
    { ...oneway, refreshable: false },
    'LIS',
    0,
  ],
  [
    'a round trip without the cache counts none',
    { ...weekends, refreshable: false },
    'LIS',
    0,
  ],
]) {
  test(`stale prices of a city: ${scenario}`, () => {
    assert.equal(staleCount(data, city), count);
  });
}

for (const [scenario, price, was, change] of [
  ['fell', 83, 89, { was: 89, difference: 6, cheaper: true }],
  ['rose', 95.5, 89, { was: 89, difference: 6.5, cheaper: false }],
  ['did not change', 89, undefined, null],
]) {
  test(`a price that ${scenario} shows ${change ? 'its first price and the difference' : 'no change'}`, () => {
    assert.deepEqual(priceChange(price, was), change);
  });
}

const running = (done, total) => ({ status: 'running', done, total });

function ended(changes, status = 'done') {
  const summary = {
    prices: 0,
    cheaper: 0,
    dearer: 0,
    gone: 0,
    requests: 3,
    paid: 0,
    ...changes,
  };
  return { status, done: summary.requests, total: 3, summary };
}

for (const [scenario, refresh, text] of [
  ['before its first answer', running(0, 3), 'Refresh · request 1 of 3'],
  ['after its last answer', running(3, 3), 'Refresh · request 3 of 3'],
  ['without a request to send', running(0, 0), 'Refresh'],
  [
    'with every kind of change',
    ended({ prices: 5, cheaper: 2, dearer: 1, gone: 1 }),
    'Refresh: 5 prices · 2 cheaper · 1 dearer · 1 gone · 1 unchanged',
  ],
  [
    'of a single price',
    ended({ prices: 1, dearer: 1 }),
    'Refresh: 1 price · 1 dearer',
  ],
  [
    'that found all prices fresh',
    ended({ prices: 2, requests: 0 }),
    'Refresh: 2 prices already fresh, no request needed',
  ],
  [
    'that only bought a price',
    ended({ prices: 2, cheaper: 1, requests: 0, paid: 1 }),
    'Refresh: 2 prices · 1 cheaper · 1 unchanged',
  ],
  [
    'that was cancelled',
    ended({ prices: 2, cheaper: 1 }, 'cancelled'),
    'Refresh: cancelled · 2 prices · 1 cheaper · 1 unchanged',
  ],
  [
    'that failed',
    { ...ended({ prices: 1, cheaper: 1 }, 'error'), error: 'Google failed.' },
    'Refresh failed · Google failed.',
  ],
]) {
  test(`the notice of a refresh ${scenario}`, () => {
    assert.equal(refreshText(refresh), text);
  });
}
