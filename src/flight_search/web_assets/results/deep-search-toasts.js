import { computed } from '../vendor/vue.esm-browser.prod.js';
import { cancelCityDeepSearch, useStore } from '../store.js';
import { cityName } from '../view-model.js';

const modeLabels = { roundtrip: 'Round trip', oneway: 'One-way' };
const nouns = { roundtrip: 'new pairs', oneway: 'new flights' };

// One notice per deep search of the shown run of each mode: city, mode,
// progress and cancel while it runs, the number of new results and the way to
// the city after it.
export default {
  name: 'DeepSearchToasts',
  emits: ['show-city'],
  setup(_, { emit }) {
    const store = useStore();
    const toasts = computed(() =>
      Object.entries(store.runs).flatMap(([mode, run]) =>
        run
          ? Object.entries(run.actions)
              .filter(([key]) => !run.dismissed[key])
              .map(([key, action]) => ({
                id: `${mode}:${key}`,
                mode,
                run,
                key,
                action,
                label: modeLabels[mode],
                noun: nouns[mode],
                city: cityName(run.data, key),
              }))
          : [],
      ),
    );
    const dismiss = (toast) => {
      toast.run.dismissed[toast.key] = true;
    };
    return {
      toasts,
      dismiss,
      cancel: (toast) => cancelCityDeepSearch(toast.run, toast.key),
      show(toast) {
        dismiss(toast);
        emit('show-city', toast.key, toast.mode);
      },
    };
  },
  template: /* HTML */ `
    <div class="toasts">
      <div
        v-for="toast in toasts"
        :key="toast.id"
        class="toast"
        role="group"
        :aria-label="'Deep search ' + toast.city + ' · ' + toast.label"
      >
        <template v-if="toast.action.status === 'running'">
          <span
            ><strong>{{ toast.city }}</strong> · {{ toast.label }} · Deep search
            {{ toast.action.done }} / {{ toast.action.total }}</span
          >
          <progress
            :value="toast.action.done"
            :max="Math.max(1, toast.action.total)"
          ></progress>
          <small v-if="toast.action.error" class="error"
            >{{ toast.action.error }}</small
          >
          <button type="button" @click="cancel(toast)">Cancel</button>
        </template>
        <template v-else-if="toast.action.status === 'error'">
          <span
            ><strong>{{ toast.city }}</strong> · {{ toast.label }}: Deep search
            failed · {{ toast.action.error }}</span
          >
          <button type="button" aria-label="Close" @click="dismiss(toast)">
            ×
          </button>
        </template>
        <template v-else>
          <span
            ><strong>{{ toast.city }}</strong> · {{ toast.label }}:
            <template v-if="toast.action.status === 'cancelled'"
              >cancelled ·
            </template>
            {{ toast.action.new || 0 }} {{ toast.noun }} ·</span
          >
          <button type="button" class="link" @click="show(toast)">show</button>
          <button type="button" aria-label="Close" @click="dismiss(toast)">
            ×
          </button>
        </template>
      </div>
    </div>
  `,
};
