// The texts and levels of the menu from `GET /api/status`: the paid
// providers with their balance, the read-only settings and the dot on the
// menu button (docs/architecture.md, Status). Pure, so `node --test` checks it.

import { durationText } from './format.js';

export function cacheText({ cache_enabled, cache_ttl_seconds }) {
  return cache_enabled
    ? `On · prices kept ${durationText(cache_ttl_seconds)}`
    : 'Off';
}

export function configFileText({ config_file }) {
  return config_file ?? 'No config file';
}

// 'off' for a provider that is not asked, 'error' without its balance,
// 'warning' when one search may need more than it has left, else 'ok'.
export function providerLevel(provider) {
  if (provider.state !== 'on') return 'off';
  if (provider.balance_error) return 'error';
  if (provider.balance < provider.max_requests) return 'warning';
  return 'ok';
}

// The level of the dot on the menu button: the worst of the active
// providers, null when none warns.
export function worstLevel(providers) {
  const levels = providers.map(providerLevel);
  if (levels.includes('error')) return 'error';
  if (levels.includes('warning')) return 'warning';
  return null;
}

const OFF_NOTES = {
  no_key: 'No API key',
  switched_off: 'Off in config',
  no_requests: 'Off at a limit of 0 requests',
  no_cache: 'Off without the cache',
};

// The balance, the limit and a note of one provider; null where a line is
// not shown.
export function providerLines(provider) {
  const level = providerLevel(provider);
  if (level === 'off')
    return {
      balance: null,
      limit: null,
      note: OFF_NOTES[provider.off_reason] ?? 'Off',
    };
  const limit = `Up to ${provider.max_requests} per search`;
  if (level === 'error')
    return {
      balance: 'Balance unavailable',
      limit,
      note:
        provider.balance_error === 'key_rejected'
          ? 'Key rejected by the provider'
          : null,
    };
  return {
    balance: `${provider.balance} credits left`,
    limit,
    note:
      level === 'warning'
        ? `Only ${provider.balance} left, fewer than the ${provider.max_requests} one search may use`
        : null,
  };
}

// The hint of a section without any key: where the keys go.
export function noKeyHint(providers) {
  if (!providers.length || providers.some((p) => p.off_reason !== 'no_key'))
    return null;
  const keys = providers.map((p) => `[${p.name}] api_key`).join(' or ');
  return `Off · set ${keys} in the config file`;
}
