import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createStore,
  formKeys,
  formLink,
  linkedForm,
  restoreForm,
  saveForm,
} from '../../src/flight_search/web_assets/store.js';

// restoreForm(store, defaults, choices, entries = readSaved(mode)) restores a
// form from the entries it is given (design note P2, §4); the
// shareable link passes its own entries. The saved form of a mode is the query
// of the link (LOG-DECISION-64, -65): CLI names, lists with commas, empty
// fields left out, a missing field empty (LOG-DECISION-62). A saved form in the
// former format is not read (LOG-REQUIREMENT-36).

// The defaults and the form use the names of the link and the request body;
// the destination is the three lists region, countries and dest
// (LOG-DECISION-112, -113).
const DEFAULTS = {
  from: ['FRA', 'STR'],
  region: ['europe'],
  countries: [],
  dest: [],
  airlines: [],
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
  from: ['BCN', 'FRA', 'STR'],
  region: ['europe'],
  countries: ['IT', 'ES'],
  dest: [],
  airlines: ['LH', 'A3'],
};

// Runs `body` with `saved` ({ mode: stored text }) in localStorage and returns
// what it returns and what is stored afterwards.
function withStorage(saved, body) {
  const items = Object.fromEntries(
    Object.entries(saved).map(([mode, value]) => [formKeys[mode], value]),
  );
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: {
      getItem: (key) => items[key] ?? null,
      setItem: (key, value) => {
        items[key] = String(value);
      },
      removeItem: (key) => delete items[key],
    },
  });
  try {
    return { result: body(), items };
  } finally {
    if (original) Object.defineProperty(globalThis, 'localStorage', original);
    else delete globalThis.localStorage;
  }
}

// The fields of a stored query, without `mode` (stored with or
// without mode and leading `?`).
function storedFields(text) {
  const fields = new URLSearchParams(text);
  fields.delete('mode');
  return [...fields];
}

function restoredFrom(saved, mode = 'roundtrip') {
  const store = createStore();
  store.mode = mode;
  return withStorage(saved, () => restoreForm(store, DEFAULTS, CHOICES)).result;
}

