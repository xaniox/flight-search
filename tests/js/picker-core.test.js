import assert from 'node:assert/strict';
import test from 'node:test';
import {
  catalog,
  initial,
  step,
  view,
} from '../../src/flight_search/web_assets/picker/core.js';

// The rules a browser test does not show already: opening, choosing, Escape,
// the search × and the growing list are in tests/e2e/test_browser_picker.py.
//
// The action fields are `text` for `input`, `value` for `pick`,
// `hover`, `remove` and `set`, and `key` with the DOM key name for `key`.
// An option row of `view` carries `value`, `label`, `kind` and
// `selected`; a heading row carries `heading` and no `value`. A chip carries
// `value`, `label` and `marked`.

const destinations = catalog([
  {
    heading: 'Regions',
    kind: 'Region',
    options: [
      { value: 'region:europe', label: 'Europe and neighbouring countries' },
    ],
  },
  {
    heading: 'Countries',
    kind: 'Country',
    options: [
      { value: 'country:CY', label: 'Cyprus', code: 'CY' },
      { value: 'country:HR', label: 'Croatia', code: 'HR' },
    ],
  },
  {
    heading: 'Airports',
    kind: 'Airport',
    options: [
      {
        value: 'airport:MYP',
        label: 'MYP · Mayopa Test Airport',
        chip: 'MYP',
        detail: 'Mayopa',
      },
      {
        value: 'airport:EYP',
        label: 'EYP · El Alcaravan - Yopal Airport',
        chip: 'EYP',
        detail: 'Yopal',
      },
      {
        value: 'airport:LCA',
        label: 'LCA · Larnaca',
        chip: 'LCA',
        detail: 'Larnaca, Cyprus',
        code: 'LCA',
      },
      {
        value: 'airport:ZRH',
        label: 'ZRH · Zürich',
        chip: 'ZRH',
        detail: 'Zürich, Switzerland',
      },
    ],
  },
]);
const ALL_DESTINATIONS = [
  'region:europe',
  'country:CY',
  'country:HR',
  'airport:MYP',
  'airport:EYP',
  'airport:LCA',
  'airport:ZRH',
];
const origins = catalog(['FRA', 'STR', 'BCN']);
const many = catalog(
  Array.from({ length: 120 }, (_, index) => ({
    value: `v${index}`,
    label: `Option ${String(index).padStart(3, '0')}`,
  })),
);

const key = (name) => ({ type: 'key', key: name });
const input = (text) => ({ type: 'input', text });

function run(source, state, ...actions) {
  for (const action of actions) ({ state } = step(source, state, action));
  return state;
}

function optionRows(source, state) {
  return view(source, state).rows.filter((row) => row.value !== undefined);
}

function optionValues(source, state) {
  return optionRows(source, state).map((row) => row.value);
}

function headings(source, state) {
  return view(source, state)
    .rows.filter((row) => row.value === undefined)
    .map((row) => row.heading);
}

function chipLabels(source, state) {
  return view(source, state).chips.map((chip) => chip.label);
}

function multi(selected = []) {
  return run(destinations, initial(destinations, { selected }), {
    type: 'focus',
  });
}

// The list: groups while the search is empty, a flat ranked list while typing.

test('an empty search lists every option under the headings of its groups', () => {
  const state = multi();

  assert.deepEqual(headings(destinations, state), [
    'Regions',
    'Countries',
    'Airports',
  ]);
  assert.deepEqual(optionValues(destinations, state), ALL_DESTINATIONS);
  assert.equal(view(destinations, state).empty, false);
});

test('a typed query lists the matches flat and names the kind of each', () => {
  const state = run(destinations, multi(), input('cyprus'));

  assert.deepEqual(headings(destinations, state), []);
  assert.deepEqual(
    optionRows(destinations, state).map(({ value, kind }) => [value, kind]),
    [
      ['country:CY', 'Country'],
      ['airport:LCA', 'Airport'],
    ],
  );
});

test('a query lists an exact code before a substring match', () => {
  // "El Alcaravan" (EYP) contains "lca" and comes first in catalog order.
  const state = run(destinations, multi(), input('lca'));

  assert.deepEqual(optionValues(destinations, state), [
    'airport:LCA',
    'airport:EYP',
  ]);
});

test('a query lists a word start before a match inside a word', () => {
  // "Yop" starts the word Yopal but sits in the middle of "Mayopa".
  const state = run(destinations, multi(), input('yop'));

  assert.deepEqual(optionValues(destinations, state), [
    'airport:EYP',
    'airport:MYP',
  ]);
});

test('a query ignores case and diacritics', () => {
  const state = run(destinations, multi(), input('ZURICH'));

  assert.deepEqual(optionValues(destinations, state), ['airport:ZRH']);
});

