import assert from 'node:assert/strict';
import test from 'node:test';
import { connectionMarks } from '../../src/flight_search/web_assets/view-model.js';

// The mark of each connection on a flight card (design note P3 §5.1, §10):
// `long` from 3h (LOG-DECISION-76), `night` when the connection crosses
// midnight or arrives before 05:00, night before long; a change of airport
// shows the next airport (LOG-DECISION-77).

function leg(origin, destination, departure, arrival) {
  return { origin, destination, departure, arrival };
}

// Two legs over `via`, with the arrival at and the departure from `via`
// given as local timestamps; `next` is the airport of the second leg.
function connection(arrival, departure, minutes, via = 'ATH', next = via) {
  return {
    legs: [
      leg('MUC', via, '2027-03-24T10:20:00', arrival),
      leg(next, 'KGS', departure, '2027-03-25T12:00:00'),
    ],
    layovers: [{ airport: via, minutes }],
  };
}

for (const [scenario, arrival, departure, minutes, warning] of [
  [
    'a short connection',
    '2027-03-24T13:20:00',
    '2027-03-24T14:40:00',
    80,
    null,
  ],
  [
    'a connection a minute under three hours',
    '2027-03-24T13:20:00',
    '2027-03-24T16:19:00',
    179,
    null,
  ],
  [
    'a connection of three hours',
    '2027-03-24T13:20:00',
    '2027-03-24T16:20:00',
    180,
    'long',
  ],
  [
    'a connection of 3h 25m',
    '2027-03-24T13:20:00',
    '2027-03-24T16:45:00',
    205,
    'long',
  ],
  [
    'a connection across midnight',
    '2027-03-24T21:55:00',
    '2027-03-25T08:15:00',
    620,
    'night',
  ],
  [
    'a connection after an arrival at 01:30',
    '2027-03-25T01:30:00',
    '2027-03-25T06:00:00',
    270,
    'night',
  ],
  [
    'a short connection after an arrival at 04:59',
    '2027-03-25T04:59:00',
    '2027-03-25T06:00:00',
    61,
    'night',
  ],
  [
    'a short connection after an arrival at 05:00',
    '2027-03-25T05:00:00',
    '2027-03-25T06:00:00',
    60,
    null,
  ],
]) {
  test(`${scenario} is marked ${warning ?? 'without a warning'}`, () => {
    assert.deepEqual(connectionMarks(connection(arrival, departure, minutes)), [
      { airport: 'ATH', next: 'ATH', minutes, warning },
    ]);
  });
}

test('a long connection across midnight warns of the night', () => {
  const [mark] = connectionMarks(
    connection('2027-03-24T22:40:00', '2027-03-25T13:45:00', 905),
  );

  assert.equal(mark.warning, 'night');
});

test('a change of airport names the airport of the next flight', () => {
  // A change of airport has no warning word of its own: the warning stays
  // null | long | night, and the card colours the mark amber because `next` differs from `airport`.
  const [mark] = connectionMarks(
    connection('2027-03-24T13:20:00', '2027-03-24T15:00:00', 100, 'LGW', 'STN'),
  );

  assert.deepEqual(mark, {
    airport: 'LGW',
    next: 'STN',
    minutes: 100,
    warning: null,
  });
});

test('a long change of airport still warns of its length', () => {
  const [mark] = connectionMarks(
    connection('2027-03-24T13:20:00', '2027-03-24T17:00:00', 220, 'LGW', 'STN'),
  );

  assert.deepEqual(mark, {
    airport: 'LGW',
    next: 'STN',
    minutes: 220,
    warning: 'long',
  });
});

test('a direct flight has no connection mark', () => {
  const direct = {
    legs: [leg('ATH', 'MUC', '2027-03-28T08:25:00', '2027-03-28T10:05:00')],
    layovers: [],
  };

  assert.deepEqual(connectionMarks(direct), []);
});

test('each connection of a flight with two stops gets its own mark', () => {
  const option = {
    legs: [
      leg('MUC', 'VIE', '2027-03-24T06:00:00', '2027-03-24T07:00:00'),
      leg('VIE', 'ATH', '2027-03-24T08:00:00', '2027-03-24T11:00:00'),
      leg('ATH', 'KGS', '2027-03-24T15:30:00', '2027-03-24T16:30:00'),
    ],
    layovers: [
      { airport: 'VIE', minutes: 60 },
      { airport: 'ATH', minutes: 270 },
    ],
  };

  assert.deepEqual(connectionMarks(option), [
    { airport: 'VIE', next: 'VIE', minutes: 60, warning: null },
    { airport: 'ATH', next: 'ATH', minutes: 270, warning: 'long' },
  ]);
});
