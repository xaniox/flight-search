// The pure core of the matrices: the price matrix and the combination
// matrices of the complete-pair cards share rows of cells with their
// cheapest price and the labels of those cells (design note P4 §6).

import { money } from './format.js';

export const MATRIX_PAGE_SIZE = 14;
export const MATRIX_PREVIEW_SIZE = 15;

// A row of cells `[status, price, extra]` with its cheapest price, confirmed
// or estimated; Infinity without a price.
export function matrixRow(key, cells, city = null) {
  const minimum = Object.values(cells).reduce(
    (lowest, [, price]) =>
      typeof price === 'number' ? Math.min(lowest, price) : lowest,
    Infinity,
  );
  return { key, city, minimum, cells };
}

const symbols = { empty: '—', excluded: '×', failed: '!' };

// The text of a cell: its price, `≈` before an estimate, else the symbol of
// its status.
export function cellLabel([status, price], currency) {
  return typeof price === 'number'
    ? `${status === 'estimate' ? '≈ ' : ''}${money(price, currency)}`
    : symbols[status];
}

// Whether the matrix shows the date pairs of one city (round trip only).
export function showsDatePairs(data, view) {
  return data.type === 'roundtrip' && view.variant === 'pairs';
}

// The dates of the matrix columns: return days for date pairs, else
// departure days.
export function matrixAxis(data, view) {
  return showsDatePairs(data, view) ? data.axis.ret : data.axis.depart;
}

// Each destination of one origin with its cheapest price, confirmed or
// estimated, the cheapest first, a tie by name.
export function matrixCityRows(data, origin) {
  const byOrigin = data.matrix[origin];
  const cellsByCity = data.type === 'roundtrip' ? byOrigin.overview : byOrigin;
  return data.cities
    .map((city) => matrixRow(city.key, cellsByCity[city.key], city))
    .sort(
      (a, b) => a.minimum - b.minimum || a.city.name.localeCompare(b.city.name),
    );
}

// The city whose date pairs the matrix shows: the chosen one, else the
// cheapest.
export function matrixCity(data, origin, view) {
  return view.city || matrixCityRows(data, origin)[0]?.key;
}

// The rows of the price matrix of one origin. For date pairs one row per
// departure day of the city, each with a cell per return day; else the
// destinations, cheapest first, those without a price only when the view
// shows them.
export function matrixRows(data, origin, view) {
  const cities = matrixCityRows(data, origin);
  if (!showsDatePairs(data, view))
    return view.showEmpty
      ? cities
      : cities.filter((row) => Number.isFinite(row.minimum));
  const city = matrixCity(data, origin, view);
  const columns = data.axis.return_columns;
  return (data.matrix[origin].pairs[city] ?? []).flatMap((cells, index) => {
    if (!columns[index].length) return [];
    const allowed = new Set(columns[index]);
    return [
      matrixRow(
        data.axis.depart[index],
        data.axis.ret.map(
          (_, column) =>
            cells[column] ?? [allowed.has(column) ? 'empty' : 'excluded'],
        ),
      ),
    ];
  });
}

// The axis and the rows without the columns in which every cell is excluded:
// days no flight can take, like a weekday the search leaves out.
export function withPossibleColumns(axis, rows) {
  const possible = axis.flatMap((_, column) =>
    rows.some((row) => row.cells[column][0] !== 'excluded') ? [column] : [],
  );
  return {
    axis: possible.map((column) => axis[column]),
    rows: rows.map((row) => ({
      ...row,
      cells: possible.map((column) => row.cells[column]),
    })),
  };
}

// The flights of one side of the combinations, each once, by departure.
function flightsBy(combinations, idKey, optionKey) {
  const flights = new Map();
  for (const combination of combinations)
    flights.set(combination[idKey], {
      id: combination[idKey],
      option: combination[optionKey],
    });
  return [...flights.values()].sort((a, b) =>
    a.option.departure.localeCompare(b.option.departure),
  );
}

// The combinations of one date pair as a grid: a row per outbound flight, a
// column per return flight, a cell `['found', price, combination]` or
// `['empty']` where the two flights do not combine; with the cheapest price.
export function combinationGrid(combinations) {
  const outbounds = flightsBy(combinations, 'outboundId', 'outbound');
  const returns = flightsBy(combinations, 'returnId', 'inbound');
  const byId = new Map(combinations.map((each) => [each.id, each]));
  const rows = outbounds.map((outbound) =>
    matrixRow(
      outbound.id,
      returns.map((inbound) => {
        const combination = byId.get(`${outbound.id}:${inbound.id}`);
        return combination
          ? ['found', combination.keys.price, combination]
          : ['empty'];
      }),
    ),
  );
  const minimum = Math.min(...rows.map((row) => row.minimum));
  return { outbounds, returns, rows, minimum };
}

// The most return and outbound flights the matrix of a card holds
// (LOG-DECISION-92).
const MATRIX_MAX_RETURNS = 3;
const MATRIX_MAX_OUTBOUNDS = 6;

// `matrix` for a grid that fits a wide window, else `list`.
export function combinationLayout(grid, narrow) {
  return narrow ||
    grid.returns.length > MATRIX_MAX_RETURNS ||
    grid.outbounds.length > MATRIX_MAX_OUTBOUNDS
    ? 'list'
    : 'matrix';
}

// The dates of one page of the matrix.
export function matrixDates(axis, page) {
  const offset = page * MATRIX_PAGE_SIZE;
  return axis.slice(offset, offset + MATRIX_PAGE_SIZE);
}

// The rows the matrix shows, each with the cells of the page; of the
// destinations the top ones unless all are shown.
export function visibleMatrixRows(rows, { page, showAll }) {
  const offset = page * MATRIX_PAGE_SIZE;
  const cities = rows.every((row) => row.city);
  return (showAll || !cities ? rows : rows.slice(0, MATRIX_PREVIEW_SIZE)).map(
    (row) => ({
      ...row,
      cells: row.cells.slice(offset, offset + MATRIX_PAGE_SIZE),
    }),
  );
}

// The return day of the overview cell of one city and outbound day, and the
// other priced return days of that outbound day with their pair cells.
export function overviewReturns(data, origin, cityKey, departure) {
  const index = data.axis.depart.indexOf(departure);
  const { overview, pairs } = data.matrix[origin];
  const extra = overview[cityKey]?.[index]?.[2];
  if (!extra) return null;
  const row = pairs[cityKey][index];
  return {
    day: data.axis.ret[extra.return],
    alternatives: extra.alternatives.map((column) => ({
      day: data.axis.ret[column],
      cell: row[column],
    })),
  };
}