test('a query without a match leaves the list empty', () => {
  const state = run(destinations, multi(), input('no matching choice'));
  const shown = view(destinations, state);

  assert.deepEqual(optionValues(destinations, state), []);
  assert.equal(shown.empty, true);
  assert.equal(shown.total, 0);
});

// Multiple selection.

test('Enter on a selected option deselects it', () => {
  const state = run(
    destinations,
    multi(['airport:LCA']),
    input('lca'),
    key('Enter'),
  );

  assert.deepEqual(state.selected, []);
  assert.equal(state.text, '');
  assert.equal(state.open, true);
});

test('the selection keeps the order in which the values were chosen', () => {
  const state = run(
    destinations,
    multi(['airport:ZRH']),
    { type: 'pick', value: 'country:HR' },
    input('lca'),
    key('Enter'),
  );

  assert.deepEqual(state.selected, [
    'airport:ZRH',
    'country:HR',
    'airport:LCA',
  ]);
  assert.deepEqual(chipLabels(destinations, state), ['ZRH', 'Croatia', 'LCA']);
  // The chosen option stays the marked one.
  assert.equal(state.active, 'airport:LCA');
});

test('ArrowDown opens a closed list and marks the first option, not a heading', () => {
  const { state, consumed } = step(
    destinations,
    initial(destinations, {}),
    key('ArrowDown'),
  );

  assert.equal(consumed, true);
  assert.equal(state.open, true);
  assert.equal(state.active, 'region:europe');
});

test('ArrowUp moves up across a heading, and both arrows wrap around the list', () => {
  const last = run(destinations, multi(), {
    type: 'hover',
    value: 'airport:ZRH',
  });

  assert.equal(
    run(destinations, last, key('ArrowDown')).active,
    'region:europe',
  );
  assert.equal(
    run(
      destinations,
      multi(),
      { type: 'hover', value: 'country:HR' },
      key('ArrowUp'),
      key('ArrowUp'),
    ).active,
    'region:europe',
  );
  assert.equal(
    run(
      destinations,
      multi(),
      { type: 'hover', value: 'region:europe' },
      key('ArrowUp'),
    ).active,
    'airport:ZRH',
  );
});

test('Enter after arrow keys selects the marked option', () => {
  const state = run(
    destinations,
    initial(destinations, {}),
    key('ArrowDown'),
    key('ArrowDown'),
    key('Enter'),
  );

  assert.deepEqual(state.selected, ['country:CY']);
});

// Backspace removes chips one at a time.

test('Backspace in an empty search marks the last chip first and removes it next', () => {
  const chosen = multi(['country:HR', 'airport:LCA']);
  const first = step(destinations, chosen, key('Backspace'));

  assert.equal(first.consumed, true);
  assert.equal(markedChip(first.state), 'LCA');
  assert.deepEqual(first.state.selected, ['country:HR', 'airport:LCA']);
  assert.deepEqual(
    view(destinations, first.state).chips.map(({ label, marked }) => [
      label,
      Boolean(marked),
    ]),
    [
      ['Croatia', false],
      ['LCA', true],
    ],
  );

  const second = step(destinations, first.state, key('Backspace'));

  assert.equal(second.consumed, true);
  assert.deepEqual(second.state.selected, ['country:HR']);
  assert.equal(markedChip(second.state), 'Croatia');

  const third = run(
    destinations,
    second.state,
    key('Backspace'),
    key('Backspace'),
  );

  assert.deepEqual(third.selected, []);
});

test('typing after a marked chip keeps the chip', () => {
  const state = run(
    destinations,
    multi(['country:HR']),
    key('Backspace'),
    input('c'),
  );

  assert.equal(markedChip(state), undefined);
  assert.deepEqual(state.selected, ['country:HR']);
});

// The arrow keys walk the chips from an empty search.

function markedChip(state) {
  return view(destinations, state).chips.find((chip) => chip.marked)?.label;
}

const three = ['country:HR', 'airport:LCA', 'airport:ZRH'];

test('ArrowLeft in an empty search marks the last chip and walks left to the first', () => {
  const first = step(destinations, multi(three), key('ArrowLeft'));

  assert.equal(first.consumed, true);
  assert.equal(markedChip(first.state), 'ZRH');
  assert.equal(
    markedChip(run(destinations, first.state, key('ArrowLeft'))),
    'LCA',
  );
  const left = run(
    destinations,
    first.state,
    key('ArrowLeft'),
    key('ArrowLeft'),
    key('ArrowLeft'),
  );
  assert.equal(markedChip(left), 'Croatia');
  assert.deepEqual(left.selected, three);
});

