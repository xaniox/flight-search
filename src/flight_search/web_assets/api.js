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
  const response = await fetch(url, { cache: 'no-store', ...options });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || fallback);
  return data;
}

export async function startSearch(fields) {
  const { id } = await json('/api/searches', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(fields),
  });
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
