import { computed, onMounted, ref } from '../vendor/vue.esm-browser.prod.js';
import { closeDeepSearch, startCityDeepSearch, useStore } from '../store.js';
import { dateLabel } from '../format.js';

// The dialog of a city's deep search with the ways the server estimated
// (design note §6.3). It is mounted for one opening of `store.dialog`.
export default {
  name: 'DeepSearchDialog',
  setup() {
    const store = useStore();
    const element = ref(null);
    onMounted(() => element.value.showModal());
    const label = ({ kind, requests, pairs }) =>
      ({
        next: `Confirm next ${pairs} pairs`,
        all: 'All days of this city',
        pair: 'Check this date pair',
      })[kind] + ` (≈ ${requests})`;
    const dialog = store.dialog;
    const run = store.runs[dialog.mode];
    return {
      dialog,
      busy: computed(() => Boolean(run.loading[dialog.cityKey])),
      error: computed(() => dialog.error || run.errors[dialog.cityKey]),
      element,
      label,
      // Greyed out, not hidden: it shows that this way has nothing left.
      nothingLeft: ({ requests, pairs }) => requests === 0 && !pairs,
      dateLabel,
      close: () => closeDeepSearch(store),
      start: (choice) => startCityDeepSearch(store, choice),
    };
  },
  template: /* HTML */ `
    <dialog
      ref="element"
      class="deep-dialog"
      aria-labelledby="deep-dialog-title"
      @close="close"
    >
      <h3 id="deep-dialog-title">Deep search · {{ dialog.city }}</h3>
      <p v-if="dialog.pair" class="muted">
        Outbound {{ dateLabel(dialog.pair.depart) }} · Return {{
        dateLabel(dialog.pair.ret) }}
      </p>
      <p class="muted">
        The deep search runs in the background; ≈ is the number of extra
        requests.
      </p>
      <p v-if="!dialog.choices && !error" class="muted">
        Estimating requests …
      </p>
      <div class="deep-choices">
        <button
          v-for="choice in dialog.choices"
          :key="choice.kind"
          type="button"
          :disabled="busy || nothingLeft(choice)"
          @click="start(choice)"
        >
          {{ label(choice) }}
        </button>
      </div>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <button type="button" @click="close">Close</button>
    </dialog>
  `,
};
