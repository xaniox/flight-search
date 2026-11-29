const phases = {
  'Discovering flights': 'Flüge werden gesucht',
  'Pricing destinations': 'Ziele werden geprüft',
  'Confirming options': 'Flugoptionen werden bestätigt',
  'Confirming candidates': 'Flugoptionen werden bestätigt',
  Preparing: 'Suche wird vorbereitet',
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
  throw new Error(data?.error || fallback);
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

// Polls the search until it stops running and reports each running state
// with its phase in German.
export async function pollSearch(url, onProgress) {
  let state = await json(url);
  while (state.status === 'running') {
    onProgress({ ...state, phase: phases[state.phase] || state.phase });
    await new Promise((resolve) => setTimeout(resolve, 350));
    state = await json(url);
  }
  if (state.status === 'error') throw new Error(state.error);
  return state;
}

export function loadMore(url, cityKey) {
  return json(
    `${url}/cities/${encodeURIComponent(cityKey)}/more`,
    { method: 'POST' },
    'Weitere Paare konnten nicht geladen werden.',
  );
}
