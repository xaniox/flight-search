// The state of the picker combobox, without the DOM and without Vue
// (ADR 0011): the catalog of options with their search words, the search
// and its ranking, the transitions of the state and the view of a state.
//
// option = string | { value, label = value, chip = label, detail?, code? }
// group  = { heading, kind = heading, options: option[] }

// The window of rows grows by this many; End shows all of them.
const WINDOW = 50;

// Lower case without diacritics, so that "zurich" finds "Zürich".
function normalized(value) {
  return value
    .toLocaleLowerCase('en')
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '');
}

function entry(option, group, index) {
  const {
    value,
    label = value,
    chip = label,
    detail,
    code,
  } = typeof option === 'string' ? { value: option } : option;
  // The search keywords, normalised once, not on every keystroke.
  const keywords = normalized([label, code, detail].filter(Boolean).join(' '));
  return {
    value,
    label,
    chip,
    detail,
    kind: group.kind ?? group.heading,
    group,
    index,
    keywords,
    words: keywords.split(/[^\p{L}\p{N}]+/u),
  };
}

// The options or groups as a catalog; null stands for no options yet.
export function catalog(options) {
  const list = options ?? [];
  const groups = list.some((item) => Array.isArray(item?.options))
    ? list
    : [{ options: list }];
  const entries = [];
  for (const group of groups)
    for (const option of group.options)
      entries.push(entry(option, group, entries.length));
  return {
    groups,
    entries,
    byValue: new Map(entries.map((item) => [item.value, item])),
    // The headings show only when there is more than one group.
    grouped: groups.length > 1,
    // The last search and its result, so arrow keys do not rank again.
    last: { query: null, matches: [] },
  };
}

// A whole word that equals the query (an airport code such as LCA) ranks
// first, then a caption that starts with it, then a word that starts with
// it, then any other substring; rows of equal rank keep their order.
function rank({ keywords, words }, query) {
  if (words.includes(query)) return 0;
  if (keywords.startsWith(query)) return 1;
  if (words.some((word) => word.startsWith(query))) return 2;
  return 3;
}

function queryOf(state) {
  return state.typed ? normalized(state.text.trim()) : '';
}

// The options in the order of the list: all of them while the search is
// empty, else the matches, best first.
function matches(source, query) {
  if (!query) return source.entries;
  if (source.last.query === query) return source.last.matches;
  const found = source.entries
    .filter(({ keywords }) => keywords.includes(query))
    .map((item) => [item, rank(item, query)])
    .sort(([, a], [, b]) => a - b)
    .map(([item]) => item);
  source.last = { query, matches: found };
  return found;
}

function listOf(source, state) {
  return matches(source, queryOf(state));
}

const labelOf = (source, value) => source.byValue.get(value)?.label ?? value;
const chipOf = (source, value) => source.byValue.get(value)?.chip ?? value;

export function initial(source, { single = false, selected = [] } = {}) {
  return {
    single,
    selected: [...selected],
    text: single && selected.length ? labelOf(source, selected[0]) : '',
    typed: false,
    open: false,
    active: null,
    marked: null,
    // The chip a key or its × just removed, for one announcement.
    removed: null,
    limit: WINDOW,
  };
}

// The text a closed single picker shows: the label of its value.
function settled(source, state) {
  return state.single
    ? {
        ...state,
        text: state.selected.length ? labelOf(source, state.selected[0]) : '',
        typed: false,
      }
    : state;
}

// The search text emptied; the list and the selection stay.
function cleared(state) {
  return { ...state, text: '', typed: false, active: null, limit: WINDOW };
}

function closed(source, state) {
  return settled(source, {
    ...state,
    open: false,
    active: null,
    marked: null,
    limit: WINDOW,
  });
}

