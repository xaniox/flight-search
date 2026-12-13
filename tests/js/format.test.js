import assert from 'node:assert/strict';
import test from 'node:test';
import * as format from '../../src/flight_search/web_assets/format.js';
import { dayOptions } from '../../src/flight_search/web_assets/store.js';

// The English interface formats dates, times, prices and durations as en-GB
// with month names.

test('a day with its weekday reads like Wed 24 Mar', () => {
  assert.equal(format.dayLabel('2027-03-24'), 'Wed 24 Mar');
  assert.equal(format.dayLabel('2027-03-01'), 'Mon 1 Mar');
  assert.equal(format.dayLabel('2027-04-04'), 'Sun 4 Apr');
});

test('a full date reads like 24 Mar 2027', () => {
  assert.equal(format.dateLabel('2027-03-24'), '24 Mar 2027');
  assert.equal(format.dateLabel('2027-03-05'), '5 Mar 2027');
  assert.equal(format.dateLabel('2026-12-31'), '31 Dec 2026');
});

test('a span inside one month names month and year once', () => {
  assert.equal(format.dateRange('2027-03-24', '2027-03-28'), '24–28 Mar 2027');
});

test('a span across two months names both months and the year once', () => {
  assert.equal(
    format.dateRange('2027-03-28', '2027-04-02'),
    '28 Mar – 2 Apr 2027',
  );
});

test('a span across the turn of the year names both years', () => {
  assert.equal(
    format.dateRange('2026-12-30', '2027-01-03'),
    '30 Dec 2026 – 3 Jan 2027',
  );
});

test('a span of one day is that date', () => {
  assert.equal(format.dateRange('2027-03-24', '2027-03-24'), '24 Mar 2027');
});

test('a local time is shown on the 24-hour clock', () => {
  assert.equal(format.localTime('2027-03-24T07:05:00'), '07:05');
  assert.equal(format.localTime('2027-03-24T18:40:00'), '18:40');
});

test('an arrival on a later day than the departure carries +1', () => {
  assert.equal(
    format.arrivalTime('2027-03-24T09:15:00', '2027-03-24T11:40:00'),
    '11:40',
  );
  assert.equal(
    format.arrivalTime('2027-03-24T22:10:00', '2027-03-25T01:25:00'),
    '01:25 +1',
  );
});

test('the weekdays read Mon to Sun in the form and in the matrix', () => {
  assert.deepEqual(
    dayOptions.map(([, label]) => label),
    ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
  );
  const week = [22, 23, 24, 25, 26, 27, 28].map((day) =>
    format.dayLabel(`2027-03-${day}`),
  );
  assert.deepEqual(week, [
    'Mon 22 Mar',
    'Tue 23 Mar',
    'Wed 24 Mar',
    'Thu 25 Mar',
    'Fri 26 Mar',
    'Sat 27 Mar',
    'Sun 28 Mar',
  ]);
});

test('a whole price has no cents', () => {
  assert.equal(format.money(293, 'EUR'), '€293');
  assert.equal(format.money(0, 'EUR'), '€0');
  assert.equal(format.money(1293, 'EUR'), '€1,293');
});

test('a price with cents shows two decimals', () => {
  assert.equal(format.money(293.5, 'EUR'), '€293.50');
  assert.equal(format.money(12.05, 'EUR'), '€12.05');
});

test('a price range joins two prices with a spaced en dash', () => {
  assert.equal(format.priceRange(120, 180, 'EUR'), '€120 – €180');
  assert.equal(format.priceRange(120, 120, 'EUR'), '€120');
});

test('a duration reads like 4h 15m', () => {
  assert.equal(format.duration(255), '4h 15m');
  assert.equal(format.duration(65), '1h 5m');
});

test('a duration leaves out a part that is zero', () => {
  assert.equal(format.duration(240), '4h');
  assert.equal(format.duration(45), '45m');
});

test('a stay at the destination counts days, hours and minutes', () => {
  assert.equal(
    format.stayLabel(2 * 1440 + 4 * 60 + 30),
    '2d 4h 30m at destination',
  );
  assert.equal(format.stayLabel(4 * 60 + 30), '4h 30m at destination');
  assert.equal(format.stayLabel(3 * 1440), '3d at destination');
});

test('an unknown stay says so', () => {
  assert.equal(format.stayLabel(null), 'Length of stay unknown');
  assert.equal(format.stayLabel(-5), 'Length of stay unknown');
});

test('countries are named in English', () => {
  assert.equal(format.countryName('GR'), 'Greece');
  assert.equal(format.countryName('IT'), 'Italy');
  assert.equal(format.countryName('DE'), 'Germany');
});

// The card raises the next-day mark, so the number of days comes apart from the arrival time.
test('the days between a local departure and a local arrival are counted', () => {
  assert.equal(
    format.daysLater('2027-03-24T18:25:00', '2027-03-24T21:55:00'),
    0,
  );
  assert.equal(
    format.daysLater('2027-03-24T18:25:00', '2027-03-25T07:45:00'),
    1,
  );
  assert.equal(
    format.daysLater('2027-03-24T22:10:00', '2027-03-26T06:00:00'),
    2,
  );
});

test('the days later run across the end of a month and of a year', () => {
  assert.equal(
    format.daysLater('2027-03-31T22:10:00', '2027-04-01T01:25:00'),
    1,
  );
  assert.equal(
    format.daysLater('2026-12-31T23:30:00', '2027-01-01T02:00:00'),
    1,
  );
});

// Like arrivalTime, the cards mark only later days; an arrival on the local
// day before the departure gets no mark instead of `+-1`.
test('an arrival on the local day before the departure is no day later', () => {
  assert.equal(
    format.daysLater('2027-01-03T00:30:00', '2027-01-02T22:10:00'),
    0,
  );
});

test('the flight numbers of an option name airline and number of each leg', () => {
  const leg = (airline, number) => ({
    airline,
    flight_number: number,
    airline_name: 'Aegean Airlines',
  });

  assert.equal(format.flightNumbers({ legs: [leg('A3', '802')] }), 'A3802');
  assert.equal(
    format.flightNumbers({ legs: [leg('A3', '501'), leg('A3', '117')] }),
    'A3501, A3117',
  );
});

test('seconds read in their largest whole unit, a day as 24 hours', () => {
  assert.equal(format.durationText(30 * 24 * 3600), '30 days');
  assert.equal(format.durationText(2 * 24 * 3600), '2 days');
  assert.equal(format.durationText(36 * 3600), '36 hours');
  assert.equal(format.durationText(24 * 3600), '24 hours');
  assert.equal(format.durationText(3600), '1 hour');
  assert.equal(format.durationText(5400), '90 minutes');
  assert.equal(format.durationText(60), '1 minute');
  assert.equal(format.durationText(45), '45 seconds');
  assert.equal(format.durationText(1), '1 second');
});

test('the time of a check reads as the hour and minute in its time zone', () => {
  assert.equal(
    format.checkedTime('2026-12-13T11:04:00+00:00', 'Europe/Berlin'),
    '12:04',
  );
  assert.equal(
    format.checkedTime('2026-12-13T08:05:00Z', 'Europe/Berlin'),
    '09:05',
  );
});
