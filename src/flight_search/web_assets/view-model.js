// Pure derivations of the result area from a run's data and the view state.

const travelTime = (out, back) => out.duration + back.duration;

export function currencyOf(data) {
  return data.currency || data.pairs[0]?.currency || 'EUR';
}

export function canCombine(outbound, inbound) {
  return (
    !Number.isFinite(outbound.arrival_utc) ||
    !Number.isFinite(inbound.departure_utc) ||
    inbound.departure_utc >= outbound.arrival_utc
  );
}

export function resultOrder(sort) {
  if (sort.key === 'travel')
    return (a, b) => a.travel - b.travel || a.price - b.price;
  return sort.ascending
    ? (a, b) => a.price - b.price
    : (a, b) => b.price - a.price;
}

export function pairRows(pairs) {
  return pairs.map((pair) => ({
    id: pair.id,
    pair,
    city: pair.city,
    country: pair.country,
    cityKey: pair.city_key,
    price: pair.total,
    travel: travelTime(pair.outbound, pair.return),
  }));
}

// One row per outbound flight that combines with at least one return flight,
// priced and timed with its cheapest and its shortest return.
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
      const inbound = returnGroups
        .flatMap((returns) => returns.options)
        .map(({ option }) => option)
        .filter((option) => canCombine(outbound, option));
      if (!inbound.length) return [];
      return [
        {
          id,
          outbound,
          returnGroups,
          city: group.city,
          country: group.country,
          cityKey: group.city_key,
          date: group.date,
          price:
            outbound.price + Math.min(...inbound.map((option) => option.price)),
          travel:
            outbound.duration +
            Math.min(...inbound.map((option) => option.duration)),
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

// The return flights that fit the outbound row, sorted, with the price of
// the cheapest one.
export function returnEntries(row, sort) {
  const { outbound } = row;
  const entries = row.returnGroups
    .flatMap((group) =>
      group.options
        .filter(({ option }) => canCombine(outbound, option))
        .map(({ id, option }) => ({
          id,
          option,
          date: group.date,
          price: outbound.price + option.price,
          travel: travelTime(outbound, option),
        })),
    )
    .sort(resultOrder(sort));
  const cheapest = Math.min(...entries.map((entry) => entry.option.price));
  return { entries, cheapest };
}
