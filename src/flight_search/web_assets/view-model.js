// Pure derivations of the result area from a run's data and the view state.

// Whether the result area shows a run: a one-way flight, a confirmed pair,
// a city to confirm more of, or a priced matrix cell, if only an estimate.
export function hasResults(mode, result) {
  if (mode === 'oneway') return Boolean(result.count);
  return Boolean(
    result.pairs.length ||
    result.outbound_choices.outbound_groups.length ||
    Object.keys(result.pending || {}).length ||
    result.priced,
  );
}

// The name of a city in a run's data, or its key for a city the data lacks.
export function cityName(data, cityKey) {
  return data.cities.find((city) => city.key === cityKey)?.name ?? cityKey;
}

export function currencyOf(data) {
  return data.currency || data.pairs?.[0]?.currency || 'EUR';
}

// Orders rows by `keys[sort.key]` in the chosen direction; a tie goes to the
// lower price, then to the lower rank of the search core, in either direction.
export function resultOrder({ key, ascending }) {
  const direction = ascending ? 1 : -1;
  return (a, b) =>
    direction * (a.keys[key] - b.keys[key]) ||
    a.keys.price - b.keys.price ||
    a.rank - b.rank;
}

export function pairRows(pairs) {
  return pairs.map((pair) => ({
    id: pair.id,
    pair,
    city: pair.city,
    country: pair.country,
    cityKey: pair.city_key,
    price: pair.total,
    keys: pair.keys,
    rank: pair.rank,
  }));
}

export function onewayRows({ cities, options }) {
  return cities.flatMap((city) =>
    city.rows.map((row) => ({
      ...row,
      option: options[row.id],
      city: city.name,
      country: city.country,
      cityKey: city.key,
      price: row.keys.price,
    })),
  );
}

// One row per outbound flight that combines with at least one return flight,
// with the keys the backend gives it from its best compatible returns.
export function outboundRows({
  options,
  outbound_groups,
  returns_by_outbound,
}) {
  return outbound_groups.flatMap((group) => {
    return group.options.flatMap((id) => {
      const outbound = options[id];
      if (!outbound.keys) return [];
      return [
        {
          id,
          outbound,
          returns: returns_by_outbound[id].map((entry) => ({
            ...entry,
            option: options[entry.id],
          })),
          city: group.city,
          country: group.country,
          cityKey: group.city_key,
          date: group.date,
          price: outbound.keys.price,
          keys: outbound.keys,
          rank: outbound.rank,
        },
      ];
    });
  });
}

// Groups the rows by city: each group sorted, the groups in the order of
// their first row.
export function cityGroups(rows, sort) {
  const groups = new Map();
  for (const row of [...rows].sort(resultOrder(sort))) {
    if (!groups.has(row.cityKey))
      groups.set(row.cityKey, {
        key: row.cityKey,
        city: row.city,
        country: row.country,
        rows: [],
      });
    groups.get(row.cityKey).rows.push(row);
  }
  return [...groups.values()];
}

// Cities with unconfirmed candidates but no row, cheapest estimate first.
export function pendingGroups(pending, groups) {
  const shown = new Set(groups.map((group) => group.key));
  return Object.entries(pending)
    .filter(([key]) => !shown.has(key))
    .map(([key, info]) => ({ key, ...info }))
    .sort((a, b) => a.low - b.low);
}

export function lowestPrice(rows) {
  return Math.min(...rows.map((row) => row.price));
}

export function cheapestByCity(rows) {
  const cheapest = new Map();
  for (const row of rows)
    cheapest.set(
      row.cityKey,
      Math.min(cheapest.get(row.cityKey) ?? Infinity, row.price),
    );
  return cheapest;
}

// How many rows of a city show before the rest folds away.
export const shownPerCity = (data) => Math.max(1, data.per_city || 3);

export function citiesOf(rows) {
  return new Set(rows.map((row) => row.cityKey)).size;
}

// The id to keep selected: the same one while it exists, else the best row
// of its city among the previous rows, else the best row of all. Rows
// without previous rows, like return flights, fall back to the best of all.
export function keptSelection(rows, previous, id, sort) {
  if (rows.some((row) => row.id === id)) return id;
  const before = previous.find((row) => row.id === id);
  const city = before
    ? rows.filter((row) => row.cityKey === before.cityKey)
    : [];
  return (
    [...(city.length ? city : rows)].sort(resultOrder(sort))[0]?.id ?? null
  );
}

// A connection of at least this many minutes is long (LOG-DECISION-76).
const LONG_CONNECTION = 180;

// One mark per connection of a flight: the airport it lands at, the airport
// of the next flight (another one on a change of airport), its minutes and a
// warning. `night` when it crosses midnight or lands before 05:00, before
// `long` from LONG_CONNECTION.
export function connectionMarks(option) {
  return option.layovers.map((layover, index) => {
    const { arrival } = option.legs[index];
    const next = option.legs[index + 1];
    const night =
      arrival.slice(0, 10) !== next.departure.slice(0, 10) ||
      arrival.slice(11, 16) < '05:00';
    const long = layover.minutes >= LONG_CONNECTION;
    return {
      airport: layover.airport,
      next: next.origin,
      minutes: layover.minutes,
      warning: night ? 'night' : long ? 'long' : null,
    };
  });
}

// Sort the compatible return flights projected by the backend.
export function returnEntries(row, sort) {
  const entries = row.returns
    .map((entry) => ({ ...entry, price: entry.keys.price }))
    .sort(resultOrder(sort));
  const cheapest = Math.min(...entries.map((entry) => entry.option.price));
  return { entries, cheapest };
}

export const MATRIX_PAGE_SIZE = 14;
export const MATRIX_PREVIEW_SIZE = 15;

function matrixRow(key, cells, city = null) {
  const minimum = Object.values(cells).reduce(
    (lowest, [, price]) =>
      typeof price === 'number' ? Math.min(lowest, price) : lowest,
    Infinity,
  );
  return { key, city, minimum, cells };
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