test('ArrowRight walks the mark right and back into the search after the last chip', () => {
  const atFirst = run(
    destinations,
    multi(three),
    key('ArrowLeft'),
    key('ArrowLeft'),
    key('ArrowLeft'),
  );
  const right = step(destinations, atFirst, key('ArrowRight'));

  assert.equal(right.consumed, true);
  assert.equal(markedChip(right.state), 'LCA');
  const back = step(
    destinations,
    run(destinations, right.state, key('ArrowRight')),
    key('ArrowRight'),
  );
  assert.equal(back.consumed, true);
  assert.equal(markedChip(back.state), undefined);
  assert.deepEqual(back.state.selected, three);
});

for (const name of ['Backspace', 'Delete']) {
  test(`${name} removes the marked chip and marks its left neighbour`, () => {
    const atMiddle = run(
      destinations,
      multi(three),
      key('ArrowLeft'),
      key('ArrowLeft'),
    );
    const { state, consumed } = step(destinations, atMiddle, key(name));

    assert.equal(consumed, true);
    assert.deepEqual(state.selected, ['country:HR', 'airport:ZRH']);
    assert.equal(markedChip(state), 'Croatia');
  });

  test(`${name} on the first chip marks its right neighbour, on the only chip none`, () => {
    const atFirst = run(
      destinations,
      multi(three),
      key('ArrowLeft'),
      key('ArrowLeft'),
      key('ArrowLeft'),
    );
    const removed = run(destinations, atFirst, key(name));

    assert.deepEqual(removed.selected, ['airport:LCA', 'airport:ZRH']);
    assert.equal(markedChip(removed), 'LCA');

    const only = run(destinations, multi(['country:HR']), key('ArrowLeft'));
    const empty = step(destinations, only, key(name));
    assert.equal(empty.consumed, true);
    assert.deepEqual(empty.state.selected, []);
    assert.equal(markedChip(empty.state), undefined);
  });
}

test('a marked chip leaves no option active, and Enter changes no selection', () => {
  const picked = run(
    destinations,
    multi(['country:HR']),
    { type: 'pick', value: 'airport:LCA' },
    { type: 'pick', value: 'airport:ZRH' },
  );
  for (const marking of [
    [key('ArrowLeft'), key('ArrowLeft')],
    [key('Backspace')],
  ]) {
    const marked = run(destinations, picked, ...marking);
    assert.equal(view(destinations, marked).activeId, null);

    const entered = step(destinations, marked, key('Enter'));
    assert.deepEqual(entered.state.selected, three);
  }
});

test('a removed and a marked chip are announced, and nothing without one', () => {
  const atMiddle = run(
    destinations,
    multi(three),
    key('ArrowLeft'),
    key('ArrowLeft'),
  );
  assert.equal(view(destinations, multi(three)).announcement, '');
  const removed = run(destinations, atMiddle, key('Backspace'));
  assert.equal(
    view(destinations, removed).announcement,
    'LCA removed, Croatia marked, Backspace or Delete removes it',
  );

  const only = run(
    destinations,
    multi(['country:HR']),
    key('ArrowLeft'),
    key('Delete'),
  );
  assert.equal(view(destinations, only).announcement, 'Croatia removed');

  const walked = run(destinations, removed, key('ArrowRight'));
  assert.equal(
    view(destinations, walked).announcement,
    'ZRH marked, Backspace or Delete removes it',
  );
});

// Escape, Tab and leaving the field.

test('Tab and leaving the field close the list and unmark the chip without consuming the event', () => {
  const marked = run(destinations, multi(['country:HR']), key('Backspace'));

  for (const action of [key('Tab'), { type: 'blur' }]) {
    const { state, consumed } = step(destinations, marked, action);

    assert.equal(consumed, false);
    assert.equal(state.open, false);
    assert.equal(markedChip(state), undefined);
    assert.deepEqual(state.selected, ['country:HR']);
  }
});

// The chips.

test('removing a chip by its × drops only its value and announces it', () => {
  const state = run(
    destinations,
    multi(['country:HR', 'airport:LCA', 'airport:ZRH']),
    { type: 'remove', value: 'airport:LCA' },
  );

  assert.deepEqual(state.selected, ['country:HR', 'airport:ZRH']);
  assert.equal(view(destinations, state).announcement, 'LCA removed');
});

test('a chip shows the chip label of its option and an unknown value as is', () => {
  const state = multi(['region:europe', 'airport:LCA', 'airport:XXX']);

  assert.deepEqual(chipLabels(destinations, state), [
    'Europe and neighbouring countries',
    'LCA',
    'airport:XXX',
  ]);
});

// The binding from outside.

