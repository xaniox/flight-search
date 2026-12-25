import {
  computed,
  onBeforeUnmount,
  ref,
  useId,
  watch,
} from '../vendor/vue.esm-browser.prod.js';
import {
  cityHeld,
  cityRefreshing,
  currentRun,
  refreshEstimate,
  startRefresh,
  useStore,
} from '../store.js';
import { countLabel, durationText } from '../format.js';
import { staleCount } from '../refresh-marks.js';

// The mark in a city's head that counts its stale prices, and the question
// it opens: a refresh costs requests, so it starts only from there.
export default {
  name: 'CityRefresh',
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
      mark.value?.focus();
    }
    async function start() {
      const opened = asked.value;
      opened.error = await startRefresh(store, 'city', target);
      if (!opened.error) asked.value = null;
    }

    const onKey = (event) => {
      if (event.key === 'Escape') close();
    };
    // A click elsewhere keeps the focus where it went.
    const onClick = ({ target: clicked }) => {
      if (!mark.value?.contains(clicked) && !question.value?.contains(clicked))
        asked.value = null;
    };
    const listen = (change) => {
      document[change]('keydown', onKey);
      document[change]('click', onClick);
    };
    watch(
      () => Boolean(asked.value),
      (shown) => listen(shown ? 'addEventListener' : 'removeEventListener'),
    );
    onBeforeUnmount(() => listen('removeEventListener'));

    return {
      asked,
      close,
      count,
      held: computed(() => cityHeld(run.value, props.cityKey)),
      mark,
      prices,
      question,
      refreshing: computed(() => cityRefreshing(run.value, props.cityKey)),
      start,
      startLabel: computed(() => {
        const { requests } = asked.value;
        if (requests === null) return 'Refresh · estimating …';
        return requests
          ? `Refresh · ≈ ${countLabel(requests, 'request', 'requests')}`
          : 'Refresh · no request needed';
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
      <button
        ref="mark"
        class="price-age stale-mark"
        :class="{ busy: refreshing }"
        type="button"
        :aria-label="prices + ', refresh'"
        :aria-expanded="String(Boolean(asked))"
        :disabled="held"
        @click="toggle"
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path v-if="refreshing" d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7" />
          <template v-else>
            <circle cx="12" cy="12" r="9" />
            <path d="M12 7v5l3 2" />
          </template></svg
        >{{ count }} stale <span class="caret" aria-hidden="true">▾</span>
      </button>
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
