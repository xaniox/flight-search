import { nextTick, ref } from '../vendor/vue.esm-browser.prod.js';

// The one-column rule of .split in styles.css: below it the return flights
// stand right after the chosen outbound flight, and a complete-pair card
// lists its combinations instead of a matrix.
const NARROW = '(width <= 820px)';

let narrow = null;

// Whether the window is narrow, kept up to date by one listener for every
// caller.
export function useNarrow() {
  if (!narrow) {
    const query = window.matchMedia(NARROW);
    narrow = ref(query.matches);
    query.addEventListener('change', (event) => {
      narrow.value = event.matches;
    });
  }
  return narrow;
}

// Makes a change that moves what stands above `element`, then scrolls the
// page by the difference, so the element stays in place, also without the
// browser's scroll anchoring, which Safari lacks.
export async function keepInPlace(element, change) {
  const before = element?.getBoundingClientRect().top;
  change();
  if (!element) return;
  await nextTick();
  window.scrollBy(0, element.getBoundingClientRect().top - before);
}
