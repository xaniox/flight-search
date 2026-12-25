import {
  computed,
  ref,
  shallowRef,
  useId,
  watch,
} from '../vendor/vue.esm-browser.prod.js';
import {
  cityHeld,
  currentRun,
  refreshEstimate,
  startRefresh,
  useStore,
} from '../store.js';
import { priceAge, staleLabel, staleTitle } from '../format.js';
import { refreshHint } from '../refresh-marks.js';
import { RefreshMark, useDismiss } from './refresh-mark.js';

// The room in pixels the hint needs on one line beside the mark.
const HINT_WIDTH = 350;

// The age of a card's stale price as the button that refreshes the card. A
// click starts at once, so what it costs is shown before: to a pointer or the
// keyboard as soon as it is on the mark, to a finger by the first tap.
export default {
  name: 'CardRefresh',
  components: { RefreshMark },
  // `target`: see cardTarget.
  props: { target: Object, fetchedAt: String },
  setup(props) {
    const store = useStore();
    const mark = ref(null);
    // Set while the hint is shown: `{ touch, requests, error }`.
    const hint = ref(null);
    // The part of the card in which the hint takes a row of its own, for a
    // finger and where it does not fit beside the mark; else null.
    const row = shallowRef(null);
    // The type of the pointer that is pressed on the mark, as not every
    // browser names it in the click.
    let pressed = null;

    function rowFor(touch) {
      const element = mark.value.$el;
      const card = element.closest('.trip-heading, .flight-option');
      // In a selectable flight the hint hangs below the mark.
      const room = card.matches('.flight-option')
        ? element.getBoundingClientRect().right
        : element.getBoundingClientRect().left;
      const fits = room - card.getBoundingClientRect().left >= HINT_WIDTH;
      return touch || !fits ? card : null;
    }
    async function show(touch, error = null) {
      row.value = rowFor(touch);
      hint.value = { touch, requests: null, error };
      if (error) return;
      const shown = hint.value;
      try {
        const { requests } = await refreshEstimate(store, 'card', props.target);
        shown.requests = requests;
      } catch (failure) {
        shown.error = failure.message;
      }
    }
    const hide = () => {
      hint.value = null;
    };
    async function start(touch) {
      const error = await startRefresh(store, 'card', props.target);
      if (error && mark.value) show(touch, error);
    }

    const held = computed(() => cityHeld(currentRun(store), props.target.city));
    watch(held, hide);
    useDismiss(
      () => Boolean(hint.value),
      () => [mark.value?.$el],
      { onEscape: hide, onOutside: hide },
    );
    const point = () => {
      if (!held.value && !hint.value) show(false);
    };

    return {
      hide,
      hint,
      hintId: useId(),
      hintText: () => refreshHint(props.fetchedAt, hint.value),
      label: () => `${staleLabel(props.fetchedAt, new Date())}, refresh`,
      mark,
      row,
      short: () => priceAge(props.fetchedAt, new Date(), { short: true }),
      title: () => staleTitle(props.fetchedAt),
      enter: (event) => {
        if (event.pointerType !== 'touch') point();
      },
      // A finger leaves the mark before its click.
      leave: (event) => {
        if (event.pointerType !== 'touch') hide();
      },
      press: (event) => {
        pressed = event.pointerType;
      },
      release: () => {
        pressed = null;
      },
      // A tap focuses the mark before its click.
      focus: () => {
        if (pressed !== 'touch') point();
      },
      click() {
        const touch = pressed === 'touch';
        pressed = null;
        if (touch && !hint.value?.touch) show(true);
        else start(touch);
      },
    };
  },
  // The hint replaces the title, else the browser would show both.
  template: /* HTML */ `
    <span class="card-refresh"
      ><refresh-mark
        ref="mark"
        v-slot="{ refreshing }"
        :city-key="target.city"
        :pointed="Boolean(hint)"
        :title="hint ? null : title()"
        :aria-label="label()"
        :aria-describedby="hint ? hintId : null"
        @pointerenter="enter"
        @pointerleave="leave"
        @pointerdown="press"
        @pointercancel="release"
        @focus="focus"
        @blur="hide"
        @click="click"
        >{{ refreshing ? 'Refreshing …' : short() }}</refresh-mark
      ><teleport v-if="hint" :to="row" :disabled="!row"
        ><span
          :id="hintId"
          class="refresh-hint"
          :class="{ row }"
          :role="hint.error ? 'alert' : 'tooltip'"
          >{{ hintText() }}</span
        ></teleport
      ></span
    >
  `,
};
