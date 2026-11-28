const countryNames = new Intl.DisplayNames(['de'], { type: 'region' });

export const countryName = (code) => countryNames.of(code);

export function money(value, currency) {
  return new Intl.NumberFormat('de', { style: 'currency', currency }).format(
    value,
  );
}

export function priceRange(low, high, currency) {
  return low === high
    ? money(low, currency)
    : `${money(low, currency)} – ${money(high, currency)}`;
}

export function duration(minutes) {
  return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, '0')} min`;
}

export function stayLabel(stay) {
  if (!Number.isInteger(stay) || stay < 0) return 'Aufenthaltszeit unbekannt';
  const days = Math.floor(stay / 1440);
  const hours = Math.floor((stay % 1440) / 60);
  return `${days ? days + ' d ' : ''}${hours} h ${stay % 60} min am Ziel`;
}

export function localTime(timestamp) {
  return timestamp.slice(11, 16);
}

export function dateLabel(day) {
  const [year, month, date] = day.split('-');
  return `${date}.${month}.${year}`;
}

export const route = (option) =>
  `${option.legs[0].origin} → ${option.legs.at(-1).destination}`;

export const clocks = (option) =>
  `${localTime(option.departure)} – ${localTime(option.arrival)}`;

export const segmentCount = (out, back) =>
  `${out.segments + back.segments} Segmente`;

export function countLabel(size, single, plural) {
  return `${size} ${size === 1 ? single : plural}`;
}
