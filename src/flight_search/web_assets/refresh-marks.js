// What the page says about a refresh of stale prices (docs/architecture.md,
// Price refresh): how many prices of a city are stale, what a refresh costs,
// the offer to refresh all cities, how a price changed and the text of the
// job's notice.

import { cachedTime, countLabel, durationText, listText } from './format.js';

// The stale prices of a city as the server counts them, 0 where nothing can be
// refreshed.
export const staleCount = (data, cityKey) =>
  data.refreshable ? data.cities.find(({ key }) => key === cityKey).stale : 0;

// The cities with stale prices that can be refreshed.
export const staleCities = (data) =>
  data.refreshable ? data.cities.filter(({ stale }) => stale) : [];

// What the refresh of a card is started with: its city, and the id of its price:
// a one-way flight or a date pair (`datePairId`), whose flights are refreshed
// together. null where nothing can be refreshed.
export function cardTarget(data, city, id) {
  return data.refreshable ? { city, id } : null;
}

// The estimated cost of a refresh; null while the estimate is on its way.
export function requestsText(requests) {
  if (requests === null) return 'estimating …';
  return requests
    ? `≈ ${countLabel(requests, 'request', 'requests')}`
    : 'no request needed';
}

// How many cities the offer to refresh all names; it counts the others.
const NAMED_CITIES = 3;

// The offer to refresh the stale prices of all cities, or null without one.
// `estimate` is the server's, null or without `requests` until it is there.
export function refreshAllOffer(data, estimate) {
  const cities = staleCities(data);
  if (!cities.length) return null;
  const count = cities.reduce((sum, { stale }) => sum + stale, 0);
  const names = cities.slice(0, NAMED_CITIES).map(({ name }) => name);
  if (cities.length > names.length)
    names.push(`${cities.length - names.length} more`);
  const age = durationText(data.stale_after_seconds);
  const requests = estimate?.requests ?? null;
  const over = Boolean(estimate?.over_limit);
  return {
    prices: countLabel(count, 'price', 'prices'),
    where: `in ${listText(names)} ${count === 1 ? 'is' : 'are'} older than ${age}.`,
    warning: over
      ? `⚠ ${requestsText(requests)}, more than max requests (${data.max_requests}). Google may throttle you.`
      : null,
    action: over
      ? `Refresh anyway · ≈ ${requests}`
      : `Refresh all · ${requestsText(requests)}`,
  };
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

function changesText({ prices, cheaper, dearer, gone }, where) {
  const changes = [
    [cheaper, 'cheaper'],
    [dearer, 'dearer'],
    [gone, 'gone'],
    [prices - cheaper - dearer - gone, 'unchanged'],
  ];
  return [
    countLabel(prices, 'price', 'prices') + where,
    ...changes
      .filter(([count]) => count)
      .map(([count, change]) => `${count} ${change}`),
  ].join(' · ');
}

// The notice of a refresh after the name of its city, or after `All cities`:
// then it counts them and those left out.
export function refreshText(refresh) {
  const { status, done, total, error, summary } = refresh;
  if (status === 'running')
    return total
      ? `Refresh · request ${Math.min(done + 1, total)} of ${total}`
      : 'Refresh';
  if (status === 'error') return `Refresh failed · ${error}`;
  const all = refresh.scope === 'all';
  const cities = ({ length }) => countLabel(length, 'city', 'cities');
  const where = all ? ` in ${cities(refresh.cities)}` : '';
  const skipped =
    all && refresh.skipped.length
      ? ` · ${cities(refresh.skipped)} skipped, a job was running`
      : '';
  if (status === 'cancelled')
    return `Refresh: cancelled · ${changesText(summary, where)}${skipped}`;
  const { prices, cheaper, dearer, gone, requests, paid } = summary;
  if (requests || paid)
    return `Refresh: ${changesText(summary, where)}${skipped}`;
  // The cache can hold newer prices than the page, from another city's refresh.
  return cheaper || dearer || gone
    ? `Refresh: ${changesText(summary, where)} · no request needed${skipped}`
    : `Refresh: ${countLabel(prices, 'price', 'prices')}${where} already fresh, no request needed${skipped}`;
}
