import { computed } from '../vendor/vue.esm-browser.prod.js';
import { cancelCityDeepSearch, cancelRefresh, useStore } from '../store.js';
import { refreshText } from '../refresh-marks.js';
import { cityName } from '../view-model.js';

const modeLabels = { roundtrip: 'Round trip', oneway: 'One-way' };
const nouns = { roundtrip: 'new pairs', oneway: 'new flights' };

function deepSearchText({ status, done, total, error, new: found }, mode) {
  const label = modeLabels[mode];
  if (status === 'running') return `${label} · Deep search ${done} / ${total}`;
  if (status === 'error') return `${label}: Deep search failed · ${error}`;
  const cancelled = status === 'cancelled' ? 'cancelled · ' : '';
  return `${label}: ${cancelled}${found || 0} ${nouns[mode]}`;
}

// The deep searches and refreshes of a run as notices, without a `cityKey` for
// a refresh of all cities. The name tells the notices of the two modes apart,
// also where the text does not.
function noticesOf(mode, run) {
  const notice = (key, cityKey, job, name, text, cancel) => {
    const city = cityKey ? cityName(run.data, cityKey) : 'All cities';
    return {
      key,
      cityKey,
      job,
      city,
      mode,
      run,
      name: `${name} ${city} · ${modeLabels[mode]}`,
      text,
      cancel: () => cancel(run, key),
    };
  };
  return [
    ...Object.entries(run.actions).map(([key, job]) =>
      notice(
        key,
        key,
        job,
        'Deep search',
        deepSearchText(job, mode),
        cancelCityDeepSearch,
      ),
    ),
    ...Object.entries(run.refreshes).map(([key, job]) =>
      notice(
        key,
        job.scope === 'all' ? null : job.cities[0],
        job,
        'Refresh',
        refreshText(job),
        cancelRefresh,
      ),
    ),
  ].filter(({ key }) => !run.dismissed[key]);
}

// One notice per deep search and refresh of the shown run of each mode: the
// city, progress and cancel while it runs, then what it found or changed and
// the way to the city, or for all cities to the head of the results.
export default {
  name: 'CityJobToasts',
  emits: ['show-city'],
  setup(_, { emit }) {
    const store = useStore();
    const toasts = computed(() =>
      Object.entries(store.runs).flatMap(([mode, run]) =>
        run ? noticesOf(mode, run) : [],
      ),
    );
    const dismiss = (toast) => {
      toast.run.dismissed[toast.key] = true;
    };
    return {
      toasts,
      dismiss,
      show(toast) {
        dismiss(toast);
        emit('show-city', toast.cityKey, toast.mode);
      },
    };
  },
  template: /* HTML */ `
    <div class="toasts">
      <div
        v-for="toast in toasts"
        :key="toast.mode + ':' + toast.key"
        class="toast"
        role="group"
        :aria-label="toast.name"
      >
        <template v-if="toast.job.status === 'running'">
          <span><strong>{{ toast.city }}</strong> · {{ toast.text }}</span>
          <progress
            :value="toast.job.done"
            :max="Math.max(1, toast.job.total)"
          ></progress>
          <small v-if="toast.job.error" class="error"
            >{{ toast.job.error }}</small
          >
          <button type="button" @click="toast.cancel">Cancel</button>
        </template>
        <template v-else>
          <span
            ><strong>{{ toast.city }}</strong> · {{ toast.text }}<template
              v-if="toast.job.status !== 'error'"
            >
              ·</template
            ></span
          >
          <button
            v-if="toast.job.status !== 'error'"
            type="button"
            class="link"
            @click="show(toast)"
          >
            show
          </button>
          <button type="button" aria-label="Close" @click="dismiss(toast)">
            ×
          </button>
        </template>
      </div>
    </div>
  `,
};
