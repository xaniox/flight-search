// Pure rules and constants shared by the market comparison dialog, its toast
// and the store. The server decides section and order of the markets (ADR 0010).

import {
  checkedTime,
  countLabel,
  countryName,
  dateLabel,
  dateRange,
  money,
  storedTime,
} from './format.js';

// The whole numbers of adults a comparison can price. Google Flights refuses a
// booking outside these; the select and store guard use this one list in the
// browser.
export const ADULT_COUNTS = Object.freeze([1, 2, 3, 4, 5, 6, 7, 8, 9]);

const OPEN_GROUPS = 5;
const NO_CHEAPER_MARKET = 'No cheaper market found';

const statusLabels = {
  not_seen: 'not seen',
  currency_mismatch: 'different currency',
  failed: 'failed',
};

const adultsLabel = (count) => countLabel(count, 'adult', 'adults');
const marketsLabel = (count) => countLabel(count, 'market', 'markets');

const ticket = (label, { booking_url: url, confirmed }, searchPrice) => {
  const vendorPrice = confirmed?.status === 'full' ? confirmed.price : null;
  return {
    label,
    url,
    price: vendorPrice ?? searchPrice,
    offers: vendorPrice == null ? [] : confirmed.offers,
    checked: confirmed != null,
  };
};

const flightTicket = (label, leg) =>
  ticket(label, leg, leg.status === 'priced' ? leg.price : null);

// The tickets of a market as rows, those of the better way to book first.
// `filled` marks the round-trip ticket where it is the better one.
export function ticketRows(market, currency) {
  const { outbound, return: back, roundtrip, one_ticket: oneTicket } = market;
  const both = roundtrip && ticket('Round trip', roundtrip, null);
  const tickets = back
    ? [flightTicket('Outbound', outbound), flightTicket('Return', back)]
    : [flightTicket('Flight', outbound)];
  if (both) tickets[oneTicket ? 'unshift' : 'push'](both);

  return tickets.map((entry) => {
    const { label, url, price, offers } = entry;
    const aria = (destination) =>
      `${destination} · ${label} · ${countryName(market.code)}, opens in a new tab`;
    let note = null;
    if (price == null)
      note = entry === both && !both.checked ? 'Not checked' : 'No price found';
    else if (!offers.length) note = 'No vendor price';
    return {
      label,
      price: price == null ? null : money(price, currency),
      note,
      filled: entry === both && oneTicket,
      vendors: offers.map(({ vendor, original, click }) => {
        const text = original
          ? `${vendor} · ${money(original.amount, original.currency)}`
          : vendor;
        return { name: vendor, label: text, click, aria: aria(text) };
      }),
      google: { url, aria: aria('Google Flights') },
    };
  });
}

// Markets with the same key offer the same prices at the same vendors.
const offersKey = (market, currency) =>
  JSON.stringify(
    ticketRows(market, currency).map(({ label, price, vendors }) => [
      label,
      price,
      vendors.map((vendor) => vendor.name).sort(),
    ]),
  );

const grouped = (items, key) => [...Map.groupBy(items, key).values()];

function ticketLabel(markets) {
  if (!markets[0].return) return 'One-way ticket';
  if (markets.every((market) => market.one_ticket))
    return 'One round-trip ticket';
  return markets.some((market) => market.one_ticket)
    ? 'Separate or round-trip tickets'
    : 'Two separate tickets';
}

// The markets with one total. `own` is the market of the search, if it has a
// price: only then there is a saving.
function priceGroup(markets, { own, currency, first = false }) {
  const [{ best_total: total }] = markets;
  const checked = markets.every((market) => market.checked);
  const uncertain = !checked || Boolean(own && !own.checked);
  return {
    total: money(total, currency),
    checked,
    cheapest: first && checked,
    saving: own
      ? `${uncertain ? 'Potentially ' : ''}${money(own.best_total - total, currency)} less than ${countryName(own.code)}`
      : null,
    ticket: ticketLabel(markets),
    sets: grouped(markets, (market) => offersKey(market, currency)),
  };
}

// Markets that were not asked could still have a price or a lower one.
const askedAll = ({ status, shopping_error: shoppingError }) =>
  status === 'done' && !shoppingError;

function resultNotice(comparison, own, groups) {
  const { markets, current, error } = comparison;
  if (!markets.length) return error ? null : 'No market was checked.';
  if (groups.length)
    return own
      ? null
      : `No price for ${countryName(current)}. Savings are unavailable.`;
  if (!askedAll(comparison)) return null;
  return own ? NO_CHEAPER_MARKET : 'No market has a price for these flights.';
}

// The markets that are not cheaper, only by name: per section the prices, then
// the reasons of the markets without one.
function restSections(markets, currency) {
  return [
    ['same', (count) => `${count} at the same price`],
    ['more', (count) => `${countLabel(count, 'costs', 'cost')} more`],
    ['unchecked', (count) => `${count} not fully checked`],
  ].flatMap(([section, title]) => {
    const members = markets.filter((market) => market.section === section);
    if (!members.length) return [];
    const label = ({ best_total: total, status }) =>
      total == null ? statusLabels[status] : money(total, currency);
    const tiers = [...Map.groupBy(members, label)].map(([tier, entries]) => ({
      label: tier,
      names: entries
        .map((market) => countryName(market.code))
        .sort((a, b) => a.localeCompare(b, 'en')),
    }));
    return [{ title: title(members.length), tiers }];
  });
}

