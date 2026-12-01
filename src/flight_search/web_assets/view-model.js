// Pure derivations of the result area from a run's data and the view state.

export function hasResults(mode, result) {
  if (mode === 'oneway') return Boolean(result.count);
  return Boolean(
    result.pairs.length ||
    result.outbound_choices.outbound_groups.length ||
    Object.keys(result.pending || {}).length,
  );
}

export function currencyOf(data) {
  return data.currency || data.pairs?.[0]?.currency || 'EUR';
}

export function canCombine(outbound, inbound) {
  return (
    !Number.isFinite(outbound.arrival_utc) ||
    !Number.isFinite(inbound.departure_utc) ||
    inbound.departure_utc >= outbound.arrival_utc
  );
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
export function outboundRows({ options, outbound_groups, return_groups }) {
  return outbound_groups.flatMap((group) => {
    const returnGroups = group.return_groups.map((id) => ({
      date: return_groups[id].date,
      options: return_groups[id].options.map((id) => ({
        id,
        option: options[id],
      })),
    }));
    return group.options.flatMap((id) => {
      const outbound = options[id];
      if (!outbound.keys) return [];
      return [
        {
          id,
          outbound,
          returnGroups,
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

export function citiesOf(rows) {
  return new Set(rows.map((row) => row.cityKey)).size;
}

// The id to keep selected: the same one while it exists, else the best row
// of its city, else the best row of all.
export function keptSelection(rows, previous, id, sort) {
  if (rows.some((row) => row.id === id)) return id;
  const cityKey = previous.find((row) => row.id === id)?.cityKey;
  const city = rows.filter((row) => row.cityKey === cityKey);
  return (
    [...(city.length ? city : rows)].sort(resultOrder(sort))[0]?.id ?? null
  );
}

// The return flights that fit the outbound row, each keyed as the round trip
// of both flights, sorted, with the price of the cheapest one.
export function returnEntries(row, sort) {
  const { outbound } = row;
  const entries = row.returnGroups
    .flatMap(({ date, options }) =>
      options.map(({ id, option }) => ({ id, option, date })),
    )
    .map((entry, rank) => ({ ...entry, rank }))
    .filter(({ option }) => canCombine(outbound, option))
    .map((entry) => {
      const { option } = entry;
      const keys = {
        price: Math.round((outbound.price + option.price) * 100) / 100,
        travel: outbound.duration + option.duration,
        stops: outbound.stops + option.stops,
      };
      return { ...entry, price: keys.price, keys };
    })
    .sort(resultOrder(sort));
  const cheapest = Math.min(...entries.map((entry) => entry.option.price));
  return { entries, cheapest };
}

export const MATRIX_PAGE_SIZE = 14;
export const MATRIX_PREVIEW_SIZE = 15;

// The rows of the price matrix of one origin: each destination with its
// cheapest found price, the cheapest first, a tie by name; destinations
// without a price only when the view shows them.
export function matrixRows(data, origin, { showEmpty }) {
  const cellsByCity = data.matrix[origin];
  return data.cities
    .map((city) => {
      const cells = cellsByCity[city.key];
      const minimum = cells.reduce(
        (lowest, [status, price]) =>
          status === 'found' ? Math.min(lowest, price) : lowest,
        Infinity,
      );
      return { key: city.key, city, minimum, cells };
    })
    .filter((row) => showEmpty || Number.isFinite(row.minimum))
    .sort(
      (a, b) => a.minimum - b.minimum || a.city.name.localeCompare(b.city.name),
    );
}

// The dates of one page of the matrix.
export function matrixDates(axis, page) {
  const offset = page * MATRIX_PAGE_SIZE;
  return axis.slice(offset, offset + MATRIX_PAGE_SIZE);
}

// The rows the matrix shows, the top ones unless all are shown, each with the
// cells of the page.
export function visibleMatrixRows(rows, { page, showAll }) {
  const offset = page * MATRIX_PAGE_SIZE;
  return (showAll ? rows : rows.slice(0, MATRIX_PREVIEW_SIZE)).map((row) => ({
    ...row,
    cells: row.cells.slice(offset, offset + MATRIX_PAGE_SIZE),
  }));
}