test('set replaces the selection from outside and leaves the search alone', () => {
  const typed = run(destinations, multi(['country:HR']), input('cy'));
  const state = run(destinations, typed, {
    type: 'set',
    value: ['airport:LCA', 'region:europe'],
  });

  assert.deepEqual(state.selected, ['airport:LCA', 'region:europe']);
  assert.equal(state.text, 'cy');
  assert.equal(state.open, true);
});

// The growing window of rows.

function manyOpen() {
  return run(many, initial(many, {}), { type: 'focus' });
}

test('ArrowDown at the last shown option shows 50 more', () => {
  const atEnd = run(many, manyOpen(), { type: 'hover', value: 'v49' });
  const { state } = step(many, atEnd, key('ArrowDown'));

  assert.equal(state.active, 'v50');
  assert.equal(optionValues(many, state).length, 100);
});

test('ArrowUp from the first option wraps to the last and shows it', () => {
  // Wrapping upwards shows all rows like End.
  const state = run(
    many,
    manyOpen(),
    { type: 'hover', value: 'v0' },
    key('ArrowUp'),
  );

  assert.equal(state.active, 'v119');
  assert.ok(optionValues(many, state).includes('v119'));
});

// The browser tests show the window of 50 options growing by scrolling and
// by End.
test('typing starts a new window of 50 options', () => {
  const state = run(many, manyOpen(), { type: 'more' }, input('option'));

  assert.equal(optionValues(many, state).length, 50);
  assert.equal(view(many, state).total, 120);
});

// Single selection for the price matrix.

function single(selected = 'FRA') {
  return run(
    origins,
    initial(origins, { single: true, selected: [selected] }),
    {
      type: 'focus',
    },
  );
}

test('a single picker shows the label of its value as text and offers no clear', () => {
  const state = initial(origins, { single: true, selected: ['STR'] });

  assert.equal(view(origins, state).text, 'STR');
  assert.deepEqual(view(origins, state).chips, []);
  const typed = run(origins, state, input('s'));
  assert.equal(view(origins, typed).clearable, false);
});

test('Enter in a single picker selects the match, shows its label and closes', () => {
  const typed = run(origins, single(), input('bcn'));
  const { state, consumed } = step(origins, typed, key('Enter'));

  assert.equal(consumed, true);
  assert.deepEqual(state.selected, ['BCN']);
  assert.equal(state.text, 'BCN');
  assert.equal(state.open, false);
});

test('leaving a single picker restores the label of its value and closes', () => {
  const typed = run(origins, single(), input('bc'));

  for (const [action, taken] of [
    [key('Escape'), true],
    [key('Tab'), false],
    [{ type: 'blur' }, false],
  ]) {
    const { state, consumed } = step(origins, typed, action);

    assert.equal(consumed, taken);
    assert.deepEqual(state.selected, ['FRA']);
    assert.equal(state.text, 'FRA');
    assert.equal(state.open, false);
  }
});

test('set on a single picker replaces the value and its text', () => {
  const state = run(
    origins,
    initial(origins, { single: true, selected: ['FRA'] }),
    {
      type: 'set',
      value: 'STR',
    },
  );

  assert.deepEqual(state.selected, ['STR']);
  assert.equal(view(origins, state).text, 'STR');
});

test('any key but Shift unmarks the chip, so the next Backspace only marks', () => {
  const marked = run(
    destinations,
    multi(['country:HR', 'airport:LCA']),
    key('Backspace'),
  );

  for (const name of ['Home', 'End']) {
    const { state } = step(destinations, marked, key(name));
    assert.equal(markedChip(state), undefined);
    const next = step(destinations, state, key('Backspace'));
    assert.equal(markedChip(next.state), 'LCA');
    assert.deepEqual(next.state.selected, ['country:HR', 'airport:LCA']);
  }
  assert.equal(markedChip(run(destinations, marked, key('Shift'))), 'LCA');
});

// Keys the picker leaves to the input or the page.

for (const [scenario, source, state, keys] of [
  [
    'with search text',
    destinations,
    run(destinations, multi(three), input('cy')),
    ['Backspace', 'ArrowLeft', 'ArrowRight', 'Home', 'End'],
  ],
  [
    'without a marked chip',
    destinations,
    multi(three),
    ['ArrowRight', 'Delete'],
  ],
  [
    'with a closed list',
    destinations,
    initial(destinations, { selected: three }),
    ['Home', 'End', 'Escape'],
  ],
  [
    'in an emptied single picker',
    origins,
    run(origins, single(), input('')),
    ['ArrowLeft', 'Backspace'],
  ],
]) {
  test(`${scenario} the browser keeps ${keys.join(', ')}`, () => {
    for (const name of keys) {
      const next = step(source, state, key(name));

      assert.equal(next.consumed, false, name);
      assert.deepEqual(next.state, state, name);
    }
  });
}
