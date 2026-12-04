import assert from 'node:assert/strict';
import test from 'node:test';
import {
  cityGroups,
  keptSelection,
  matrixDates,
  matrixRows,
  onewayRows,
  outboundRows,
  overviewReturns,
  pairRows,
  resultOrder,
  returnEntries,
  visibleMatrixRows,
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

function marchDay(day) {
  return `2027-03-${String(day).padStart(2, '0')}`;
}

function matrixCityKey(index) {
  return `C${String(index).padStart(2, '0')}`;
}

function onewayMatrix(prices) {
  const days = 30;
  const cells = Object.fromEntries(
    Object.entries(prices).map(([key, found]) => [
      key,
      Array.from({ length: days }, (_, day) =>
        found[day] == null ? ['empty'] : ['found', found[day]],
      ),
    ]),
  );
  return {
    origins: ['FRA'],
    axis: {
      depart: Array.from({ length: days }, (_, day) => marchDay(day + 1)),
    },
    cities: Object.keys(prices).map((key) => ({ key, name: key, rows: [] })),
    matrix: { FRA: cells },
  };
}

test('matrix rows put the cheapest destination first and hide empty ones', () => {
  const prices = Object.fromEntries(
    Array.from({ length: 16 }, (_, index) => [
      matrixCityKey(index),
      [null, 200 - index],
    ]),
  );
  prices.TIE = [190];
  prices.NONE = [null];
  const data = onewayMatrix(prices);
  const [hidden, shown] = [false, true].map((showEmpty) =>
    matrixRows(data, 'FRA', { showEmpty }),
  );

  assert.deepEqual(
    hidden.slice(0, 6).map((item) => item.key),
    ['C15', 'C14', 'C13', 'C12', 'C11', 'C10'],
  );
  assert.equal(hidden[6].key, 'TIE');
  assert.equal(hidden.length, 17);
  assert.deepEqual(
    shown.map((item) => item.key),
    [...hidden.map((item) => item.key), 'NONE'],
  );
  assert.equal(shown.at(-1).minimum, Infinity);
});

test('visible matrix rows show the top 15 and one page of dates', () => {
  const prices = Object.fromEntries(
    Array.from({ length: 16 }, (_, index) => [
      matrixCityKey(index),
      Array(30).fill(100 + index),
    ]),
  );
  const data = onewayMatrix(prices);
  const rows = matrixRows(data, 'FRA', { showEmpty: false });
  const page = 1;
  const preview = visibleMatrixRows(rows, { page, showAll: false });
  const everything = visibleMatrixRows(rows, { page, showAll: true });

  assert.deepEqual(
    matrixDates(data.axis.depart, page),
    Array.from({ length: 14 }, (_, day) => marchDay(day + 15)),
  );
  assert.deepEqual(
    preview.map((item) => item.key),
    Array.from({ length: 15 }, (_, index) => matrixCityKey(index)),
  );
  assert.ok(preview.every((item) => item.cells.length === 14));
  assert.deepEqual(preview[0].cells[0], ['found', 100]);
  assert.equal(everything.length, 16);
});

function roundtripMatrix() {
  const days = ['2027-03-05', '2027-03-06', '2027-03-07', '2027-03-08'];
  return {
    type: 'roundtrip',
    origins: ['FRA'],
    axis: {
      depart: days,
      ret: days,
      return_columns: [[2, 3], [3], [], []],
    },
    cities: [
      { key: 'LIS', name: 'Lisbon', rows: [] },
      { key: 'FCO', name: 'Rome', rows: [] },
    ],
    matrix: {
      FRA: {
        overview: {
          LIS: [
            ['estimate', 90, { return: 2, alternatives: [] }],
            ['empty'],
            ['excluded'],
            ['excluded'],
          ],
          FCO: [
            ['found', 120, { return: 2, alternatives: [3] }],
            ['failed'],
            ['excluded'],
            ['excluded'],
          ],
        },
        pairs: {
          LIS: [{ 2: ['estimate', 90] }, {}, {}, {}],
          FCO: [
            { 2: ['found', 120], 3: ['estimate', 130] },
            { 3: ['failed'] },
            {},
            {},
          ],
        },
      },
    },
  };
}

test('round-trip matrix rows rank cities by confirmed or estimated price', () => {
  const rows = matrixRows(roundtripMatrix(), 'FRA', {
    variant: 'overview',
    showEmpty: false,
  });

  assert.deepEqual(
    rows.map((item) => [item.key, item.minimum]),
    [
      ['LIS', 90],
      ['FCO', 120],
    ],
  );
});

test('date-pair rows fill each return day of the chosen city', () => {
  const view = {
    variant: 'pairs',
    city: 'FCO',
    showEmpty: true,
    showAll: false,
    page: 0,
  };
  const rows = visibleMatrixRows(
    matrixRows(roundtripMatrix(), 'FRA', view),
    view,
  );

  assert.deepEqual(
    rows.map((item) => [item.key, item.cells]),
    [
      [
        '2027-03-05',
        [['excluded'], ['excluded'], ['found', 120], ['estimate', 130]],
      ],
      ['2027-03-06', [['excluded'], ['excluded'], ['excluded'], ['failed']]],
    ],
  );
});

test('an overview cell reads its return days from the pair cells', () => {
  const data = roundtripMatrix();

  assert.deepEqual(
    [
      overviewReturns(data, 'FRA', 'FCO', '2027-03-05'),
      overviewReturns(data, 'FRA', 'FCO', '2027-03-06'),
    ],
    [
      {
        day: '2027-03-07',
        alternatives: [{ day: '2027-03-08', cell: ['estimate', 130] }],
      },
      null,
    ],
  );
});

test('date pairs show every departure day without a price filter', () => {
  const view = { variant: 'pairs', city: 'FCO', showEmpty: false };
  const rows = matrixRows(roundtripMatrix(), 'FRA', view);

  assert.deepEqual(
    rows.map((item) => item.key),
    ['2027-03-05', '2027-03-06'],
  );
});
