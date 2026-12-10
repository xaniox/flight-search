import assert from 'node:assert/strict';
import test from 'node:test';
import {
  cachedTime,
  priceAge,
  staleLabel,
} from '../../src/flight_search/web_assets/format.js';

// The age of a price, from the `fetched_at` of the view model to now, in
// English words: the largest whole unit, rounded down. The short form is the
// visible text of the age mark, the long one its accessible name.

const short = { short: true };

const now = new Date('2027-01-15T12:00:00Z');
const before = (seconds) =>
  new Date(now.getTime() - seconds * 1000).toISOString();

test('a price fetched less than a minute ago is from just now', () => {
  assert.equal(priceAge(before(0), now), 'just now');
  assert.equal(priceAge(before(59), now), 'just now');
  assert.equal(priceAge(before(59), now, short), 'just now');
});

test('a fetch time after now reads as just now', () => {
  assert.equal(priceAge(before(-120), now), 'just now');
});

test('a price under an hour old counts its minutes', () => {
  assert.equal(priceAge(before(60), now), '1 minute ago');
  assert.equal(priceAge(before(59 * 60 + 59), now), '59 minutes ago');
  assert.equal(priceAge(before(60), now, short), '1m ago');
  assert.equal(priceAge(before(59 * 60 + 59), now, short), '59m ago');
});

test('a price under a day old counts its hours', () => {
  assert.equal(priceAge(before(3600), now), '1 hour ago');
  assert.equal(priceAge(before(23 * 3600 + 3599), now), '23 hours ago');
  assert.equal(priceAge(before(3600), now, short), '1h ago');
  assert.equal(priceAge(before(23 * 3600 + 3599), now, short), '23h ago');
});

test('an older price counts its days', () => {
  assert.equal(priceAge(before(86_400), now), '1 day ago');
  assert.equal(priceAge(before(25 * 3600), now), '1 day ago');
  assert.equal(priceAge(before(30 * 86_400), now), '30 days ago');
  assert.equal(priceAge(before(86_400), now, short), '1d ago');
  assert.equal(priceAge(before(30 * 86_400), now, short), '30d ago');
});

test('the fetch time is read as the view model sends it', () => {
  assert.equal(priceAge('2027-01-13T12:00:00Z', now), '2 days ago');
});

// The absolute time a price was cached, for the age pill's title and
// accessible name: day, month and 24-hour clock in the given time zone, the
// browser's own by default.

test('the cached time reads like 8 Dec 14:32', () => {
  assert.equal(cachedTime('2026-12-08T14:32:00Z', 'UTC'), '8 Dec 14:32');
  assert.equal(cachedTime('2026-12-08T09:05:59Z', 'UTC'), '8 Dec 09:05');
});

test('the cached time is the local time of the time zone', () => {
  assert.equal(
    cachedTime('2026-12-08T23:30:00Z', 'Europe/Berlin'),
    '9 Dec 00:30',
  );
});

// What a screen reader hears of a stale price: the long age and the cached
// time.

test('a stale price is announced with its long age and cached time', () => {
  assert.equal(
    staleLabel('2027-01-13T12:00:00Z', now, 'UTC'),
    'Price from 2 days ago, cached 13 Jan 12:00, may have changed',
  );
});
