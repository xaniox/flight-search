import assert from 'node:assert/strict';
import test from 'node:test';
import {
  cacheText,
  configFileText,
  noKeyHint,
  providerLevel,
  providerLines,
  worstLevel,
} from '../../src/flight_search/web_assets/menu-status.js';

// The request status of the menu from `GET /api/status`: the level of each
// paid provider, the worst level for the dot on the menu button, and the
// texts of the menu's sections.

const provider = (changes = {}) => ({
  name: 'serpapi',
  label: 'SerpApi',
  state: 'on',
  off_reason: null,
  max_requests: 10,
  balance: 238,
  balance_error: null,
  checked_at: '2026-12-13T11:04:00+00:00',
  ...changes,
});

const off = (reason) =>
  provider({
    state: 'off',
    off_reason: reason,
    balance: null,
    checked_at: null,
  });

test('the cache reads as on with its lifetime, or off', () => {
  assert.equal(
    cacheText({ cache_enabled: true, cache_ttl_seconds: 30 * 24 * 3600 }),
    'On · prices kept 30 days',
  );
  assert.equal(
    cacheText({ cache_enabled: false, cache_ttl_seconds: null }),
    'Off',
  );
});

test('the config file reads as its path, or as no config file', () => {
  assert.equal(
    configFileText({ config_file: '~/.config/flight-search/config.toml' }),
    '~/.config/flight-search/config.toml',
  );
  assert.equal(configFileText({ config_file: null }), 'No config file');
});

test('an active provider warns below the requests one search may use', () => {
  assert.equal(providerLevel(provider({ balance: 238 })), 'ok');
  assert.equal(providerLevel(provider({ balance: 10 })), 'ok');
  assert.equal(providerLevel(provider({ balance: 9 })), 'warning');
  assert.equal(providerLevel(provider({ balance: 0 })), 'warning');
});

test('an active provider without its balance is an error', () => {
  for (const error of ['key_rejected', 'unavailable']) {
    assert.equal(
      providerLevel(provider({ balance: null, balance_error: error })),
      'error',
    );
  }
});

test('a provider that will not be asked is off, whatever its balance', () => {
  for (const reason of ['no_key', 'switched_off', 'no_cache']) {
    assert.equal(providerLevel(off(reason)), 'off');
  }
  assert.equal(
    providerLevel({ ...off('switched_off'), balance: 1, balance_error: null }),
    'off',
  );
  assert.equal(
    providerLevel({ ...off('no_cache'), balance_error: 'key_rejected' }),
    'off',
  );
});

test('the dot shows the worst level of the active providers', () => {
  const ok = provider();
  const warning = provider({ name: 'searchapi', balance: 6 });
  const error = provider({ balance: null, balance_error: 'unavailable' });

  assert.equal(worstLevel([ok, ok]), null);
  assert.equal(worstLevel([ok, warning]), 'warning');
  assert.equal(worstLevel([error, warning]), 'error');
  assert.equal(worstLevel([warning, error]), 'error');
  assert.equal(worstLevel([off('no_key'), off('no_key')]), null);
  assert.equal(worstLevel([]), null);
  // An inactive provider raises none, whatever its balance.
  assert.equal(worstLevel([ok, { ...off('switched_off'), balance: 1 }]), null);
  assert.equal(
    worstLevel([{ ...off('no_cache'), balance_error: 'key_rejected' }, ok]),
    null,
  );
});

test('an active provider shows its balance and its limit per search', () => {
  assert.deepEqual(
    providerLines(provider({ balance: 238, max_requests: 10 })),
    {
      balance: '238 credits left',
      limit: 'Up to 10 per search',
      note: null,
    },
  );
});

test('a low balance names how far it falls short of one search', () => {
  assert.deepEqual(providerLines(provider({ balance: 6, max_requests: 10 })), {
    balance: '6 credits left',
    limit: 'Up to 10 per search',
    note: 'Only 6 left, fewer than the 10 one search may use',
  });
});

test('a missing balance is unavailable, and a rejected key says so', () => {
  const rejected = providerLines(
    provider({ balance: null, balance_error: 'key_rejected' }),
  );
  const unavailable = providerLines(
    provider({ balance: null, balance_error: 'unavailable' }),
  );

  assert.equal(rejected.balance, 'Balance unavailable');
  assert.equal(rejected.limit, 'Up to 10 per search');
  assert.match(rejected.note, /^Key rejected\b/);
  assert.equal(unavailable.balance, 'Balance unavailable');
  assert.equal(unavailable.limit, 'Up to 10 per search');
  assert.doesNotMatch(unavailable.note ?? '', /Key rejected/);
});

test('an inactive provider shows its reason and no limit', () => {
  const reasons = {
    no_key: 'No API key',
    switched_off: 'Off in config',
    no_requests: 'Off at a limit of 0 requests',
    no_cache: 'Off without the cache',
  };
  for (const [reason, note] of Object.entries(reasons)) {
    assert.deepEqual(providerLines(off(reason)), {
      balance: null,
      limit: null,
      note,
    });
  }
});

test('without any key the section is off and names the config keys', () => {
  const hint = noKeyHint([
    off('no_key'),
    { ...off('no_key'), name: 'searchapi' },
  ]);

  assert.match(hint, /^Off\b/);
  assert.match(hint, /\[serpapi\]/);
  assert.match(hint, /\[searchapi\]/);
  assert.match(hint, /\bapi_key\b/);
});

test('a single key, even switched off, leaves no hint about keys', () => {
  assert.equal(noKeyHint([provider(), off('no_key')]), null);
  assert.equal(noKeyHint([off('switched_off'), off('no_key')]), null);
  assert.equal(noKeyHint([off('no_cache'), off('no_cache')]), null);
});
