import assert from 'node:assert/strict';
import test from 'node:test';
import {
  cellLabel,
  combinationGrid,
  combinationLayout,
  matrixAxis,
  matrixDates,
  matrixRow,
  matrixRows,
  overviewReturns,
  visibleMatrixRows,
  withPossibleColumns,
} from '../../src/flight_search/web_assets/matrix.js';

// The pure core both matrices share, the price matrix and the combination
// matrix of a complete-pair card, tested once for both (design note P4 §6,
// LOG-REQUIREMENT-38, LOG-DECISION-96).

// The price matrix rows, pages and overview cells.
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

// Design note P4 §5.1, §6: matrixRow and cellLabel serve both matrices, so
// each case runs with a row of the price matrix and a row of combinations.
// A combination cell has the form of a price cell plus its combination:
// ['found', price, combination], and ['empty'] where two flights do not
// combine.
const lisbon = { key: 'LIS', name: 'Lisbon', rows: [] };

function priced(id, price) {
  return { id, keys: { price, travel: 300, stops: 0 } };
}

test('a price matrix row keeps its cells and its cheapest confirmed or estimated price', () => {
  const cells = [
    ['excluded'],
    ['found', 120],
    ['estimate', 90],
    ['failed'],
    ['empty'],
  ];

  assert.deepEqual(matrixRow('LIS', cells, lisbon), {
    key: 'LIS',
    city: lisbon,
    minimum: 90,
    cells,
  });
});

test('a combination row keeps its cells and its cheapest combination', () => {
  const cells = [
    ['found', 307, priced('out-1105:ret-1605', 307)],
    ['empty'],
    ['found', 297, priced('out-1105:ret-0825', 297)],
  ];

  assert.deepEqual(matrixRow('out-1105', cells), {
    key: 'out-1105',
    city: null,
    minimum: 297,
    cells,
  });
});

for (const [caller, cells] of [
  ['price matrix', [['excluded'], ['empty'], ['failed']]],
  ['combination', [['empty'], ['empty']]],
]) {
  test(`a ${caller} row without a price has no cheapest price`, () => {
    assert.equal(matrixRow('key', cells).minimum, Infinity);
  });
}

for (const [caller, scenario, cell, label] of [
  ['price matrix', 'a checked price', ['found', 293], '€293'],
  ['price matrix', 'an estimated price', ['estimate', 293], '≈ €293'],
  ['price matrix', 'a price with cents', ['found', 293.5], '€293.50'],
  ['price matrix', 'a day without a flight', ['empty'], '—'],
  ['price matrix', 'an excluded day', ['excluded'], '×'],
  ['price matrix', 'a failed request', ['failed'], '!'],
  [
    'combination',
    'a combination',
    ['found', 297, priced('out-1105:ret-0825', 297)],
    '€297',
  ],
  ['combination', 'two flights that do not combine', ['empty'], '—'],
]) {
  test(`a ${caller} cell labels ${scenario}`, () => {
    assert.equal(cellLabel(cell, 'EUR'), label);
  });
}

// Design note P4 §3, §10, LOG-REQUIREMENT-25, LOG-DECISION-94: a column in
// which every cell is excluded is a day no departure can take; it leaves the
// price matrix, in both views and in one-way searches alike.
test('date pairs drop the return days no departure day can reach', () => {
  const data = roundtripMatrix();
  const view = {
    variant: 'pairs',
    city: 'FCO',
    showEmpty: true,
    showAll: false,
    page: 0,
  };
  const shown = withPossibleColumns(
    matrixAxis(data, view),
    matrixRows(data, 'FRA', view),
  );

  assert.deepEqual(shown.axis, ['2027-03-07', '2027-03-08']);
  assert.deepEqual(
    shown.rows.map((item) => [item.key, item.cells]),
    [
      [
        '2027-03-05',
        [
          ['found', 120],
          ['estimate', 130],
        ],
      ],
      ['2027-03-06', [['excluded'], ['failed']]],
    ],
  );
});

test('the overview drops the departure days without a possible return', () => {
  const data = roundtripMatrix();
  const view = { variant: 'overview', showEmpty: true };
  const shown = withPossibleColumns(
    matrixAxis(data, view),
    matrixRows(data, 'FRA', view),
  );

  assert.deepEqual(shown.axis, ['2027-03-05', '2027-03-06']);
  assert.deepEqual(
    shown.rows.map((item) => [
      item.key,
      item.minimum,
      item.cells.map(([status]) => status),
    ]),
    [
      ['LIS', 90, ['estimate', 'empty']],
      ['FCO', 120, ['found', 'failed']],
    ],
  );
});

test('a day with one cell that is not excluded keeps its column', () => {
  const rows = [
    {
      key: 'LIS',
      city: lisbon,
      minimum: Infinity,
      cells: [['excluded'], ['excluded'], ['empty']],
    },
    {
      key: 'FCO',
      city: null,
      minimum: Infinity,
      cells: [['excluded'], ['empty'], ['excluded']],
    },
  ];
  const shown = withPossibleColumns(['d1', 'd2', 'd3'], rows);

  assert.deepEqual(shown.axis, ['d2', 'd3']);
  assert.deepEqual(shown.rows, [
    {
      key: 'LIS',
      city: lisbon,
      minimum: Infinity,
      cells: [['excluded'], ['empty']],
    },
    {
      key: 'FCO',
      city: null,
      minimum: Infinity,
      cells: [['empty'], ['excluded']],
    },
  ]);
});