function choose(source, state, value) {
  if (state.single)
    return closed(source, { ...state, selected: [value], typed: false });
  const selected = state.selected.includes(value)
    ? state.selected.filter((item) => item !== value)
    : [...state.selected, value];
  // The emptied search lists all options again; the window grows to the
  // chosen one, so it stays in view and marked.
  const at = source.entries.findIndex((item) => item.value === value);
  const limit = Math.max(WINDOW, Math.ceil((at + 1) / WINDOW) * WINDOW);
  return {
    ...state,
    selected,
    text: '',
    typed: false,
    open: true,
    active: value,
    marked: null,
    limit,
  };
}

function move(source, state, key) {
  const list = listOf(source, state);
  const opened = { ...state, open: true, marked: null };
  if (!list.length) return { ...opened, active: null };
  const at = list.findIndex(({ value }) => value === state.active);
  if (key === 'ArrowDown') {
    const next = at + 1 < list.length ? at + 1 : 0;
    const limit =
      next >= state.limit
        ? Math.max(state.limit + WINDOW, next + 1)
        : state.limit;
    return { ...opened, active: list[next].value, limit };
  }
  // Wrapping upwards shows all rows like End.
  if (at <= 0)
    return {
      ...opened,
      active: list[list.length - 1].value,
      limit: Math.max(state.limit, list.length),
    };
  return { ...opened, active: list[at - 1].value };
}

// The marked chip removed; the mark moves to its left neighbour, else to
// its right one, else away.
function removeMarked(state) {
  const at = state.marked;
  const selected = state.selected.filter((_, index) => index !== at);
  return {
    ...state,
    selected,
    marked: selected.length ? Math.max(at - 1, 0) : null,
    removed: state.selected[at],
  };
}

// A marked chip leaves no option active, so Enter cannot change the
// selection behind the chip the screen reader names.
const markChip = (state, marked) => ({ ...state, marked, active: null });

// The keys that keep the mark on a chip.
const CHIP_KEYS = new Set([
  'ArrowLeft',
  'ArrowRight',
  'Backspace',
  'Delete',
  'Shift',
]);

// With search text the arrow keys and Backspace act on the text.
const chipsReachable = (state) =>
  !state.single && !state.text && state.selected.length > 0;

function onKey(source, current, key) {
  // Any key but the chip keys unmarks the chip.
  const state =
    current.marked !== null && !CHIP_KEYS.has(key)
      ? { ...current, marked: null }
      : current;
  const done = (next) => ({ state: next, consumed: true });
  const pass = (next = state) => ({ state: next, consumed: false });
  const query = queryOf(state);
  switch (key) {
    case 'ArrowDown':
    case 'ArrowUp':
      return done(move(source, state, key));
    case 'Home':
    case 'End': {
      // End renders every row once (about 170 ms for some 4,000 destinations in
      // Chromium), accepted for a rarely used key instead of virtualisation.
      const list = listOf(source, state);
      if (!state.open || query || !list.length) return pass();
      if (key === 'Home') return done({ ...state, active: list[0].value });
      return done({
        ...state,
        active: list[list.length - 1].value,
        limit: Math.max(state.limit, list.length),
      });
    }
    case 'Enter':
      if (!state.open) return pass();
      if (state.active === null) return done(state);
      return done(choose(source, state, state.active));
    case 'Escape':
      if (!state.single && state.text) return done(cleared(state));
      if (!state.open && !state.typed) return pass();
      return done(closed(source, state));
    case 'Backspace':
    case 'Delete':
      if (state.marked !== null) return done(removeMarked(state));
      // Backspace marks the last chip first.
      if (key === 'Delete' || !chipsReachable(state)) return pass();
      return done(markChip(state, state.selected.length - 1));
    case 'ArrowLeft':
      if (!chipsReachable(state)) return pass();
      return done(
        markChip(
          state,
          state.marked === null
            ? state.selected.length - 1
            : Math.max(state.marked - 1, 0),
        ),
      );
    case 'ArrowRight':
      if (state.marked === null) return pass();
      // Right of the last chip lies the search again.
      return done({
        ...state,
        marked:
          state.marked + 1 < state.selected.length ? state.marked + 1 : null,
      });
    case 'Tab':
      return pass(closed(source, state));
    default:
      return pass();
  }
}

