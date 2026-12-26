import { json } from './api.js';
import { checkedTime, durationText } from './format.js';
import {
  cacheText,
  configFileText,
  noKeyHint,
  providerLevel,
  providerLines,
  worstLevel,
} from './menu-status.js';

// The menu of the header: a modal panel from the right with the paid
// fallbacks, the read-only settings and the version from `GET /api/status`
// (docs/architecture.md, Status). The page asks the status on load and again
// through `refreshStatus` after every job end.

const button = document.querySelector('.menu-button');
const dot = button.querySelector('.menu-dot');
const dialog = document.querySelector('#menu');
const hint = dialog.querySelector('.fallbacks-hint');
const list = dialog.querySelector('.provider-list');
const field = (name) => dialog.querySelector(`[data-field="${name}"]`);

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

// The count of an active provider stands out from the words after it.
function balanceLine(text, level) {
  const line = element('span', `provider-balance ${level}`);
  const match = /^(\d+)( .*)$/.exec(text);
  if (match) line.append(element('b', null, match[1]), match[2]);
  else line.textContent = text;
  return line;
}

function providerItem(provider, index) {
  const level = providerLevel(provider);
  const lines = providerLines(provider);
  const order = element('span', 'provider-order', String(index + 1));
  order.setAttribute('aria-hidden', 'true');
  const parts = [order, element('span', 'provider-name', provider.label)];
  if (lines.limit) parts.push(element('span', 'provider-limit', lines.limit));
  if (lines.balance) parts.push(balanceLine(lines.balance, level));
  if (lines.note) parts.push(element('span', 'provider-note', lines.note));
  const item = element('li', `provider ${level}`);
  // Spaces keep the lines apart in the text; the grid ignores them.
  item.append(...parts.flatMap((part) => [part, ' ']));
  return item;
}

function fallbacksHint(providers) {
  const off = noKeyHint(providers);
  if (off) return off;
  const checked = providers.find((provider) => provider.checked_at);
  const intro =
    'Asked in this order when Google Flights finds nothing for a single airport.';
  return checked
    ? `${intro} Checked at ${checkedTime(checked.checked_at)}.`
    : intro;
}

function render({ version, settings, providers }) {
  const level = worstLevel(providers);
  dot.hidden = level === null;
  dot.className = `menu-dot ${level ?? ''}`;
  hint.textContent = fallbacksHint(providers);
  list.replaceChildren(...providers.map(providerItem));
  field('cache').textContent = cacheText(settings);
  field('stale').textContent = durationText(settings.stale_after_seconds);
  field('config').textContent = configFileText(settings);
  field('version').textContent = version;
}

let asked = 0;

// Asks the status again; an answer to an older request is dropped.
export async function refreshStatus() {
  const number = ++asked;
  try {
    const status = await json(
      '/api/status',
      {},
      'The status could not be loaded.',
    );
    if (number === asked) render(status);
  } catch (error) {
    if (number !== asked) return;
    hint.textContent = error.message;
    list.replaceChildren();
  }
}

function focusable() {
  return [...dialog.querySelectorAll('button, a[href], [tabindex]')].filter(
    (node) => node.tabIndex >= 0 && !node.disabled,
  );
}

button.addEventListener('click', () => {
  dialog.showModal();
  button.setAttribute('aria-expanded', 'true');
});
dialog.addEventListener('close', () => {
  button.setAttribute('aria-expanded', 'false');
  button.focus();
});
// A click on the backdrop reaches the dialog itself; the panel fills it.
dialog.addEventListener('click', (event) => {
  if (event.target === dialog) dialog.close();
});
dialog.querySelector('.menu-close').addEventListener('click', () => {
  dialog.close();
});
// The focus stays in the panel: Tab wraps around its controls.
dialog.addEventListener('keydown', (event) => {
  if (event.key !== 'Tab') return;
  const nodes = focusable();
  if (!nodes.length) return;
  const index = nodes.indexOf(document.activeElement);
  const step = event.shiftKey ? -1 : 1;
  event.preventDefault();
  nodes[(index + step + nodes.length) % nodes.length].focus();
});

refreshStatus();
