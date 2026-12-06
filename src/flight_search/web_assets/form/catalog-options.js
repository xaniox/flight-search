// The picker options of the search form, built from the catalogs of the
// server, without the DOM.
import { countryName } from '../format.js';
import { destinationValue, pickedDestination } from '../store.js';

const regions = new Map([['europe', 'Europe and neighbouring countries']]);

// `options` with an option under its code, marked unknown, before them for
// each of `codes` whose value (`valueOf`) they do not offer; `options` itself
// when they offer all.
function withUnknown(options, codes, valueOf = (code) => code) {
  const known = new Set(options.map(({ value }) => value));
  const missing = [...new Set(codes)].filter(
    (code) => !known.has(valueOf(code)),
  );
  return missing.length
    ? [
        ...missing.map((code) => ({
          value: valueOf(code),
          label: code,
          unknown: true,
        })),
        ...options,
      ]
    : options;
}

// The picker options of the catalogs and the values each form field may take.
// The destination picker prefixes its values with their form field
// (destinationPick). The defaults of the server config are the form defaults.
export function fromCatalogs(data) {
  const { defaults } = data;
  const labelForRegion = (code) => regions.get(code) || code;
  const airport = ({ code, name, city, country }) => ({
    value: code,
    label: `${code} · ${name}`,
    chip: code,
    detail:
      [city, country && countryName(country)].filter(Boolean).join(', ') ||
      undefined,
  });
  const airports = data.airports.map(airport);
  // Individual destination airports join regions and countries in both
  // modes; a configured dest or add_dest is preselected.
  const destinationAirports = airports.map((option) => ({
    ...option,
    value: destinationValue('dest', option.value),
  }));
  const airlines = data.airlines.map(({ code, name }) => ({
    value: code,
    label: `${code} · ${name}`,
    chip: code,
  }));
  const countries = data.countries.map((code) => ({
    value: destinationValue('countries', code),
    label: countryName(code),
    code,
  }));
  // A configured airline the catalogs do not know stays a choice under its
  // code, marked unknown, so it survives a reload.
  const knownAirlines = withUnknown(airlines, defaults.airlines);
  // Each group names the kind of its options in the singular, shown beside
  // a match while typing, so a match says what it is.
  const groups = {
    origin: [{ heading: 'Airports', kind: 'Airport', options: airports }],
    destination: [
      {
        heading: 'Regions',
        kind: 'Region',
        options: data.regions.map((code) => ({
          value: destinationValue('region', code),
          label: labelForRegion(code),
        })),
      },
      {
        heading: 'Countries',
        kind: 'Country',
        options: countries,
      },
      { heading: 'Airports', kind: 'Airport', options: destinationAirports },
    ],
    airlines: [
      { heading: 'Airlines', kind: 'Airline', options: knownAirlines },
    ],
  };
  const values = (list) =>
    list.flatMap(({ options }) => options.map(({ value }) => value));
  const choices = {
    origin: values(groups.origin),
    ...pickedDestination(values(groups.destination)),
    airlines: values(groups.airlines),
  };
  return {
    groups,
    choices,
    formDefaults: defaults,
    unknownMessages: data.unknown_code_messages,
  };
}

// `groups` with the chosen codes of `form` the catalogs do not know, from
// the config, a link or a saved form: an origin, a country or a destination
// airport stays a choice under its code, marked unknown, so its chip shows
// and the form names it as an error at its field (ADR 0016 decision 5).
// `groups` itself when they know every chosen code.
export function withChosen(groups, form) {
  const kept = (group, codes, valueOf) => {
    const options = withUnknown(group.options, codes, valueOf);
    return options === group.options ? group : { ...group, options };
  };
  const [regions, countries, airports] = groups.destination;
  const origin = groups.origin.map((group) => kept(group, form.origin));
  const destination = [
    regions,
    kept(countries, form.countries, (code) =>
      destinationValue('countries', code),
    ),
    kept(airports, form.dest, (code) => destinationValue('dest', code)),
  ];
  return origin[0] === groups.origin[0] &&
    destination.every((group, index) => group === groups.destination[index])
    ? groups
    : { ...groups, origin, destination };
}