// One transition: `consumed` asks the shell to prevent the default action.
// A removed chip is announced for this one step only.
export function step(source, current, action) {
  const state =
    current.removed == null ? current : { ...current, removed: null };
  const plain = (next) => ({ state: next, consumed: false });
  switch (action.type) {
    case 'focus':
      return plain({ ...state, open: true });
    case 'input': {
      const next = {
        ...state,
        text: action.text,
        typed: state.single || action.text !== '',
        open: true,
        marked: null,
        limit: WINDOW,
      };
      const first = action.text.trim() ? listOf(source, next)[0] : null;
      return plain({ ...next, active: first?.value ?? null });
    }
    case 'key':
      return onKey(source, state, action.key);
    case 'pick':
      return plain(choose(source, state, action.value));
    case 'hover':
      return plain({ ...state, active: action.value });
    case 'remove':
      return plain({
        ...state,
        selected: state.selected.filter((value) => value !== action.value),
        marked: null,
        removed: action.value,
      });
    case 'clear':
      return plain(state.single ? state : cleared(state));
    case 'more':
      return plain({ ...state, limit: state.limit + WINDOW });
    case 'blur':
      return plain(closed(source, state));
    case 'set': {
      const value = action.value;
      const selected = Array.isArray(value)
        ? [...value]
        : value == null || value === ''
          ? []
          : [value];
      const next = { ...state, selected, marked: null };
      return plain(state.typed ? next : settled(source, next));
    }
    default:
      return plain(state);
  }
}

// The text split into the pieces before, inside and after the first match
// of the normalised query, so a template can mark the match without HTML.
function pieces(text, query) {
  if (!text || !query) return [{ text: text ?? '', mark: false }];
  const chars = [...text];
  const starts = [];
  let folded = '';
  for (const char of chars) {
    starts.push(folded.length);
    folded += normalized(char);
  }
  const at = folded.indexOf(query);
  if (at < 0) return [{ text, mark: false }];
  const charAt = (position) => {
    let index = 0;
    while (index + 1 < starts.length && starts[index + 1] <= position)
      index += 1;
    return index;
  };
  const first = charAt(at);
  const last = charAt(at + query.length - 1) + 1;
  return [
    { text: chars.slice(0, first).join(''), mark: false },
    { text: chars.slice(first, last).join(''), mark: true },
    { text: chars.slice(last).join(''), mark: false },
  ].filter((piece) => piece.text);
}

// What the shell renders: the rows of the window, headings only while the
// search is empty, the chips, the text and whether the search × shows.
export function view(source, state) {
  const query = queryOf(state);
  const list = listOf(source, state);
  const shown = list.slice(0, state.limit);
  const selected = new Set(state.selected);
  const rows = [];
  let group = null;
  let activeId = null;
  for (const item of shown) {
    if (!query && source.grouped && item.group !== group) {
      group = item.group;
      rows.push({ heading: group.heading });
    }
    if (item.value === state.active) activeId = item.index;
    rows.push({
      value: item.value,
      label: item.label,
      detail: item.detail,
      kind: item.kind,
      id: item.index,
      selected: selected.has(item.value),
      active: item.value === state.active,
      labelPieces: pieces(item.label, query),
      detailPieces: item.detail ? pieces(item.detail, query) : [],
    });
  }
  const marked =
    state.marked === null ? null : chipOf(source, state.selected[state.marked]);
  const removed = state.removed == null ? null : chipOf(source, state.removed);
  return {
    rows,
    activeId,
    total: list.length,
    more: shown.length < list.length,
    empty: !list.length,
    searching: Boolean(query),
    chips: state.single
      ? []
      : state.selected.map((value, index) => ({
          value,
          label: chipOf(source, value),
          marked: index === state.marked,
        })),
    // What a screen reader hears of the removed and the marked chip, else
    // nothing.
    announcement: [
      removed && `${removed} removed`,
      marked && `${marked} marked, Backspace or Delete removes it`,
    ]
      .filter(Boolean)
      .join(', '),
    text: state.text,
    clearable: !state.single && state.text !== '',
  };
}
