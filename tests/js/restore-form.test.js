import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createStore,
  destinationPick,
  destinationValue,
  emptyForm,
  formKeys,
  formLink,
  linkedForm,
  pickedDestination,
  restoreForm,
  saveForm,
  searchFields,
  submitSearch,
} from '../../src/flight_search/web_assets/store.js';
import { held } from './fakes.js';

// The form as a link, in storage, in the address and in the request. The
// shareable link and the saved form share one query, `?mode=<mode>&` plus the
// fields under the names of the CLI options in snake_case, lists separated by
// commas, empty fields left out. Blank travel settings stay in it, because a
// missing one means the CLI default. The destination is the three lists region,
// countries and dest.

const LINK_DEFAULTS = { adults: '1', max_stops: 'ANY', cabin: 'ECONOMY' };
const TRAVEL_FIELDS = { adults: '3', max_stops: '0', cabin: 'BUSINESS' };

const DEFAULTS = {
  ...TRAVEL_FIELDS,
  linkSettings: LINK_DEFAULTS,
  origin: ['FRA', 'STR'],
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
  origin: ['BCN', 'FRA', 'STR'],
  region: ['europe', 'weekend'],
  countries: ['IT', 'ES'],
  dest: ['ATH'],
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

// The form of a page opened without a link, with `saved` in storage.
function restored(saved, mode = 'roundtrip') {
  const store = createStore();
  store.mode = mode;
  return withStorage(saved, () => restoreForm(store, DEFAULTS, CHOICES)).result;
}

// The form of a page opened with the link `search`.
function opened(search, saved = {}) {
  const { mode, entries } = linkedForm(search);
  const store = createStore();
  store.mode = mode;
  return withStorage(saved, () =>
    restoreForm(store, DEFAULTS, CHOICES, entries),
  ).result;
}

const SHARED =
  '&region=europe&countries=IT&dest=ATH&airlines=A3,LH&depart_days=thu,fri';
const TRAVEL_QUERY = new URLSearchParams(TRAVEL_FIELDS).toString();
const LINKS = {
  roundtrip:
    '?mode=roundtrip&origin=BCN,FRA&start=2026-12-05&end=2026-12-21' +
    `${SHARED}&return_days=mon,sun&min_nights=1&max_nights=4&${TRAVEL_QUERY}` +
    '&depart_after=07:30&depart_before=20:00&return_depart_after=15:35' +
    '&return_arrive_before=22:00&allow_codeshare=true',
  oneway:
    '?mode=oneway&origin=BCN,FRA&start=2026-12-05&end=2026-12-21' +
    `${SHARED}&${TRAVEL_QUERY}&depart_after=07:30&depart_before=20:00&allow_codeshare=true`,
};

test('a link fills every field and goes before the saved form', () => {
  const form = opened(LINKS.roundtrip, {
    roundtrip: 'mode=roundtrip&origin=STR&max_nights=9',
  });

  assert.deepEqual(
    { ...form },
    {
      ...TRAVEL_FIELDS,
      origin: ['BCN', 'FRA'],
      start: '2026-12-05',
      end: '2026-12-21',
      region: ['europe'],
      countries: ['IT'],
      dest: ['ATH'],
      airlines: ['A3', 'LH'],
      depart_days: ['thu', 'fri'],
      return_days: ['mon', 'sun'],
      min_nights: '1',
      max_nights: '4',
      depart_after: '07:30',
      depart_before: '20:00',
      return_depart_after: '15:35',
      return_arrive_before: '22:00',
      allow_codeshare: true,
    },
  );
});

for (const [mode, link] of Object.entries(LINKS)) {
  test(`the form of a ${mode} link gives the same link again and is saved as its query`, () => {
    const store = createStore();
    store.mode = mode;
    store.forms[mode] = opened(link);
    const { items } = withStorage({}, () => saveForm(store));

    assert.equal(formLink(store.forms[mode], mode), link);
    assert.deepEqual(items, { [formKeys[mode]]: link.slice(1) });
    assert.deepEqual(
      restored({ [mode]: items[formKeys[mode]] }, mode),
      store.forms[mode],
    );
  });
}

test('a one-way link leaves the fields of a round trip out', () => {
  assert.equal(formLink(opened(LINKS.roundtrip), 'oneway'), LINKS.oneway);
});

test('a link or saved form fills omitted travel settings from the built-in defaults and ignores unknown fields', () => {
  const query =
    'mode=roundtrip&origin=BCN&max_nights=4&allow_codeshare=false&watchlist=1';

  for (const form of [opened(`?${query}`), restored({ roundtrip: query })])
    assert.deepEqual(
      { ...form },
      { ...emptyForm(), ...LINK_DEFAULTS, origin: ['BCN'], max_nights: '4' },
    );
  const { allow_codeshare, ...others } = emptyForm();
  assert.equal(allow_codeshare, false);
  assert.ok(Object.values(others).every((value) => !value.length));
});

test('a link keeps explicit blank travel settings for field validation', () => {
  const query = 'mode=roundtrip&origin=BCN&adults=&max_stops=&cabin=';
  const form = opened(`?${query}`);
  const request = searchFields(form);
  const reopened = opened(formLink(form, 'roundtrip'));

  for (const field of Object.keys(LINK_DEFAULTS)) {
    assert.equal(form[field], '');
    assert.equal(request[field], '');
    assert.equal(reopened[field], '');
  }
});

test('an address without a valid mode is no link', () => {
  for (const search of ['', '?', '?origin=FRA', '?mode=multi&origin=FRA'])
    assert.equal(linkedForm(search), null, search);
});

test('without a saved form, or with one that is no form, the form takes the defaults in its own format', () => {
  const unreadable = JSON.stringify([['origin', 'BCN']]);

  for (const saved of [{}, { roundtrip: unreadable }])
    assert.deepEqual(
      { ...restored(saved) },
      {
        ...TRAVEL_FIELDS,
        origin: ['FRA', 'STR'],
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
      },
    );
});

// A code the catalogs do not know, from a link or a saved form, stays in
// its field, so the form can name it as an error there instead of
// searching the rest unseen (ADR 0016 decision 5): an origin, a country, a
// destination airport, an airline. These codes restore upper-cased and
// trimmed, as server and CLI read them. An unknown region drops.
test('a link or saved form reads codes in any case, keeps unknown ones and drops unknown regions', () => {
  const query =
    'mode=oneway&origin=XXX,fra&region=europe,nowhere&countries=ZZ, it' +
    '&dest=qqq&airlines=xx,lh&cabin=business';

  for (const form of [
    opened(`?${query}`),
    restored({ oneway: query }, 'oneway'),
  ]) {
    assert.deepEqual(form.origin, ['XXX', 'FRA']);
    assert.deepEqual(form.region, ['europe']);
    assert.deepEqual(form.countries, ['ZZ', 'IT']);
    assert.deepEqual(form.dest, ['QQQ']);
    assert.deepEqual(form.airlines, ['XX', 'LH']);
    assert.equal(form.cabin, 'BUSINESS');
  }
});

// A time field shows only `HH:MM`; a linked or saved time it cannot show would
// filter the search unseen, so it is completed or dropped.
test('a linked or saved time is completed, and an invalid one dropped', () => {
  const query =
    'mode=roundtrip&depart_after=7&depart_before=25:00' +
    '&return_depart_after=9:5&return_arrive_before=23:60';

  for (const form of [opened(`?${query}`), restored({ roundtrip: query })]) {
    assert.equal(form.depart_after, '07:00');
    assert.equal(form.depart_before, '');
    assert.equal(form.return_depart_after, '09:05');
    assert.equal(form.return_arrive_before, '');
  }
  assert.equal(
    opened('?mode=roundtrip&depart_after=noon').depart_after,
    '',
    'a word is no time',
  );
});

// The address mirrors the form; after Search flights it holds the search,
// also when Safari refuses replaceState after more than 100 calls in 10 s.
for (const refused of [false, true]) {
  test(`Search flights writes the address anew${refused ? ' once the browser takes the refused update' : ''}`, (t) => {
    let refusing = refused;
    let address = '?mode=roundtrip&start=2020-01-01';
    // Node has no `history` a mock could replace.
    globalThis.history = {
      replaceState(state, title, url) {
        if (refusing) throw new Error('SecurityError: too many calls');
        address = url;
      },
    };
    t.after(() => delete globalThis.history);
    t.mock.method(globalThis, 'fetch', () => held().response);
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const store = createStore();
    store.forms.roundtrip = { ...emptyForm(), start: '2027-03-20' };

    if (refused) saveForm(store);
    submitSearch(store, searchFields(store.forms.roundtrip), () => true);
    refusing = false;
    t.mock.timers.tick(refused ? 10_000 : 0);

    assert.equal(address, formLink(store.forms.roundtrip, 'roundtrip'));
  });
}

test('the request body names every field, an empty one as an empty list or null', () => {
  const body = {
    ...LINK_DEFAULTS,
    start: '2026-12-05',
    end: '2026-12-21',
    origin: ['BCN'],
    depart_days: ['fri'],
    airlines: [],
    allow_codeshare: false,
    region: [],
    countries: [],
    dest: [],
    depart_after: '06:00',
    depart_before: null,
  };
  const link =
    '&origin=BCN&start=2026-12-05&end=2026-12-21&depart_days=fri' +
    '&depart_after=06:00';

  assert.deepEqual(
    searchFields(opened(`?mode=oneway${link}`), 'oneway'),
    body,
    'a cleared destination is not left to the defaults',
  );
  assert.deepEqual(
    searchFields(opened(`?mode=roundtrip${link}&max_nights=2`), 'roundtrip'),
    {
      ...body,
      return_days: [],
      min_nights: null,
      max_nights: 2,
      return_depart_after: null,
      return_arrive_before: null,
    },
  );
});

// The destination picker shows the three lists of the form in one list, and
// its choice sets the three lists again.
test('the destination pick lists region, countries and airports apart and gives them back', () => {
  const form = { region: ['GR'], countries: ['GR', 'IT'], dest: ['ATH'] };
  const pick = destinationPick(form);

  // The order of the chips; a region may be named like a country code.
  assert.deepEqual(
    pick,
    [
      ['region', 'GR'],
      ['countries', 'GR'],
      ['countries', 'IT'],
      ['dest', 'ATH'],
    ].map(([name, code]) => destinationValue(name, code)),
  );
  assert.deepEqual(pickedDestination(pick), form);
  const empty = { region: [], countries: [], dest: [] };
  assert.deepEqual(pickedDestination(destinationPick(empty)), empty);
});
