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
  vendorLinks,
  vendorPagesLabel,
  winnerText,
} from '../../src/flight_search/web_assets/market-compare.js';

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
    confirmed: { status: 'full', vendor: 'OTA', booking_url: 'https://x' },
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

test('the vendor column deduplicates identical links and labels', () => {
  assert.deepEqual(vendorLinks(market), [{ label: 'OTA', url: 'https://x' }]);
  assert.deepEqual(
    vendorLinks({
      outbound: { confirmed: { status: 'full', airline_direct: true } },
      return: null,
    }),
    [{ label: 'Airline direct', url: undefined }],
  );
  assert.deepEqual(
    vendorLinks({
      outbound: { confirmed: { status: 'full', airline_direct: false } },
      return: null,
    }),
    [{ label: 'Vendor', url: undefined }],
  );
});

test('the estimate reads in whole minutes and a page range', () => {
  assert.equal(estimateDuration(90), '2 minutes');
  assert.equal(estimateDuration(30), '1 minute');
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
  };
  assert.deepEqual(progressOf(comparison), { done: 3, total: 9 });
  assert.deepEqual(progressOf({ ...comparison, phase: 'vendors' }), {
    done: 1,
    total: 6,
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
