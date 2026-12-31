// Every date, time, price, duration and country name of the interface is
// formatted here, as en-GB with month names (ADR 0012).
const locale = 'en-GB';

const countryNames = new Intl.DisplayNames([locale], { type: 'region' });
// Fixed names, because Intl writes September as `Sept` in en-GB. The weekdays
// come in the order of `Date#getUTCDay`, from Sunday; the form uses them too.
export const weekdays = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const months = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

export const countryName = (code) => countryNames.of(code);

export const cabinOptions = [
  { value: 'ECONOMY', label: 'Economy' },
  { value: 'PREMIUM_ECONOMY', label: 'Premium Economy' },
  { value: 'BUSINESS', label: 'Business' },
  { value: 'FIRST', label: 'First' },
];
export const cabinLabel = (value) =>
  cabinOptions.find((option) => option.value === value?.toUpperCase())?.label;

// A whole amount has no cents, any other shows two decimals: €293, €293.50.
export function money(value, currency) {
  const cents = Math.round(value * 100) % 100 !== 0;
  return new Intl.NumberFormat(locale, {
    style: 'currency',
    currency,
    minimumFractionDigits: cents ? 2 : 0,
  }).format(value);
}

// Whether a price with this surcharge over the cheapest counts as the
// cheapest: less than half a cent above it, so float noise of a sum still
// counts as cheapest.
export function atCheapest(surcharge) {
  return Math.round(surcharge * 100) <= 0;
}

export function priceRange(low, high, currency) {
  return low === high
    ? money(low, currency)
    : `${money(low, currency)} – ${money(high, currency)}`;
}

const hoursAndMinutes = [
  ['h', 60],
  ['m', 1],
];

// Minutes in the given units, like `2d 4h 30m`, without the parts that are
// zero.
function span(minutes, units) {
  const parts = [];
  let rest = minutes;
  for (const [unit, size] of units) {
    const count = Math.floor(rest / size);
    rest -= count * size;
    if (count) parts.push(`${count}${unit}`);
  }
  return parts.join(' ') || '0m';
}

// `4h 15m`, `4h`, `45m`
export const duration = (minutes) => span(minutes, hoursAndMinutes);

export function stayLabel(stay) {
  if (!Number.isInteger(stay) || stay < 0) return 'Length of stay unknown';
  return `${span(stay, [['d', 1440], ...hoursAndMinutes])} at destination`;
}

export function localTime(timestamp) {
  return timestamp.slice(11, 16);
}

// The calendar day of an ISO day or local timestamp, as a UTC date.
const utcDay = (timestamp) => new Date(`${timestamp.slice(0, 10)}T00:00Z`);

// The calendar days from a local departure to a local arrival: 0, 1, 2 …;
// an arrival on an earlier local day is 0, so it carries no mark.
export const daysLater = (departure, arrival) =>
  Math.max(0, Math.round((utcDay(arrival) - utcDay(departure)) / 86_400_000));

// The local arrival time, with `+1` for each calendar day after the local
// departure: `01:25 +1`.
export function arrivalTime(departure, arrival) {
  const days = daysLater(departure, arrival);
  return days > 0 ? `${localTime(arrival)} +${days}` : localTime(arrival);
}

function dayParts(day) {
  const date = utcDay(day);
  return {
    weekday: weekdays[date.getUTCDay()],
    date: date.getUTCDate(),
    month: months[date.getUTCMonth()],
    year: date.getUTCFullYear(),
  };
}

// `24 Mar 2027`
export function dateLabel(day) {
  const { date, month, year } = dayParts(day);
  return `${date} ${month} ${year}`;
}

// A day with its weekday, for the price matrix: `Wed 24 Mar`.
export function dayLabel(day) {
  const { weekday, date, month } = dayParts(day);
  return `${weekday} ${date} ${month}`;
}

// Two days with month and year once where they agree: `24–28 Mar 2027`,
// `28 Mar – 2 Apr 2027`, `30 Dec 2026 – 3 Jan 2027`.
export function dateRange(first, last) {
  const from = dayParts(first);
  const to = dayParts(last);
  if (first === last) return dateLabel(last);
  if (from.year !== to.year) return `${dateLabel(first)} – ${dateLabel(last)}`;
  if (from.month !== to.month)
    return `${from.date} ${from.month} – ${dateLabel(last)}`;
  return `${from.date}–${dateLabel(last)}`;
}

