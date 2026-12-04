import assert from 'node:assert/strict';
import test from 'node:test';
import {
  cityGroups,
  keptSelection,
  onewayRows,
  outboundRows,
  pairRows,
  resultOrder,
  returnEntries,
} from '../../src/flight_search/web_assets/view-model.js';

function row(id, city, price, travel, stops, rank) {
  return {
    id,
    cityKey: city,
    city,
    country: 'XX',
    price,
    keys: { price, travel, stops },
    rank,
  };
}

const sortRows = [
  row('a', 'LIS', 100, 300, 2, 0),
  row('b', 'LIS', 150, 120, 0, 1),
  row('c', 'LIS', 120, 350, 1, 2),
];

for (const [key, ascending, order] of [
  ['price', true, ['a', 'c', 'b']],
  ['price', false, ['b', 'c', 'a']],
  ['travel', true, ['b', 'a', 'c']],
  ['travel', false, ['c', 'a', 'b']],
  ['stops', true, ['b', 'c', 'a']],
  ['stops', false, ['a', 'c', 'b']],
]) {
  test(`rows sort by ${key} ${ascending ? 'ascending' : 'descending'}`, () => {
    const groups = cityGroups(sortRows, { key, ascending });

    assert.equal(groups.length, 1);
    assert.deepEqual(
      groups[0].rows.map((item) => item.id),
      order,
    );
  });
}

for (const ascending of [true, false]) {
  test(`a tie goes to the lower price then the lower rank when stops sort ${ascending ? 'ascending' : 'descending'}`, () => {
    const rows = [
      row('dear', 'LIS', 130, 200, 1, 0),
      row('late', 'LIS', 90, 200, 1, 2),
      row('early', 'LIS', 90, 200, 1, 1),
    ];
    const groups = cityGroups(rows, { key: 'stops', ascending });

    assert.equal(groups.length, 1);
    assert.deepEqual(
      groups[0].rows.map((item) => item.id),
      ['early', 'late', 'dear'],
    );
  });
}

test('equal prices keep the rank order in both price directions', () => {
  const rows = [
    row('second', 'LIS', 90, 100, 0, 1),
    row('first', 'LIS', 90, 300, 2, 0),
  ];
  const orders = [true, false].map((ascending) =>
    cityGroups(rows, { key: 'price', ascending })[0].rows.map(
      (item) => item.id,
    ),
  );

  assert.deepEqual(orders, [
    ['first', 'second'],
    ['first', 'second'],
  ]);
});

test('cities follow their first row under the stops sort', () => {
  const rows = [
    row('lis-one-stop', 'LIS', 80, 200, 1, 0),
    row('fco-direct', 'FCO', 200, 150, 0, 1),
    row('lis-two-stops', 'LIS', 70, 300, 2, 2),
  ];
  const groups = cityGroups(rows, { key: 'stops', ascending: true });

  assert.deepEqual(
    groups.map((group) => group.key),
    ['FCO', 'LIS'],
  );
  assert.deepEqual(
    groups[1].rows.map((item) => item.id),
    ['lis-one-stop', 'lis-two-stops'],
  );
});

test('pair rows take keys and rank from the backend', () => {
  const pair = {
    id: 'p1',
    city: 'Lisbon',
    country: 'PT',
    city_key: 'LIS',
    total: 160,
    keys: { price: 160, travel: 500, stops: 3 },
    rank: 4,
    outbound: { duration: 1, stops: 0, price: 1 },
    return: { duration: 1, stops: 0, price: 1 },
  };
  const rows = pairRows([pair]);

  assert.equal(rows.length, 1);
  const [result] = rows;
  assert.deepEqual(result.keys, { price: 160, travel: 500, stops: 3 });
  assert.equal(result.rank, 4);
  assert.equal(result.price, 160);
});

function outboundChoices(keys) {
  return {
    options: {
      'out-1': {
        price: 100,
        duration: 200,
        stops: 1,
        arrival_utc: 1000,
        keys,
        rank: 3,
      },
      'ret-1': { price: 40, duration: 400, stops: 2, departure_utc: 2000 },
      'ret-2': { price: 90, duration: 100, stops: 0, departure_utc: 3000 },
    },
    outbound_groups: [
      {
        city_key: 'LIS',
        city: 'Lisbon',
        country: 'PT',
        date: '2026-12-04',
        options: ['out-1'],
      },
    ],
    returns_by_outbound: {
      'out-1': [
        {
          id: 'ret-1',
          date: '2026-12-06',
          keys: { price: 411, travel: 622, stops: 4 },
          rank: 9,
          stay_minutes: 60,
        },
        {
          id: 'ret-2',
          date: '2026-12-06',
          keys: { price: 433, travel: 344, stops: 2 },
          rank: 8,
          stay_minutes: 180,
        },
      ],
    },
  };
}

test('outbound rows take keys and rank from the backend', () => {
  const keys = { price: 777, travel: 888, stops: 9 };
  const rows = outboundRows(outboundChoices(keys));

  assert.equal(rows.length, 1);
  const [result] = rows;
  assert.deepEqual(result.keys, { price: 777, travel: 888, stops: 9 });
  assert.equal(result.rank, 3);
  assert.equal(result.price, 777);
});

test('an outbound without keys has no row', () => {
  assert.deepEqual(outboundRows(outboundChoices(null)), []);
});

