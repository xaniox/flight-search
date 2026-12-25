export async function json(
  url,
  options,
  fallback = 'The local search could not be loaded.',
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
  // An answer to invalid input names the form field it concerns, if any.
  throw Object.assign(new Error(data?.error || fallback), {
    status: response.status,
    field: data?.field ?? null,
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
    'The number of requests could not be estimated.',
  );
}

export async function startSearch(fields) {
  const { id } = await postFields('/api/searches', fields);
  return `/api/searches/${encodeURIComponent(id)}`;
}

// The pause between two polls of a search, for the search and its deep
// searches alike.
const POLL_INTERVAL_MS = 350;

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
// with the phase the server names.
export async function pollSearch(url, onProgress, signal) {
  const state = await pollWhile(
    url,
    (current) => {
      if (current.status !== 'running') return false;
      onProgress(current);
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
    'The running search could not be cancelled.',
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
    'The deep search could not be estimated.',
  );
}

export function startDeepSearch(url, cityKey, fields) {
  return postFields(
    deepSearchUrl(url, cityKey),
    fields,
    undefined,
    'The deep search could not be started.',
  );
}

export function cancelDeepSearch(url, cityKey) {
  return json(
    `${deepSearchUrl(url, cityKey)}/cancel`,
    { method: 'POST' },
    'The deep search could not be cancelled.',
  );
}

const refreshUrl = (url) => `${url}/refresh`;

// `target` names what is refreshed: `{ city }` for the scope `city`, for
// `card` also the `ids` of the card, which alone tell the server its city,
// and nothing for `all`.
function refreshFields(scope, { city, ids } = {}) {
  if (scope === 'all') return { scope };
  return scope === 'city' ? { scope, city } : { scope, ids };
}

export function refreshRequests(url, scope, target) {
  const { ids, ...fields } = refreshFields(scope, target);
  if (ids?.length === 2) [fields.outbound, fields.return] = ids;
  else if (ids) [fields.id] = ids;
  return json(
    `${refreshUrl(url)}?${new URLSearchParams(fields)}`,
    {},
    'The refresh could not be estimated.',
  );
}

export function startRefresh(url, scope, target) {
  return postFields(
    refreshUrl(url),
    refreshFields(scope, target),
    undefined,
    'The refresh could not be started.',
  );
}

export function cancelRefresh(url, job) {
  return json(
    `${url}/refreshes/${encodeURIComponent(job)}/cancel`,
    { method: 'POST' },
    'The refresh could not be cancelled.',
  );
}

function marketCompareUrl(url) {
  return `${url}/market-comparison`;
}

function comparisonFields(fields) {
  return Object.fromEntries(
    Object.entries(fields).filter(([, value]) => value != null),
  );
}

export function marketCompareEstimate(url, fields) {
  return json(
    `${marketCompareUrl(url)}?${new URLSearchParams(comparisonFields(fields))}`,
    {},
    'The market comparison could not be estimated.',
  );
}

export function startMarketCompare(url, fields) {
  return postFields(
    marketCompareUrl(url),
    comparisonFields(fields),
    undefined,
    'The market comparison could not be started.',
  );
}

export function cancelMarketCompare(url) {
  return json(
    `${marketCompareUrl(url)}/cancel`,
    { method: 'POST' },
    'The market comparison could not be cancelled.',
  );
}
