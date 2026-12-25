import { computed, ref, useId } from '../vendor/vue.esm-browser.prod.js';
import {
  cityHeld,
  currentRun,
  refreshEstimate,
  startRefresh,
  useStore,
} from '../store.js';
import { countLabel, durationText } from '../format.js';
import { requestsText, staleCount } from '../refresh-marks.js';
import { RefreshMark, useDismiss } from './refresh-mark.js';

// The mark in a city's head that counts its stale prices, and the question
// it opens: a refresh costs requests, so it starts only from there.
export default {
  name: 'CityRefresh',
  components: { RefreshMark },
  props: { cityKey: String, city: String },
  setup(props) {
    const store = useStore();
    const run = computed(() => currentRun(store));
    const target = { city: props.cityKey };
    const count = computed(() => staleCount(run.value.data, props.cityKey));
    const prices = computed(
      () =>
        `${countLabel(count.value, 'stale price', 'stale prices')} of ${props.city}`,
    );
    const mark = ref(null);
    const question = ref(null);
    // Set while the question is open: `{ requests, error }`, first empty.
    const asked = ref(null);

    async function open() {
      asked.value = { requests: null, error: null };
      const opened = asked.value;
      try {
        const { requests } = await refreshEstimate(store, 'city', target);
        opened.requests = requests;
      } catch (error) {
        opened.error = error.message;
      }
    }
    function close() {
      asked.value = null;
      mark.value?.$el.focus();
    }
    async function start() {
      const opened = asked.value;
      opened.error = await startRefresh(store, 'city', target);
      if (!opened.error) asked.value = null;
    }

    useDismiss(
      () => Boolean(asked.value),
      () => [mark.value?.$el, question.value],
      {
        onEscape: close,
        // A click elsewhere keeps the focus where it went.
        onOutside: () => {
          asked.value = null;
        },
      },
    );

    return {
      asked,
      close,
      count,
      held: computed(() => cityHeld(run.value, props.cityKey)),
      mark,
      prices,
      question,
      start,
      startLabel: computed(() => {
        const { requests } = asked.value;
        if (requests === null) return 'Refresh · estimating …';
        return `Refresh · ${requestsText(requests)}`;
      }),
      staleAge: computed(() =>
        durationText(run.value.data.stale_after_seconds),
      ),
      titleId: useId(),
      toggle: () => (asked.value ? close() : open()),
    };
  },
  template: /* HTML */ `
    <template v-if="count">
      <refresh-mark
        ref="mark"
        :city-key="cityKey"
        :aria-label="prices + ', refresh'"
        :aria-expanded="String(Boolean(asked))"
        @click="toggle"
        >{{ count }} stale
        <span class="caret" aria-hidden="true">▾</span></refresh-mark
      >
      <div v-if="asked" class="refresh-question">
        <div ref="question" role="group" :aria-labelledby="titleId">
          <strong :id="titleId">Refresh {{ prices }}?</strong>
          <span class="muted"
            >They are older than {{ staleAge }}. Other prices of the same days
            may update too.</span
          >
          <span v-if="asked.error" class="error" role="alert"
            >{{ asked.error }}</span
          >
          <div class="actions">
            <button class="outline" type="button" @click="close">Cancel</button>
            <button
              v-if="asked.requests !== null || !asked.error"
              class="primary"
              type="button"
              :disabled="asked.requests === null || held"
              @click="start"
            >
              {{ startLabel }}
            </button>
          </div>
        </div>
      </div>
    </template>
  `,
};
