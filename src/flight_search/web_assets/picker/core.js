// The search of the picker, without the DOM: the normalisation of the search
// words and the ranking of the matches.

// Lower case without diacritics, so that "zurich" finds "Zürich".
function normalized(value) {
  return value
    .toLocaleLowerCase('en')
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '');
}

// The search keywords of a text, normalised once (design note §5.2).
export function searchable(text) {
  const keywords = normalized(text);
  return { keywords, words: keywords.split(/[^\p{L}\p{N}]+/u) };
}

// A whole word that equals the query (an airport code such as LCA) ranks
// first, then a caption that starts with it, then a word that starts with
// it, then any other substring; rows of equal rank keep their order.
function rank({ keywords, words }, query) {
  if (!query) return 0;
  if (words.includes(query)) return 0;
  if (keywords.startsWith(query)) return 1;
  if (words.some((word) => word.startsWith(query))) return 2;
  return 3;
}

// The items whose keywords contain the typed text, best match first.
// `entries` are [item, searchable(…)] pairs, for example the entries of a Map.
export function search(entries, text) {
  const query = normalized(text.trim());
  return [...entries]
    .filter(([, { keywords }]) => keywords.includes(query))
    .map(([item, field]) => [item, rank(field, query)])
    .sort(([, a], [, b]) => a - b)
    .map(([item]) => item);
}
