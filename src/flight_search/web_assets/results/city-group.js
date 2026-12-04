import { computed } from '../vendor/vue.esm-browser.prod.js';
import { currentRun, openDeepSearch, useStore } from '../store.js';
import { currencyOf, lowestPrice, shownPerCity } from '../view-model.js';
import { countryName, money, priceRange } from '../format.js';

// A city's result rows, the fold or button that shows more of them and the
// deep search of the city (design note §6.3). The `row` slot renders one row.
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
    const perCity = computed(() => shownPerCity(data.value));
    const pending = computed(() => data.value.pending?.[props.cityKey]);
    const oneway = computed(() => props.panel === 'oneway');
    const limit = computed(
      () =>
        perCity.value +
        (oneway.value ? store.view.revealed[props.cityKey] || 0 : 0),
    );
    const rest = computed(() => props.rows.slice(limit.value));
    const folds = computed(() => store.view.folds[props.panel]);
    const searching = computed(
      () =>
        Boolean(run.value.loading[props.cityKey]) ||
        run.value.actions[props.cityKey]?.status === 'running',
    );

    const price = computed(() =>
      props.rows.length
        ? `from ${money(lowestPrice(props.rows), currency.value)}`
        : `estimated from ${money(pending.value.low, currency.value)}`,
    );
    const summary = computed(() => {
      const prices = rest.value.map((row) => row.price);
      return `${rest.value.length} more · ${priceRange(Math.min(...prices), Math.max(...prices), currency.value)}`;
    });

    return {
      countryName,
      rest,
      folds,
      searching,
      limit,
      oneway,
      revealLabel: computed(
        () => `Show ${Math.min(perCity.value, rest.value.length)} more`,
      ),
      price,
      summary,
      deepSearch: () => openDeepSearch(store, props.cityKey, props.city),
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
        <button
          class="deep-btn"
          type="button"
          :disabled="searching"
          @click="deepSearch"
        >
          Deep search …
        </button>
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
        {{ revealLabel }}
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
    </div>
  `,
};
