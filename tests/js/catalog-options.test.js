import assert from 'node:assert/strict';
import test from 'node:test';
import {
  fromCatalogs,
  withChosen,
} from '../../src/flight_search/web_assets/form/catalog-options.js';

// A chosen code the catalogs do not know, from the config, a link or a saved
// form, stays a choice of the form, marked unknown, so its chip shows and
// the form can show it as an error (ADR 0016 decision 5). A configured
// airline the catalogs do not know survives a reload the same way.

const catalogs = {
  airports: [
    { code: 'FRA', name: 'Frankfurt', city: 'Frankfurt', country: 'DE' },
  ],
  airlines: [{ code: 'LH', name: 'Lufthansa' }],
  regions: ['europe'],
  countries: ['DE'],
  defaults: {
    origin: ['FRA'],
    region: [],
    countries: [],
    dest: [],
    airlines: ['ZZ'],
  },
};
const chosen = {
  origin: ['ZZO', 'FRA'],
  region: ['europe'],
  countries: ['UK', 'DE'],
  dest: ['ZZD'],
  airlines: [],
};

function unknownOption(groups, value) {
  const option = groups
    .flatMap(({ options }) => options)
    .find((candidate) => candidate.value === value);
  return option && { label: option.label, unknown: option.unknown };
}

for (const [field, group, value] of [
  ['origin', 'origin', 'ZZO'],
  ['countries', 'destination', 'countries:UK'],
  ['dest', 'destination', 'dest:ZZD'],
]) {
  test(`a chosen unknown ${field} code is offered under its code, marked unknown`, () => {
    const { groups } = fromCatalogs(catalogs);
    const code = value.slice(value.indexOf(':') + 1);
    assert.equal(unknownOption(groups[group], value), undefined);
    assert.deepEqual(unknownOption(withChosen(groups, chosen)[group], value), {
      label: code,
      unknown: true,
    });
  });
}

test('the options stay as they are while the catalogs know every chosen code', () => {
  const { groups } = fromCatalogs(catalogs);
  assert.equal(
    withChosen(groups, { ...chosen, origin: ['FRA'], countries: [], dest: [] }),
    groups,
  );
});

test('a configured unknown airline is offered under its code, marked unknown', () => {
  const { groups, choices } = fromCatalogs(catalogs);
  assert.ok(choices.airlines.includes('ZZ'));
  assert.deepEqual(unknownOption(groups.airlines, 'ZZ'), {
    label: 'ZZ',
    unknown: true,
  });
});
