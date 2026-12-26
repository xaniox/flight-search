import { computed, ref, watch } from '../vendor/vue.esm-browser.prod.js';
import {
  allRefreshing,
  currentRun,
  refreshCost,
  startRefresh,
  useStore,
} from '../store.js';
import { refreshAllOffer } from '../refresh-marks.js';
import { AgeIcon } from './refresh-mark.js';

// The notice under the head of the results that offers to refresh the stale
// prices of all cities, while there are any. It names the cost, and warns above
// `max_requests` (ADR 0005), so a click starts without a question.
export default {
  name: 'RefreshAll',
  components: { AgeIcon },
  setup() {
    const store = useStore();
    const run = computed(() => currentRun(store));
    // The estimate for the shown revision: see `refreshCost`.
    const cost = ref(null);
    const starting = ref(false);
    const offer = computed(() => refreshAllOffer(run.value.data, cost.value));

    watch(
      () => (offer.value ? run.value.data.revision : null),
      (revision) => {
        cost.value = revision === null ? null : refreshCost(store, 'all');
      },
      { immediate: true },
    );

    return {
      cost,
      locked: computed(
        () =>
          cost.value.requests === null ||
          starting.value ||
          allRefreshing(run.value),
      ),
      offer,
      async start() {
        const shown = cost.value;
        shown.error = null;
        starting.value = true;
        shown.error = await startRefresh(store, 'all');
        starting.value = false;
      },
    };
  },
  template: /* HTML */ `
    <div
      v-if="offer && cost"
      class="refresh-all"
      :class="{ over: offer.warning }"
    >
      <age-icon />
      <div class="text">
        <span><strong>{{ offer.prices }}</strong> {{ offer.where }}</span>
        <strong v-if="offer.warning" class="warning"
          >{{ offer.warning }}</strong
        >
        <span v-if="cost.error" class="error" role="alert"
          >{{ cost.error }}</span
        >
      </div>
      <button
        v-if="cost.requests !== null || !cost.error"
        class="outline"
        type="button"
        :disabled="locked"
        @click="start"
      >
        <age-icon refresh />{{ offer.action }}
      </button>
    </div>
  `,
};
