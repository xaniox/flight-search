const phases = {
  'Discovering flights': 'Flüge werden gesucht',
  'Pricing destinations': 'Ziele werden geprüft',
  'Confirming options': 'Flugoptionen werden bestätigt',
  'Confirming candidates': 'Flugoptionen werden bestätigt',
  Preparing: 'Suche wird vorbereitet',
  'One-way search': 'Flüge werden gesucht',
};

export async function json(
  url,
  options,
  fallback = 'Die lokale Suche konnte nicht geladen werden.',
) {
  let response;
  try {
    response = await fetch(url, { cache: 'no-store', ...options });
  } catch (error) {
    // A network error, for example a stopped server; an abort stays one.
    if (error.name === 'AbortError') throw error;
    throw new Error(fallback, { cause: error });
  }
  // A body need not be JSON, for example an HTML error page.
  const data = await response.json().catch(() => null);
  if (response.ok) {
    if (data === null) throw new Error(fallback);
    return data;
  }
  throw Object.assign(new Error(data?.error || fallback), {
    status: response.status,
  });
}

function postFields(url, fields, signal, fallback) {
  return json(
    url,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(fields),
      signal,
    },
    fallback,
  );
}

export function estimateSearch(fields, signal) {
  return postFields(
    '/api/estimate',
    fields,
    signal,
    'Die Anzahl der Anfragen konnte nicht geschätzt werden.',
  );
}

export async function startSearch(fields) {
  const { id } = await postFields('/api/searches', fields);
  return `/api/searches/${encodeURIComponent(id)}`;
}

// The pause between two polls of a search, for the search and its deep
// searches alike.
export const POLL_INTERVAL_MS = 350;

// Fetches the state at `url` until `onState` returns false for one, and
// returns that state. A failed poll throws once `failedPollsUntilError` polls
// in a row failed; before that the next poll follows. `stamp`, if given, is
// called right before each poll, and its value comes to `onState` with the
// state that poll answered.
export async function pollWhile(
  url,
  onState,
  { signal, failedPollsUntilError = 1, stamp } = {},
) {
  let failures = 0;
  for (;;) {
    let state;
    const sent = stamp?.();
    try {
      state = await json(url, { signal });
      failures = 0;
    } catch (error) {
      failures += 1;
      if (signal?.aborted || failures >= failedPollsUntilError) throw error;
    }
    if (state && !onState(state, sent)) return state;
    await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
    signal?.throwIfAborted();
  }
}

// Polls the search until it stops running and reports each running state
// with its phase in German.
export async function pollSearch(url, onProgress, signal) {
  const state = await pollWhile(
    url,
    (current) => {
      if (current.status !== 'running') return false;
      onProgress({ ...current, phase: phases[current.phase] || current.phase });
      return true;
    },
    { signal },
  );
  if (state.status === 'error') throw new Error(state.error);
  return state;
}

export function cancelSearch(url) {
  return json(
    `${url}/cancel`,
    { method: 'POST' },
    'Die laufende Suche konnte nicht abgebrochen werden.',
  );
}

function deepSearchUrl(url, cityKey) {
  return `${url}/cities/${encodeURIComponent(cityKey)}/deep-search`;
}

// The ways to search a city again, each with its estimated requests; with a
// date pair only the check of that pair.
export function deepSearchChoices(url, cityKey, pair = null) {
  const query = pair
    ? `?${new URLSearchParams({ kind: 'pair', ...pair })}`
    : '';
  return json(
    `${deepSearchUrl(url, cityKey)}${query}`,
    {},
    'Die Nachsuche konnte nicht geschätzt werden.',
  );
}

export function startDeepSearch(url, cityKey, fields) {
  return postFields(
    deepSearchUrl(url, cityKey),
    fields,
    undefined,
    'Die Nachsuche konnte nicht gestartet werden.',
  );
}

export function cancelDeepSearch(url, cityKey) {
  return json(
    `${deepSearchUrl(url, cityKey)}/cancel`,
    { method: 'POST' },
    'Die Nachsuche konnte nicht abgebrochen werden.',
  );
}
