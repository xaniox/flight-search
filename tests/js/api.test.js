import assert from 'node:assert/strict';
import test from 'node:test';
import { json } from '../../src/flight_search/web_assets/api.js';

// An answer of the local server that says nothing readable shows the English
// sentence of the request, never a message of the browser (ADR 0012).
const FALLBACK = 'The search could not be reached.';
const html = '<!doctype html><h1>Internal Server Error</h1>';

for (const [scenario, respond, status] of [
  [
    'an HTML error page',
    async () => new Response(html, { status: 500 }),
    { status: 500 },
  ],
  [
    'an error answer with the body null',
    async () => new Response('null', { status: 500 }),
    { status: 500 },
  ],
  ['a successful answer that is not JSON', async () => new Response(html), {}],
  [
    'a server that cannot be reached',
    async () => {
      throw new TypeError('Failed to fetch');
    },
    {},
  ],
]) {
  test(`${scenario} shows the sentence of the request`, async (t) => {
    t.mock.method(globalThis, 'fetch', respond);

    await assert.rejects(json('/api/searches', {}, FALLBACK), {
      message: FALLBACK,
      ...status,
    });
  });
}
