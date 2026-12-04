import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createStore,
  formKeys,
  restoreForm,
} from '../../src/flight_search/web_assets/store.js';

// restoreForm(store, defaults, choices, entries = readSaved(mode)) restores a
// form from the entries it is given, in the format of formEntries (design note
// P2, §4 and §10 commit 1); the shareable link passes its own entries.

const DEFAULTS = {
  home: ['FRA', 'STR'],
  destination: ['region:europe'],
  airline_codes: [],
  start: '2026-12-04',
  end: '2026-12-20',
  min_nights: 2,
  max_nights: 3,
  depart_after: '9:5',
  depart_before: null,
  return_depart_after: null,
  return_arrive_before: '23:00',
  depart_days: ['Fri', 'Thu'],
  return_days: ['sunday'],
  allow_codeshare: true,
};
const CHOICES = {
  home: ['BCN', 'FRA', 'STR'],
  destination: ['region:europe', 'country:IT', 'country:ES'],
  airline_codes: ['LH', 'A3'],
};

// A saved form of the same mode that the given entries must win over.
function withSavedForm(mode, entries, body) {
  const saved = { [formKeys[mode]]: JSON.stringify(entries) };
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: {
      getItem: (key) => saved[key] ?? null,
      setItem: (key, value) => {
        saved[key] = value;
      },
      removeItem: (key) => delete saved[key],
    },
  });
  try {
    return body();
  } finally {
    if (original) Object.defineProperty(globalThis, 'localStorage', original);
    else delete globalThis.localStorage;
  }
}

test('restoreForm takes the given entries instead of the saved form', () => {
  const entries = new URLSearchParams([
    ['home', 'BCN'],
    ['start', '2026-12-05'],
    ['end', '2026-12-21'],
    ['destination', 'country:IT'],
    ['airline_codes', 'LH'],
    ['depart_days', 'sat'],
    ['return_days', 'mon'],
    ['min_nights', '1'],
    ['max_nights', '4'],
    ['depart_after', ''],
    ['depart_before', '20:00'],
    ['return_depart_after', '15:35'],
    ['return_arrive_before', ''],
  ]);
  const store = createStore();
  const form = withSavedForm(
    'roundtrip',
    [
      ['home', 'STR'],
      ['max_nights', '9'],
    ],
    () => restoreForm(store, DEFAULTS, CHOICES, entries),
  );

  assert.deepEqual(store.forms.roundtrip, form);
  assert.deepEqual(
    { ...form },
    {
      home: ['BCN'],
      start: '2026-12-05',
      end: '2026-12-21',
      destination: ['country:IT'],
      airline_codes: ['LH'],
      depart_days: ['sat'],
      return_days: ['mon'],
      min_nights: '1',
      max_nights: '4',
      depart_after: '',
      depart_before: '20:00',
      return_depart_after: '15:35',
      return_arrive_before: '',
      allow_codeshare: false,
      destinationChanged: true,
    },
  );
});

test('restoreForm drops given picker values the catalogs do not offer', () => {
  const store = createStore();
  store.mode = 'oneway';
  const form = withSavedForm('oneway', [], () =>
    restoreForm(
      store,
      DEFAULTS,
      CHOICES,
      new URLSearchParams([
        ['home', 'XXX'],
        ['home', 'FRA'],
        ['destination', 'region:europe'],
        ['destination', 'country:ZZ'],
        ['airline_codes', 'ZZ'],
        ['allow_codeshare', 'on'],
      ]),
    ),
  );

  assert.deepEqual(store.forms.oneway, form);
  assert.deepEqual(form.home, ['FRA']);
  assert.deepEqual(form.destination, ['region:europe']);
  assert.deepEqual(form.airline_codes, []);
  assert.equal(form.allow_codeshare, true);
  assert.equal(form.destinationChanged, false);
});
