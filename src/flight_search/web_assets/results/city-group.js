import { computed, watch } from '../vendor/vue.esm-browser.prod.js';
import {
  cityFullySearched,
  cityHeld,
  currentRun,
  openDeepSearch,
  prefetchDeepSearch,
  useStore,
} from '../store.js';
import {
  currencyOf,
  gonePrices,
  lowestPrice,
  shownPerCity,
} from '../view-model.js';
import { countryName, money, priceRange } from '../format.js';
import CityRefresh from './city-refresh.js';
import GonePrice from './gone-price.js';

// A city's result rows, the placeholders of the prices a refresh removed, the
// folds or the button that show more of both, and the refresh and the deep search of
// the city. The `row` slot renders one row.
export default {
  name: 'CityGroup',
  components: { CityRefresh, GonePrice },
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
    const held = computed(() => cityHeld(run.value, props.cityKey));
    const searching = computed(
      () => run.value.actions[props.cityKey]?.status === 'running',
    );
    // Each run estimates the deep search of the city ahead; a city with
    // nothing left to search offers none.
    watch(
      () => run.value.url,
      () => prefetchDeepSearch(store, props.cityKey),
      { immediate: true },
    );
    const fullySearched = computed(
      () => !searching.value && cityFullySearched(run.value, props.cityKey),
    );

    const cheapest = computed(() => lowestPrice(props.rows));
    // null for a city that shows only placeholders.
    const price = computed(() => {
      if (props.rows.length)
        return `from ${money(cheapest.value, currency.value)}`;
      return pending.value
        ? `estimated from ${money(pending.value.low, currency.value)}`
        : null;
    });
    // `Outbound first` has no placeholders: a flight out can end while its
    // date pair stays.
    const gone = computed(() =>
      props.panel === 'outbound' ? [] : gonePrices(data.value, props.cityKey),
    );
    const summary = computed(() => {
      const prices = rest.value.map((row) => row.price);
      return `${rest.value.length} more · ${priceRange(Math.min(...prices), Math.max(...prices), currency.value)}`;
    });

    return {
      countryName,
      rest,
      currency,
      folds,
      gone,
      held,
      fullySearched,
      limit,
      oneway,
      perCity,
      revealLabel: computed(
        () => `Show ${Math.min(perCity.value, rest.value.length)} more`,
      ),
      price,
      cheapest,
      summary,
      deepSearch: () => openDeepSearch(store, props.cityKey, props.city),
      reveal() {
        store.view.revealed[props.cityKey] = limit.value;
      },
    };
  },
  template: /* HTML */ `
    <div class="city-group" role="group" :aria-label="city">
      <div class="city-head">
        <strong>{{ city }}</strong>
        <small class="muted">{{ countryName(country) }}</small>
        <span class="price">{{ price }}</span>
        <city-refresh :city-key="cityKey" :city="city" />
        <button
          class="deep-btn"
          type="button"
          :disabled="held || fullySearched"
          :aria-busy="held ? 'true' : null"
          @click="deepSearch"
        >
          {{ fullySearched ? 'Fully searched' : 'Deep search …' }}
        </button>
      </div>
      <div v-if="rows.length" class="group-list">
        <slot name="list" :rows="rows.slice(0, limit)" :cheapest="cheapest">
          <template v-for="row in rows.slice(0, limit)" :key="row.id">
            <slot name="row" :row="row" />
          </template>
        </slot>
      </div>
      <gone-price
        v-for="price in gone.slice(0, perCity)"
        :key="price.id"
        :gone="price"
        :currency="currency"
      />
      <details v-if="gone.length > perCity" class="more">
        <summary>{{ gone.length - perCity }} more no longer offered</summary>
        <div class="more-list">
          <gone-price
            v-for="price in gone.slice(perCity)"
            :key="price.id"
            :gone="price"
            :currency="currency"
          />
        </div>
      </details>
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