// The flight numbers of the legs: `A3501, A3117`.
export const flightNumbers = (option) =>
  option.legs.map((leg) => `${leg.airline}${leg.flight_number}`).join(', ');

const listFormat = new Intl.ListFormat(locale);

// `Rome`, `Rome and Lisbon`, `Rome, Barcelona and Lisbon`.
export const listText = (items) => listFormat.format(items);

export function countLabel(size, single, plural) {
  return `${size} ${size === 1 ? single : plural}`;
}

const ageUnits = [
  ['day', 'd', 86_400],
  ['hour', 'h', 3600],
  ['minute', 'm', 60],
];

// How long a job runs already: `45s`, `12m 04s`.
export function elapsedTime(seconds) {
  const whole = Math.max(0, Math.floor(seconds));
  const minutes = Math.floor(whole / 60);
  const rest = whole % 60;
  return minutes ? `${minutes}m ${String(rest).padStart(2, '0')}s` : `${rest}s`;
}

// How long ago a price was fetched, in its largest whole unit: `2 days ago`,
// `1 hour ago`, with `short` `2d ago`, `1h ago`; under a minute, or a time
// after `now`, is `just now`.
export function priceAge(fetchedAt, now, { short = false } = {}) {
  const seconds = Math.floor((now - new Date(fetchedAt)) / 1000);
  for (const [unit, letter, size] of ageUnits) {
    const count = Math.floor(seconds / size);
    if (count >= 1)
      return short
        ? `${count}${letter} ago`
        : `${countLabel(count, unit, `${unit}s`)} ago`;
  }
  return 'just now';
}

const durationUnits = [
  ['hour', 3600],
  ['minute', 60],
  ['second', 1],
];

// A duration of whole seconds in its largest whole unit, with one day as 24
// hours like the default of stale_after: `30 days`, `24 hours`, `90 minutes`,
// `1 hour`.
export function durationText(seconds) {
  const [unit, size] =
    seconds > 86_400 && seconds % 86_400 === 0
      ? ['day', 86_400]
      : durationUnits.find(([, size]) => seconds % size === 0);
  return countLabel(seconds / size, unit, `${unit}s`);
}

// The hour and minute of a moment in `timeZone`, the browser's own by
// default: `12:04`.
export function checkedTime(iso, timeZone) {
  return new Intl.DateTimeFormat(locale, {
    timeZone,
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(new Date(iso));
}

// Day, month, year and 24-hour clock of a moment in `timeZone`, the browser's
// own by default.
function momentParts(moment, timeZone) {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat(locale, {
      timeZone,
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    })
      .formatToParts(new Date(moment))
      .map(({ type, value }) => [type, value]),
  );
  return {
    day: `${Number(parts.day)} ${months[Number(parts.month) - 1]}`,
    year: parts.year,
    time: `${parts.hour}:${parts.minute}`,
  };
}

// The time a price was cached: `8 Dec 14:32`.
export function cachedTime(fetchedAt, timeZone) {
  const { day, time } = momentParts(fetchedAt, timeZone);
  return `${day} ${time}`;
}

// The time a comparison was stored, with the year only when it is not the
// current one: `25 Dec, 18:22`, `25 Dec 2025, 18:22`.
export function storedTime(storedAt, timeZone) {
  const { day, year, time } = momentParts(storedAt, timeZone);
  const current = momentParts(Date.now(), timeZone).year;
  return `${day}${year === current ? '' : ` ${year}`}, ${time}`;
}

// The title of a stale price's mark.
export const staleTitle = (fetchedAt) =>
  `Price cached ${cachedTime(fetchedAt)} — may have changed`;

// What a screen reader hears of a stale price, with its long age and the
// cached time: `Price from 2 days ago, cached 8 Dec 14:32, may have changed`.
export function staleLabel(fetchedAt, now, timeZone) {
  return `Price from ${priceAge(fetchedAt, now)}, cached ${cachedTime(fetchedAt, timeZone)}, may have changed`;
}