// The result of an ended comparison as the dialog shows it.
export function resultView(comparison) {
  const { markets, currency } = comparison;
  const own = markets.find(
    (market) => market.section === 'own' && market.best_total != null,
  );
  const cheaper = grouped(
    markets.filter((market) => market.section === 'cheaper'),
    (market) => market.best_total,
  ).map((members, place) =>
    priceGroup(members, { own, currency, first: place === 0 }),
  );
  const more = cheaper.slice(OPEN_GROUPS);
  return {
    notice: resultNotice(comparison, own, cheaper),
    groups: cheaper.slice(0, OPEN_GROUPS),
    more: more.length
      ? {
          label: countLabel(
            more.length,
            'more cheaper price',
            'more cheaper prices',
          ),
          groups: more,
        }
      : null,
    own: own ? priceGroup([own], { currency }) : null,
    rest: restSections(markets, currency),
  };
}

const ends = { done: 'Finished', cancelled: 'Cancelled', error: 'Failed' };

// The view of the dialog. `comparison` is the one of this session for the
// chosen flights and adults, `stored` the earlier one the server offers for
// them, `loading` while it has not answered, and `choosing` whether the user
// went to the options, which then stay until a start.
export function dialogView({ comparison, stored, choosing, loading = false }) {
  if (comparison?.status === 'running') return 'running';
  if (choosing) return 'options';
  if (comparison) return comparison.stopped ? 'stopped' : 'result';
  if (stored) return 'stored';
  return loading ? 'loading' : 'options';
}

// `Finished 18:22 · 189 markets · 1 adult`, for a stored comparison
// `From 25 Dec, 18:22 · …`
export const endLine = (comparison, timeZone) =>
  [
    comparison.stored_at
      ? `From ${storedTime(comparison.stored_at, timeZone)}`
      : `${ends[comparison.status]} ${checkedTime(comparison.checked_at, timeZone)}`,
    marketsLabel(comparison.markets.length),
    adultsLabel(comparison.target.adults),
  ].join(' · ');

// What an ended comparison could not do.
export const gapsOf = (comparison) =>
  [
    comparison.vendor_error &&
      `Vendor prices incomplete: ${comparison.vendor_error}.`,
    comparison.shopping_error &&
      `Market check incomplete: ${comparison.shopping_error}. The other markets were not checked.`,
    comparison.history_save_failed && 'Not saved to history.',
  ].filter(Boolean);

// `FRA → LIS → FRA · 18–22 Feb 2027`
export function tripLabel({ outbound, return: back }) {
  if (!back) return `${outbound.route} · ${dateLabel(outbound.date)}`;
  const [origin, destination] = back.route.split(' → ');
  const route = outbound.route.endsWith(` → ${origin}`)
    ? `${outbound.route} → ${destination}`
    : `${outbound.route}, ${back.route}`;
  return `${route} · ${dateRange(outbound.date, back.date)}`;
}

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

const phases = {
  searching: {
    titles: {
      waiting: 'Markets',
      running: 'Checking markets',
      done: 'Markets checked',
    },
    progress: 'search',
    unit: 'markets',
  },
  vendors: {
    titles: {
      waiting: 'Vendor prices',
      running: 'Checking vendor prices',
      done: 'Vendor prices checked',
    },
    progress: 'vendors',
    unit: 'flights',
  },
  roundtrip: {
    titles: {
      waiting: 'Round-trip prices',
      running: 'Checking round-trip prices',
      done: 'Round-trip prices checked',
    },
    progress: 'roundtrips',
    unit: 'tickets',
  },
};
const phaseOf = (comparison) => phases[comparison.phase] ?? phases.searching;

export const phaseLabel = (comparison) => phaseOf(comparison).titles.running;

export const progressOf = (comparison) =>
  comparison[phaseOf(comparison).progress];

// The steps of a running comparison; a one-way flight has no round-trip ticket.
export function stepsOf(comparison) {
  const steps = [phases.searching, phases.vendors];
  if (comparison.target.return) steps.push(phases.roundtrip);
  const running = steps.indexOf(phaseOf(comparison));
  return steps.map(({ titles, progress, unit }, place) => {
    const state =
      place < running ? 'done' : place > running ? 'waiting' : 'running';
    return { state, title: titles[state], unit, ...comparison[progress] };
  });
}

const foundLabels = { not_seen: 'Not seen', failed: 'Failed' };

// The flights of a comparison that stopped at the own market, each with
// whether that market lists it, and what is missing.
export function missingFlights({ target, markets, current }) {
  const own = markets.find((market) => market.code === current);
  const flights = [
    ['Outbound', target.outbound, own?.outbound],
    ['Return', target.return, own?.return],
  ]
    .filter(([, leg]) => leg)
    .map(([direction, leg, answer]) => ({
      label: target.return ? direction : 'Flight',
      leg,
      status: answer?.status,
      found: foundLabels[answer?.status] ?? 'Found',
    }));
  const missing = flights.filter((flight) => flight.status === 'not_seen');
  let names = 'Flight';
  if (missing.length > 1) names = 'Outbound and return flights';
  else if (target.return) names = `${missing[0].label} flight`;
  return { title: `${names} missing in ${countryName(current)}`, flights };
}

// The notice of an ended comparison, in the words of its result.
export function winnerText(comparison) {
  if (comparison.stopped) return missingFlights(comparison).title;
  const { groups, own } = resultView(comparison);
  if (!groups.length && !askedAll(comparison))
    return 'not all markets were checked';
  if (!comparison.winner) return 'no market with a price';
  if (own && !groups.length) return NO_CHEAPER_MARKET;
  const saving = groups[0]?.saving ? ` · ${groups[0].saving}` : '';
  return `Cheapest market: ${countryName(comparison.winner)}${saving}`;
}
