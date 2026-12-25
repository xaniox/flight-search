import assert from 'node:assert/strict';
import test from 'node:test';
import * as refreshMarks from '../../src/flight_search/web_assets/refresh-marks.js';

// What the page says about a refresh: how a price changed, the notice above the results that offers to refresh all
// cities, and the notice of the job.

const { priceChange, refreshText } = refreshMarks;

const keys = (price) => ({ price, travel: 200, stops: 0 });

for (const [scenario, price, was, change] of [
  ['fell', 83, 89, { was: 89, difference: 6, cheaper: true }],
  ['rose', 95.5, 89, { was: 89, difference: 6.5, cheaper: false }],
  ['did not change', 89, undefined, null],
]) {
  test(`a price that ${scenario} shows ${change ? 'its first price and the difference' : 'no change'}`, () => {
    assert.deepEqual(priceChange(price, was), change);
  });
}

// A one-way result whose cities have the given number of stale prices, and a
// fresh one each.
function staleCities(counts) {
  const options = {};
  const cities = Object.entries(counts).map(([name, count]) => {
    const key = `city:${name}`;
    const rows = Array.from({ length: count + 1 }, (_, rank) => {
      const id = `${key}-${rank}`;
      options[id] = { stale: rank < count };
      return { id, rank, keys: keys(100) };
    });
    return { key, name, country: 'XX', rows, gone: [], stale: count };
  });
  return {
    mode: 'oneway',
    refreshable: true,
    stale_after_seconds: 86_400,
    max_requests: 200,
    options,
    cities,
  };
}

const three = { Rome: 3, Barcelona: 2, Lisbon: 2 };

for (const [scenario, counts, requests, text, action] of [
  [
    'three cities',
    three,
    6,
    '7 prices in Rome, Barcelona and Lisbon are older than 24 hours.',
    'Refresh all · ≈ 6 requests',
  ],
  [
    'two of three cities',
    { ...three, Barcelona: 0 },
    1,
    '5 prices in Rome and Lisbon are older than 24 hours.',
    'Refresh all · ≈ 1 request',
  ],
  [
    'a single city',
    { Rome: 3 },
    0,
    '3 prices in Rome are older than 24 hours.',
    'Refresh all · no request needed',
  ],
  [
    'more than three cities',
    { ...three, Palma: 1, Porto: 1 },
    10,
    '9 prices in Rome, Barcelona, Lisbon and 2 more are older than 24 hours.',
    'Refresh all · ≈ 10 requests',
  ],
]) {
  test(`the offer to refresh all names the stale prices of ${scenario} and the cost`, () => {
    const estimate = { requests, over_limit: false };
    const offer = refreshMarks.refreshAllOffer(staleCities(counts), estimate);
    assert.equal(`${offer.prices} ${offer.where}`, text);
    assert.match(offer.prices, /^\d+ prices$/);
    assert.equal(offer.warning, null);
    assert.equal(offer.action, action);
  });
}

test('the offer to refresh all warns above max requests', () => {
  const estimate = { requests: 240, over_limit: true };
  const offer = refreshMarks.refreshAllOffer(staleCities(three), estimate);
  assert.equal(
    offer.warning,
    '⚠ ≈ 240 requests, more than max requests (200). Google may throttle you.',
  );
  assert.equal(offer.action, 'Refresh anyway · ≈ 240');
});

for (const [scenario, data] of [
  ['stale prices', staleCities({ Rome: 0, Lisbon: 0 })],
  ['the cache', { ...staleCities(three), refreshable: false }],
]) {
  test(`without ${scenario} there is no offer to refresh all`, () => {
    assert.equal(refreshMarks.refreshAllOffer(data, null), null);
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

const ofAll = (refresh, cities, skipped = []) => ({
  ...refresh,
  scope: 'all',
  cities,
  skipped,
});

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
    'that took changed prices from the cache',
    ended({ prices: 4, cheaper: 3, gone: 1, requests: 0 }),
    'Refresh: 4 prices · 3 cheaper · 1 gone · no request needed',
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
  [
    'of all cities',
    ofAll(ended({ prices: 7, cheaper: 3, dearer: 2 }), ['a', 'b', 'c']),
    'Refresh: 7 prices in 3 cities · 3 cheaper · 2 dearer · 2 unchanged',
  ],
  [
    'of all cities but one with a job',
    ofAll(ended({ prices: 5, cheaper: 5 }), ['a', 'b'], ['c']),
    'Refresh: 5 prices in 2 cities · 5 cheaper · 1 city skipped, a job was running',
  ],
]) {
  test(`the notice of a refresh ${scenario}`, () => {
    assert.equal(refreshText(refresh), text);
  });
}