test('without rows the matrix has no possible day', () => {
  assert.deepEqual(withPossibleColumns(['d1', 'd2'], []), {
    axis: [],
    rows: [],
  });
});

test('the pages of the matrix run over the possible days only', () => {
  const days = Array.from({ length: 30 }, (_, day) => marchDay(day + 1));
  const rows = [
    {
      key: 'LIS',
      city: lisbon,
      minimum: 100,
      cells: days.map((_, day) =>
        day % 2 ? ['excluded'] : ['found', 100 + day],
      ),
    },
  ];
  const shown = withPossibleColumns(days, rows);
  const page = 1;

  assert.equal(shown.axis.length, 15);
  assert.deepEqual(matrixDates(shown.axis, page), [marchDay(29)]);
  assert.deepEqual(
    visibleMatrixRows(shown.rows, { page, showAll: true })[0].cells,
    [['found', 128]],
  );
});

// Design note P4 §5.1, §5.3: the combinations of one date pair as a grid,
// outbound flights in rows and return flights in columns, each by its
// departure time. The example is the date pair 24–28 Mar 2027 of the design
// note's pictures. Only the number of `outbounds` and `returns` is read,
// not their form.
const OUTBOUNDS = {
  early: ['out-1020', '2027-03-24T10:20', 232, 1],
  middle: ['out-1105', '2027-03-24T11:05', 236, 0],
  late: ['out-1825', '2027-03-24T18:25', 382, 0],
};
const RETURNS = {
  early: ['ret-0825', '2027-03-28T08:25', 61, 0],
  late: ['ret-1605', '2027-03-28T16:05', 71, 0],
};

function flight([id, departure, price, stops]) {
  return { id, option: { departure, price, stops, duration: 150 } };
}

function combine(outbound, inbound) {
  const out = flight(outbound);
  const back = flight(inbound);
  return {
    id: `${out.id}:${back.id}`,
    outboundId: out.id,
    returnId: back.id,
    outbound: out.option,
    inbound: back.option,
    date: back.option.departure.slice(0, 10),
    keys: {
      price: out.option.price + back.option.price,
      travel: 300,
      stops: out.option.stops + back.option.stops,
    },
    stay_minutes: 5000,
    rank: 0,
  };
}

function athens({ without = [] } = {}) {
  return Object.entries(OUTBOUNDS)
    .flatMap(([outName, outbound]) =>
      Object.entries(RETURNS).map(([retName, inbound]) => [
        `${outName}-${retName}`,
        combine(outbound, inbound),
      ]),
    )
    .filter(([name]) => !without.includes(name))
    .map(([, combination]) => combination)
    .reverse();
}

function returnIds(row) {
  return row.cells.map((cell) => cell[2]?.returnId ?? cell[0]);
}

test('the combination grid has the outbounds in rows and the returns in columns, each by departure', () => {
  const grid = combinationGrid(athens());

  assert.equal(grid.outbounds.length, 3);
  assert.equal(grid.returns.length, 2);
  assert.deepEqual(
    grid.rows.map((row) => row.key),
    ['out-1020', 'out-1105', 'out-1825'],
  );
  for (const row of grid.rows)
    assert.deepEqual(returnIds(row), ['ret-0825', 'ret-1605']);
});

test('a combination cell holds its price and its combination', () => {
  const grid = combinationGrid(athens());
  const middle = grid.rows[1];

  assert.deepEqual(middle.cells[0], [
    'found',
    297,
    combine(OUTBOUNDS.middle, RETURNS.early),
  ]);
  assert.equal(middle.minimum, 297);
});

test('two flights that do not combine leave an empty cell', () => {
  const grid = combinationGrid(athens({ without: ['late-early'] }));
  const late = grid.rows[2];

  assert.deepEqual(late.cells[0], ['empty']);
  assert.equal(late.cells[1][2].id, 'out-1825:ret-1605');
  assert.equal(cellLabel(late.cells[0], 'EUR'), '—');
});

test('the grid knows its cheapest price', () => {
  assert.equal(combinationGrid(athens()).minimum, 293);
});

// LOG-DECISION-92: the matrix up to 3 return flights and 6 outbound flights,
// beyond that and on a window of at most 820 px the list.
function fullGrid(outbounds, returns) {
  const hour = (index) => String(6 + index).padStart(2, '0');
  const combinations = [];
  for (let out = 0; out < outbounds; out += 1)
    for (let back = 0; back < returns; back += 1)
      combinations.push(
        combine(
          [`out-${out}`, `2027-03-24T${hour(out)}:00`, 100 + out, 0],
          [`ret-${back}`, `2027-03-28T${hour(back)}:30`, 50 + back, 0],
        ),
      );
  return combinationGrid(combinations);
}

for (const [outbounds, returns, narrow, layout] of [
  [6, 3, false, 'matrix'],
  [2, 2, false, 'matrix'],
  [1, 3, false, 'matrix'],
  [6, 4, false, 'list'],
  [7, 3, false, 'list'],
  [2, 2, true, 'list'],
]) {
  test(`${outbounds} outbounds by ${returns} returns on a ${narrow ? 'narrow' : 'wide'} window show as a ${layout}`, () => {
    assert.equal(
      combinationLayout(fullGrid(outbounds, returns), narrow),
      layout,
    );
  });
}
