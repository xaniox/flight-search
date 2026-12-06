// Pure display rules shared by the market comparison dialog and its toast.

import { countLabel, countryName, localTime, money } from './format.js';

const statusLabels = {
  not_seen: 'not seen',
  currency_mismatch: 'different currency',
  failed: 'failed',
};

export function statusOf(market) {
  return (
    statusLabels[market.status] ??
    statusLabels[market.outbound?.status] ??
    'not checked'
  );
}

export const isRanked = (market) => Boolean(market.ranked);

export const usesShoppingFallback = (market) =>
  market.confirmation_status !== 'full' && market.ranking_total != null;

export function totalLabel(market, currency) {
  if (market.ranking_total != null)
    return money(market.ranking_total, currency);
  if (market.total != null) return money(market.total, currency);
  return statusOf(market);
}

export function legLabel(leg, currency) {
  if (!leg) return '—';
  if (leg.status === 'priced' && leg.price != null)
    return money(leg.price, leg.currency ?? currency);
  return statusLabels[leg.status] ?? leg.status;
}

export function confirmedLabel(market, currency) {
  if (market.confirmed_total == null) return '—';
  const partial =
    market.confirmation_status === 'partial' ? ' · partially confirmed' : '';
  return `${money(market.confirmed_total, currency)}${partial}`;
}

export function deltaLabel(value, currency) {
  if (value == null) return '—';
  if (value === 0) return 'current';
  return `${value > 0 ? '+' : ''}${money(value, currency)}`;
}

export function vendorLinks(market) {
  const seen = new Set();
  const links = [];
  for (const confirmed of [
    market.outbound?.confirmed,
    market.return?.confirmed,
  ]) {
    if (confirmed?.status !== 'full') continue;
    const label =
      confirmed.vendor ||
      (confirmed.airline_direct ? 'Airline direct' : 'Vendor');
    const key = `${label}|${confirmed.booking_url ?? ''}`;
    if (seen.has(key)) continue;
    seen.add(key);
    links.push({ label, url: confirmed.booking_url });
  }
  return links;
}

export function itineraryLines(leg) {
  return (leg?.flights ?? []).map(
    (flight) =>
      `${flight.origin} ${localTime(flight.departure)} → ${flight.destination} ${localTime(flight.arrival)} · ${flight.airline_name} ${flight.airline}${flight.flight_number}`,
  );
}

export function stopLabel(leg) {
  if (leg?.stops == null) return '';
  return leg.stops === 0
    ? 'direct'
    : `${leg.stops} ${leg.stops === 1 ? 'stop' : 'stops'}`;
}

export const marketLinkLabel = (market) =>
  market.status === 'priced' ? 'Open' : 'Search';

export const marketLinkAria = (market) =>
  `Open Google Flights in ${countryName(market.code)}`;

export const vendorPagesLabel = (estimate) =>
  estimate.vendor_requests_max > estimate.vendor_requests
    ? `${estimate.vendor_requests}–${estimate.vendor_requests_max}`
    : String(estimate.vendor_requests);

export function estimateDuration(seconds) {
  const minutes = Math.max(1, Math.round((seconds ?? 0) / 60));
  return countLabel(minutes, 'minute', 'minutes');
}

export const progressOf = (comparison) =>
  comparison.phase === 'vendors' ? comparison.vendors : comparison.search;

export function winnerText(comparison) {
  const winner = comparison.winner;
  if (!winner) return 'no market with a price';
  const row = comparison.markets.find((market) => market.code === winner);
  const currency = comparison.currency || comparison.target?.currency || 'EUR';
  const delta = row?.delta_to_current;
  const saving =
    delta == null
      ? ''
      : delta < 0
        ? ` · ${money(-delta, currency)} cheaper`
        : ' · already cheapest';
  return `Cheapest market: ${countryName(winner)}${saving}`;
}
