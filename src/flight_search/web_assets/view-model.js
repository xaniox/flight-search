// Pure derivations of the result area from a run's data and the view state.

// Whether a run found something to show: a one-way flight, a confirmed pair,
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
function resultOrder({ key, ascending }) {
  const direction = ascending ? 1 : -1;
  return (a, b) =>
    direction * (a.keys[key] - b.keys[key]) ||
    a.keys.price - b.keys.price ||
    a.rank - b.rank;
}

// Combinations of the same price: fewer stops, then shorter travel, then the
// earlier outbound, then the earlier return.
function byCombinationRank(a, b) {
  return (
    a.keys.price - b.keys.price ||
    a.keys.stops - b.keys.stops ||
    a.keys.travel - b.keys.travel ||
    a.outbound.departure.localeCompare(b.outbound.departure) ||
    a.inbound.departure.localeCompare(b.inbound.departure)
  );
}

// Every combination of an outbound flight of the date pair's city and
// departure day with a return flight of its return day, over all airports.
function datePairCombinations(
  row,
  { options, outbound_groups, returns_by_outbound },
) {
  return outbound_groups
    .filter(
      (group) => group.city_key === row.cityKey && group.date === row.depart,
    )
    .flatMap((group) =>
      group.options.flatMap((outboundId) =>
        (returns_by_outbound[outboundId] ?? [])
          .filter((entry) => entry.date === row.ret)
          .map((entry) => ({
            id: `${outboundId}:${entry.id}`,
            outboundId,
            returnId: entry.id,
            outbound: options[outboundId],
            inbound: options[entry.id],
            date: entry.date,
            keys: entry.keys,
            stay_minutes: entry.stay_minutes,
            fetched_at: entry.fetched_at,
            stale: entry.stale,
            was: entry.was,
          })),
      ),
    );
}

// A confirmed pair as the only combination of its row, for a date pair the
// run lists no combination of; it keeps the links of the pair.
function pairCombination(pair) {
  return {
    id: pair.id,
    outboundId: null,
    returnId: null,
    pair,
    outbound: pair.outbound,
    inbound: pair.return,
    date: pair.return_date,
    keys: pair.keys,
    stay_minutes: pair.stay_minutes,
    fetched_at: pair.fetched_at,
    stale: pair.stale,
  };
}

// The id of a date pair of a city, also the server's (refresh.py).
export const datePairId = (cityKey, depart, ret) =>
  `${cityKey}|${depart}|${ret}`;

// One row of `Complete pairs` per date pair of a city, with
// all its combinations in the order of the sort; the first one gives the row
// its keys, the cheapest one its price, the lower bound the
// city head and the fold name, and the confirmed pairs its rank.
export function datePairRows(pairs, outboundChoices, sort) {
  const rows = new Map();
  for (const pair of pairs) {
    const id = datePairId(pair.city_key, pair.depart_date, pair.return_date);
    const row = rows.get(id);
    if (row) {
      row.rank = Math.min(row.rank, pair.rank);
      row.pairs.push(pair);
      continue;
    }
    rows.set(id, {
      id,
      cityKey: pair.city_key,
      city: pair.city,
      country: pair.country,
      depart: pair.depart_date,
      ret: pair.return_date,
      nights: pair.nights,
      rank: pair.rank,
      pairs: [pair],
    });
  }
  return [...rows.values()].map(({ pairs: confirmed, ...row }) => {
    const found = datePairCombinations(row, outboundChoices);
    const combinations = (found.length ? found : confirmed.map(pairCombination))
      .sort(byCombinationRank)
      .map((combination, rank) => ({ ...combination, rank }))
      .sort(resultOrder(sort));
    const { keys } = combinations[0];
    const price = Math.min(...combinations.map((each) => each.keys.price));
    return { ...row, combinations, keys, price };
  });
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
          // The return day and the age of the round trip whose price the row
          // shows.
          tripReturn: outbound.trip_return,
          fetched_at: outbound.trip_fetched_at,
          stale: outbound.trip_stale,
          was: outbound.was,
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

// Whether a refresh removed prices. Their placeholders keep the result area
// open, but they are no results: the status still says that none are left.
export const hasGonePrices = ({ cities }) =>
  cities.some((city) => city.gone.length);

// Cities without a row or a candidate whose prices a refresh removed; they
// show only the placeholders.
export function goneGroups({ cities }, groups) {
  const shown = new Set(groups.map((group) => group.key));
  return cities
    .filter((city) => city.gone.length && !shown.has(city.key))
    .map(({ key, name, country }) => ({ key, city: name, country }));
}

// The placeholders of a city, by date.
export function gonePrices(data, cityKey) {
  const day = (gone) => gone.date ?? gone.depart + gone.return;
  const { gone } = data.cities.find((city) => city.key === cityKey);
  return [...gone].sort((a, b) => day(a).localeCompare(day(b)));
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

// A connection of at least this many minutes is long.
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
