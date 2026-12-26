// Pure rules and constants shared by the market comparison dialog, its toast
// and the store.

import { countLabel, countryName, localTime, money } from './format.js';

// The whole numbers of adults a comparison can price. Google Flights refuses a
// booking outside these; the select and store guard use this one list in the
// browser.
export const ADULT_COUNTS = Object.freeze([1, 2, 3, 4, 5, 6, 7, 8, 9]);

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

// Every vendor of both flights at the best price, with the amount it charges in
// its own currency. One with a `click` gets a button per flight; one that is
// only named appears once.
export function vendorLinks(market) {
  const links = [];
  for (const leg of [market.outbound, market.return]) {
    for (const { vendor, original, click } of leg?.confirmed?.offers ?? []) {
      const label = original
        ? `${vendor} · ${money(original.amount, original.currency)}`
        : vendor;
      if (click || !links.some((link) => link.label === label))
        links.push({ label, click });
    }
  }
  return links;
}

// The accessible name of a vendor's button: both flights can have the same label.
export function vendorAria(market, { label, click }) {
  const isReturn = market.return?.confirmed?.offers.some(
    (offer) => offer.click === click,
  );
  return `${label}, ${isReturn ? 'return' : 'outbound'} flight, ${countryName(market.code)}`;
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

// A range in steps of five minutes: the estimate knows only the usual pauses,
// while second loads and brakes after unanswered pages can add about 60 %.
export function estimateDuration(seconds) {
  const inSteps = (value, round) => 5 * round(value / 60 / 5);
  const low = inSteps(seconds, Math.floor);
  const high = inSteps(seconds * 1.6, Math.ceil);
  return low ? `${low}–${high} minutes` : `up to ${high} minutes`;
}

export const progressOf = (comparison) =>
  comparison.phase === 'vendors' ? comparison.vendors : comparison.search;

const flightText = (label, leg) =>
  `${label} flight ${leg.flights[0].origin} ${localTime(leg.departure)} → ${leg.flights.at(-1).destination}`;

// Which flights the own market does not list, after a comparison stopped there.
export function missingFlightText({ target, markets, current }) {
  const own = markets.find((market) => market.code === current);
  const missing = [
    own?.outbound?.status === 'not_seen' &&
      flightText('Outbound', target.outbound),
    own?.return?.status === 'not_seen' && flightText('Return', target.return),
  ].filter(Boolean);
  return `${missing.join(' and ')} not found in ${countryName(current)} for ${countLabel(target.adults, 'adult', 'adults')}`;
}

export function winnerText(comparison) {
  if (comparison.stopped) return missingFlightText(comparison);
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