for (const [key, ascending, order] of [
  ['stops', true, ['ret-2', 'ret-1']],
  ['stops', false, ['ret-1', 'ret-2']],
  ['travel', false, ['ret-1', 'ret-2']],
]) {
  test(`return entries sort by backend ${key} ${ascending ? 'ascending' : 'descending'}`, () => {
    const [outbound] = outboundRows(
      outboundChoices({ price: 140, travel: 300, stops: 1 }),
    );
    const { entries, cheapest } = returnEntries(outbound, { key, ascending });

    assert.equal(cheapest, 40);
    assert.deepEqual(
      entries.map((entry) => entry.id),
      order,
    );
    const byId = Object.fromEntries(entries.map((entry) => [entry.id, entry]));
    assert.deepEqual(byId['ret-1'].keys, { price: 411, travel: 622, stops: 4 });
    assert.deepEqual(byId['ret-2'].keys, { price: 433, travel: 344, stops: 2 });
    assert.equal(byId['ret-1'].rank, 9);
    assert.equal(byId['ret-2'].stay_minutes, 180);
    assert.equal(byId['ret-2'].date, '2026-12-06');
  });
}

for (const [scenario, cityRows, selected] of [
  ['the selected ID still exists', ['slow', 'fast', 'selected'], 'selected'],
  ['the selected ID is gone but its city remains', ['slow', 'fast'], 'fast'],
  ['the previously selected city is gone', [], 'fastest-overall'],
]) {
  test(`kept selection follows the current sort when ${scenario}`, () => {
    const previous = [
      row('slow', 'LIS', 90, 300, 0, 0),
      row('fast', 'LIS', 180, 180, 0, 1),
      row('selected', 'LIS', 130, 240, 0, 2),
    ];
    const rows = [
      row('cheapest-overall', 'FCO', 80, 220, 0, 3),
      row('fastest-overall', 'FCO', 200, 120, 0, 4),
      ...previous.filter((item) => cityRows.includes(item.id)),
    ];

    assert.equal(
      keptSelection(rows, previous, 'selected', {
        key: 'travel',
        ascending: true,
      }),
      selected,
    );
  });
}

// Design note P3 §5.2: the chosen return flight is kept with keptSelection
// and no previous rows (LOG-DECISION-78). Return entries carry no city.
function returnEntry(id, price, travel, rank) {
  return { id, price, keys: { price, travel, stops: 0 }, rank };
}

const returnRows = [
  returnEntry('morning', 120, 160, 0),
  returnEntry('evening', 115, 170, 1),
  returnEntry('night', 140, 150, 2),
];

test('without previous rows an offered return stays chosen under any sort', () => {
  // `morning` is first in none of these sorts.
  for (const sort of [
    { key: 'price', ascending: true },
    { key: 'price', ascending: false },
    { key: 'travel', ascending: true },
    { key: 'travel', ascending: false },
  ])
    assert.equal(
      keptSelection(returnRows, [], 'morning', sort),
      'morning',
      JSON.stringify(sort),
    );
});

for (const [scenario, id, sort, selected] of [
  [
    'a return no longer offered gives way to the cheapest',
    'gone',
    { key: 'price', ascending: true },
    'evening',
  ],
  [
    'a return no longer offered gives way to the first of the travel sort',
    'gone',
    { key: 'travel', ascending: true },
    'night',
  ],
  [
    'no chosen return starts with the first of the sort',
    null,
    { key: 'price', ascending: false },
    'night',
  ],
]) {
  test(`without previous rows ${scenario}`, () => {
    assert.equal(keptSelection(returnRows, [], id, sort), selected);
  });
}

test('without previous rows the best of all cities is kept, not of one city', () => {
  const rows = [
    row('lisbon', 'LIS', 120, 200, 0, 0),
    row('rome', 'FCO', 90, 200, 0, 1),
  ];

  assert.equal(
    keptSelection(rows, [], 'gone', { key: 'price', ascending: true }),
    'rome',
  );
});

test('without any rows nothing is kept', () => {
  assert.equal(
    keptSelection([], [], 'gone', { key: 'price', ascending: true }),
    null,
  );
});

test('one-way rows keep city details and backend rank for tied prices', () => {
  const keys = { price: 100, travel: 120, stops: 0 };
  const day = '2027-03-05';
  const options = {
    rome: { destination: 'FCO' },
    lisbon: { destination: 'LIS' },
  };
  const data = {
    options,
    cities: [
      {
        key: 'FCO',
        name: 'Rome',
        country: 'IT',
        rows: [{ id: 'rome', date: day, keys, rank: 1 }],
      },
      {
        key: 'LIS',
        name: 'Lisbon',
        country: 'PT',
        rows: [{ id: 'lisbon', date: day, keys, rank: 0 }],
      },
    ],
  };
  const rows = onewayRows(data).sort(
    resultOrder({ key: 'price', ascending: true }),
  );

  assert.deepEqual(
    rows.map((item) => item.id),
    ['lisbon', 'rome'],
  );
  assert.deepEqual(rows[0], {
    id: 'lisbon',
    date: day,
    keys: { price: 100, travel: 120, stops: 0 },
    rank: 0,
    option: { destination: 'LIS' },
    city: 'Lisbon',
    country: 'PT',
    cityKey: 'LIS',
    price: 100,
  });
});
