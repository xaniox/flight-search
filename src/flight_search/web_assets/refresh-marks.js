// What the page says about a refresh of stale prices (docs/architecture.md,
// Price refresh): how many prices of a city are stale, what a card refreshes
// and costs, how a price changed and the text of the job's notice.

import { cachedTime, countLabel } from './format.js';

// The stale prices of a city, counted like the server counts what a refresh
// changed: one-way its flights, for a round trip its date pairs with a stale
// combination. 0 where nothing can be refreshed.
export function staleCount(data, cityKey) {
  if (!data.refreshable) return 0;
  if (data.mode === 'oneway') {
    const city = data.cities.find(({ key }) => key === cityKey);
    return city.rows.filter(({ id }) => data.options[id].stale).length;
  }
  const { outbound_groups, returns_by_outbound } = data.outbound_choices;
  const datePairs = outbound_groups
    .filter((group) => group.city_key === cityKey)
    .flatMap((group) =>
      group.options
        .flatMap((outboundId) => returns_by_outbound[outboundId] ?? [])
        .filter((entry) => entry.stale)
        .map((entry) => `${group.date}|${entry.date}`),
    );
  return new Set(datePairs).size;
}

// What the refresh of a card is started with: its city, and the id of its price:
// a one-way flight or a date pair (`datePairId`), whose flights are refreshed
// together. null where nothing can be refreshed.
export function cardTarget(data, city, id) {
  return data.refreshable ? { city, id } : null;
}

// The estimated cost of a refresh.
export function requestsText(requests) {
  return requests
    ? `≈ ${countLabel(requests, 'request', 'requests')}`
    : 'no request needed';
}

// What the age mark of a card says before a click refreshes it: the cost once
// it is known, or why the refresh cannot start.
export function refreshHint(fetchedAt, { touch, requests, error }) {
  if (error) return error;
  const action = touch ? 'Tap the mark again to refresh' : 'Click to refresh';
  const cost = requests === null ? '' : ` (${requestsText(requests)})`;
  return `Cached ${cachedTime(fetchedAt)} · ${action}${cost}`;
}

// How a price differs from the one shown before the first refresh, `was`;
// null without one.
export function priceChange(price, was) {
  if (was == null) return null;
  return { was, difference: Math.abs(price - was), cheaper: price < was };
}

function changesText({ prices, cheaper, dearer, gone }) {
  const changes = [
    [cheaper, 'cheaper'],
    [dearer, 'dearer'],
    [gone, 'gone'],
    [prices - cheaper - dearer - gone, 'unchanged'],
  ];
  return [
    countLabel(prices, 'price', 'prices'),
    ...changes
      .filter(([count]) => count)
      .map(([count, change]) => `${count} ${change}`),
  ].join(' · ');
}

// The notice of a refresh after the name of its city.
export function refreshText({ status, done, total, error, summary }) {
  if (status === 'running')
    return total
      ? `Refresh · request ${Math.min(done + 1, total)} of ${total}`
      : 'Refresh';
  if (status === 'error') return `Refresh failed · ${error}`;
  if (status === 'cancelled')
    return `Refresh: cancelled · ${changesText(summary)}`;
  if (!summary.requests && !summary.paid)
    return `Refresh: ${countLabel(summary.prices, 'price', 'prices')} already fresh, no request needed`;
  return `Refresh: ${changesText(summary)}`;
}
