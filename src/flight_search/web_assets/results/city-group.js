import { computed } from '../vendor/vue.esm-browser.prod.js';
import { loadMore } from '../api.js';
import { applyAnswer, currentRun, openFolds, store } from '../store.js';
import { currencyOf, lowestPrice } from '../view-model.js';
import { countryName, money, priceRange } from './format.js';

// One city: its best rows, the rest in a fold, and the button that confirms
// more of its candidates. The slot `row` renders one row.
export default {
  name: 'CityGroup',
  props: {
    cityKey: String,
    city: String,
    country: String,
    rows: { type: Array, default: () => [] },
    // `pairs` or `outbound`: whose folds the group opens and closes.
    panel: String,
  },
  setup(props) {
    const run = computed(() => currentRun(store));
    const data = computed(() => run.value.data);
    const currency = computed(() => currencyOf(data.value));
    const perCity = computed(() => Math.max(1, data.value.per_city || 3));
    const pending = computed(() => data.value.pending?.[props.cityKey]);
    const rest = computed(() => props.rows.slice(perCity.value));
    const folds = computed(() => store.view.folds[props.panel]);
    const loading = computed(() => Boolean(run.value.loading[props.cityKey]));

    const price = computed(() =>
      props.rows.length
        ? `ab ${money(lowestPrice(props.rows), currency.value)}`
        : `geschätzt ab ${money(pending.value.low, currency.value)}`,
    );
    const summary = computed(() => {
      const prices = rest.value.map((row) => row.price);
      return `${rest.value.length} weitere · ${priceRange(Math.min(...prices), Math.max(...prices), currency.value)}`;
    });
    const label = computed(() =>
      loading.value
        ? 'Wird bestätigt …'
        : `${Math.min(perCity.value, pending.value.remaining)} weitere laden`,
    );
    const note = computed(() => {
      const error = run.value.errors[props.cityKey];
      if (error) return ` · ${error}`;
      const { remaining, low, high, next_requests } = pending.value;
      return ` · ${remaining} offen · ${priceRange(low, high, currency.value)} geschätzt · ≤ ${next_requests} Anfragen`;
    });

    async function load() {
      const { cityKey } = props;
      const started = run.value;
      started.loading[cityKey] = true;
      delete started.errors[cityKey];
      try {
        const answer = await loadMore(started.url, cityKey);
        applyAnswer(store, started.url, answer);
        if (currentRun(store)?.url === started.url) openFolds(store, cityKey);
      } catch (error) {
        started.errors[cityKey] = error.message;
      } finally {
        delete started.loading[cityKey];
      }
    }

    return {
      countryName,
      pending,
      rest,
      folds,
      loading,
      perCity,
      price,
      summary,
      label,
      note,
      load,
    };
  },
  template: /* HTML */ `
    <div class="city-group">
      <div class="city-head">
        <strong>{{ city }}</strong>
        <small class="muted">{{ countryName(country) }}</small>
        <span class="price">{{ price }}</span>
      </div>
      <div v-if="rows.length" class="group-list">
        <template v-for="row in rows.slice(0, perCity)" :key="row.id">
          <slot name="row" :row="row" />
        </template>
      </div>
      <details
        v-if="rest.length"
        class="more"
        :open="folds[cityKey]"
        @toggle="folds[cityKey] = $event.target.open"
      >
        <summary>{{ summary }}</summary>
        <div class="more-list">
          <template v-for="row in rest" :key="row.id">
            <slot name="row" :row="row" />
          </template>
        </div>
      </details>
      <button
        v-if="pending"
        class="more-btn"
        type="button"
        :disabled="loading"
        @click="load"
      >
        <span>{{ label }}</span>
        <small class="muted">{{ note }}</small>
      </button>
    </div>
  `,
};