test('restoreForm takes the given entries instead of the saved form', () => {
  const { entries } = linkedForm(
    '?mode=roundtrip&from=BCN&start=2026-12-05&end=2026-12-21' +
      '&countries=IT&airlines=LH&depart_days=sat&return_days=mon' +
      '&min_nights=1&max_nights=4&depart_before=20:00' +
      '&return_depart_after=15:35',
  );
  const store = createStore();
  const { result: form } = withStorage(
    { roundtrip: 'mode=roundtrip&from=STR&max_nights=9' },
    () => restoreForm(store, DEFAULTS, CHOICES, entries),
  );

  assert.deepEqual(store.forms.roundtrip, form);
  assert.deepEqual(
    { ...form },
    {
      from: ['BCN'],
      start: '2026-12-05',
      end: '2026-12-21',
      region: [],
      countries: ['IT'],
      dest: [],
      airlines: ['LH'],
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
  const { entries } = linkedForm(
    '?mode=oneway&from=XXX,FRA&region=europe&countries=ZZ&airlines=ZZ' +
      '&allow_codeshare=true',
  );
  const { result: form } = withStorage({}, () =>
    restoreForm(store, DEFAULTS, CHOICES, entries),
  );

  assert.deepEqual(store.forms.oneway, form);
  assert.deepEqual(form.from, ['FRA']);
  assert.deepEqual(form.region, ['europe']);
  assert.deepEqual(form.countries, []);
  assert.deepEqual(form.airlines, []);
  assert.equal(form.allow_codeshare, true);
  assert.equal(form.destinationChanged, false);
});

// Design note R §4: the destination counts as changed once one of its three
// lists differs from its default, compared as a set per list.
test('the destination is changed when one of its lists differs from its default', () => {
  const defaults = { ...DEFAULTS, region: ['europe'], countries: ['IT', 'ES'] };
  const restored = (query) => {
    const store = createStore();
    const { entries } = linkedForm(`?mode=roundtrip&${query}`);
    return withStorage({}, () => restoreForm(store, defaults, CHOICES, entries))
      .result;
  };

  const same = restored('region=europe&countries=ES,IT');
  assert.deepEqual(
    [same.region, same.countries, same.dest],
    [['europe'], ['ES', 'IT'], []],
  );
  assert.equal(same.destinationChanged, false);
  assert.equal(restored('region=europe&countries=IT').destinationChanged, true);
  assert.equal(restored('countries=IT,ES').destinationChanged, true);
});

test('without a saved form the form takes the defaults in its own format', () => {
  assert.deepEqual(
    { ...restoredFrom({}) },
    {
      from: ['FRA', 'STR'],
      start: '2026-12-04',
      end: '2026-12-20',
      region: ['europe'],
      countries: [],
      dest: [],
      airlines: [],
      depart_days: ['thu', 'fri'],
      return_days: ['sun'],
      min_nights: '2',
      max_nights: '3',
      depart_after: '09:05',
      depart_before: '',
      return_depart_after: '',
      return_arrive_before: '23:00',
      allow_codeshare: true,
      destinationChanged: false,
    },
  );
});

// Choices the catalogs no longer offer and fields the form does not know drop.
test('the saved query of a mode restores its form; a missing field is empty', () => {
  const form = restoredFrom({
    roundtrip:
      'mode=roundtrip&from=XXX,BCN,STR&countries=IT,ES&depart_days=thu,fri' +
      '&max_nights=4&max_requests=42',
  });

  assert.deepEqual(
    { ...form },
    {
      from: ['BCN', 'STR'],
      start: '',
      end: '',
      region: [],
      countries: ['IT', 'ES'],
      dest: [],
      airlines: [],
      depart_days: ['thu', 'fri'],
      return_days: [],
      min_nights: '',
      max_nights: '4',
      depart_after: '',
      depart_before: '',
      return_depart_after: '',
      return_arrive_before: '',
      allow_codeshare: false,
      destinationChanged: true,
    },
  );
});

test('a saved form in the former format is ignored like no saved form', () => {
  const former = JSON.stringify([
    ['home', 'BCN'],
    ['destination', 'country:IT'],
    ['max_nights', '9'],
  ]);
  // The unread entry gives way to the query of the restored form.
  const { items } = withStorage({ roundtrip: former }, () =>
    restoreForm(createStore(), DEFAULTS, CHOICES),
  );
  assert.equal(
    new URLSearchParams(items[formKeys.roundtrip]).get('from'),
    'FRA,STR',
  );

  assert.deepEqual(restoredFrom({ roundtrip: former }), restoredFrom({}));
  assert.deepEqual(restoredFrom({ roundtrip: former }).from, ['FRA', 'STR']);
});

test('saving a form stores the query of its link, which restores it equal', () => {
  const store = createStore();
  const { entries } = linkedForm(
    '?mode=roundtrip&from=BCN&start=2026-12-05&end=2026-12-21&region=europe' +
      '&airlines=LH&depart_days=fri&return_days=sun&min_nights=1&max_nights=4' +
      '&depart_after=07:30&allow_codeshare=true',
  );
  const { items } = withStorage({}, () => {
    restoreForm(store, DEFAULTS, CHOICES, entries);
    saveForm(store);
  });
  const stored = items[formKeys.roundtrip];

  assert.deepEqual(
    storedFields(stored),
    storedFields(formLink(store.forms.roundtrip, 'roundtrip')),
  );
  assert.deepEqual(storedFields(stored), [
    ['from', 'BCN'],
    ['start', '2026-12-05'],
    ['end', '2026-12-21'],
    ['region', 'europe'],
    ['airlines', 'LH'],
    ['depart_days', 'fri'],
    ['return_days', 'sun'],
    ['min_nights', '1'],
    ['max_nights', '4'],
    ['depart_after', '07:30'],
    ['allow_codeshare', 'true'],
  ]);
  assert.deepEqual(restoredFrom({ roundtrip: stored }), store.forms.roundtrip);
});

// A time field shows only `HH:MM`; a linked or saved time it cannot show would
// filter the search unseen, so it is completed or dropped.
test('restoreForm completes linked and saved times and drops invalid ones', () => {
  const { entries } = linkedForm(
    '?mode=roundtrip&depart_after=7&depart_before=25:00' +
      '&return_depart_after=9:5&return_arrive_before=noon',
  );
  const linked = withStorage({}, () =>
    restoreForm(createStore(), DEFAULTS, CHOICES, entries),
  ).result;
  const saved = restoredFrom({
    roundtrip: 'mode=roundtrip&depart_after=7&depart_before=23:60',
  });

  for (const form of [linked, saved]) assert.equal(form.depart_after, '07:00');
  assert.equal(linked.depart_before, '');
  assert.equal(linked.return_depart_after, '09:05');
  assert.equal(linked.return_arrive_before, '');
  assert.equal(saved.depart_before, '');
});
