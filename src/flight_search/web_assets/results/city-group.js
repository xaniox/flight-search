import { computed } from '../vendor/vue.esm-browser.prod.js';
import { currentRun, loadMoreForCity, useStore } from '../store.js';
import { currencyOf, lowestPrice } from '../view-model.js';
import { countryName, money, priceRange } from './format.js';

// A city's result rows and its action for showing more. The `row` slot
// renders one row.
export default {
  name: 'CityGroup',
  props: {
    cityKey: String,
    city: String,
    country: String,
    rows: { type: Array, default: () => [] },
    // `oneway`, `pairs` or `outbound`: group state for this panel.
    panel: String,
  },
  setup(props) {
    const store = useStore();
    const run = computed(() => currentRun(store));
    const data = computed(() => run.value.data);
    const currency = computed(() => currencyOf(data.value));
    const perCity = computed(() => Math.max(1, data.value.per_city || 3));
    const pending = computed(() => data.value.pending?.[props.cityKey]);
    const oneway = computed(() => props.panel === 'oneway');
    const limit = computed(
      () =>
        perCity.value +
        (oneway.value ? store.view.revealed[props.cityKey] || 0 : 0),
    );
    const rest = computed(() => props.rows.slice(limit.value));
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

    return {
      countryName,
      pending,
      rest,
      folds,
      loading,
      limit,
      oneway,
      revealCount: computed(() => Math.min(perCity.value, rest.value.length)),
      price,
      summary,
      label,
      note,
      load: () => loadMoreForCity(store, props.cityKey),
      reveal() {
        store.view.revealed[props.cityKey] = limit.value;
      },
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
        <template v-for="row in rows.slice(0, limit)" :key="row.id">
          <slot name="row" :row="row" />
        </template>
      </div>
      <button
        v-if="oneway && rest.length"
        class="more-btn"
        type="button"
        @click="reveal"
      >
        {{ revealCount }} weitere anzeigen
      </button>
      <details
        v-else-if="rest.length"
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
