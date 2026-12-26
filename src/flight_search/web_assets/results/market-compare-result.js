import { computed } from '../vendor/vue.esm-browser.prod.js';
import { countryName } from '../format.js';
import { resultView, ticketRows } from '../market-compare.js';

// The tickets of one market, each with its vendors and its Google link. A
// vendor opens by the form Google's booking page posts; a stored comparison has
// none and only names the vendors.
const MarketTickets = {
  name: 'MarketTickets',
  props: { market: Object, currency: String, untitled: Boolean },
  setup(props) {
    return {
      name: () => countryName(props.market.code),
      rows: computed(() => ticketRows(props.market, props.currency)),
      onlyNames: ({ vendors }) =>
        vendors.some((vendor) => vendor.click)
          ? null
          : vendors.map((vendor) => vendor.label).join(', '),
    };
  },
  template: /* HTML */ `
    <section class="market-tickets" :aria-label="name()">
      <h4 v-if="!untitled">{{ name() }}</h4>
      <div v-for="row in rows" :key="row.label" class="market-ticket">
        <span class="ticket-label">{{ row.label }}</span>
        <strong v-if="row.price" class="ticket-price">{{ row.price }}</strong>
        <span
          v-if="row.note"
          class="ticket-note"
          :class="row.price ? 'warning' : 'muted'"
          >{{ row.note }}</span
        >
        <span v-else-if="onlyNames(row)" class="ticket-names"
          >{{ onlyNames(row) }}</span
        >
        <div v-else class="ticket-vendors">
          <template v-for="vendor in row.vendors" :key="vendor.name">
            <form
              v-if="vendor.click"
              method="post"
              target="_blank"
              rel="noopener"
              :action="vendor.click.url"
            >
              <input
                v-for="([name, value], field) in vendor.click.fields"
                :key="field"
                type="hidden"
                :name="name"
                :value="value"
              />
              <button
                type="submit"
                class="vendor-button"
                :class="row.filled ? 'primary' : 'outline'"
                :aria-label="vendor.aria"
              >
                {{ vendor.label }}
              </button>
            </form>
            <span v-else>{{ vendor.label }}</span>
          </template>
        </div>
        <a
          class="ticket-google"
          :href="row.google.url"
          target="_blank"
          rel="noopener noreferrer"
          :aria-label="row.google.aria"
          >Google ↗</a
        >
      </div>
    </section>
  `,
};

// One total with the markets that have it; of markets with the same offers the
// first stands open. `current` names the market of the search.
const PriceGroup = {
  name: 'PriceGroup',
  components: { MarketTickets },
  props: { group: Object, currency: String, current: String },
  setup() {
    return {
      names: (markets) =>
        markets.map((market) => countryName(market.code)).join(', '),
    };
  },
  template: /* HTML */ `
    <article
      class="market-group"
      :class="{ cheapest: group.cheapest, unchecked: !group.checked, current }"
      :aria-label="group.total"
    >
      <div class="market-fare">
        <h3>
          <span class="market-total">{{ group.total }}</span>
          <span v-if="current">· {{ current }} · current</span>
          <span v-if="group.cheapest" class="best">cheapest</span>
        </h3>
        <p v-if="group.saving" class="market-saving">{{ group.saving }}</p>
        <p class="muted">{{ group.ticket }}</p>
      </div>
      <div class="market-sets">
        <div v-for="[market, ...same] in group.sets" :key="market.code">
          <market-tickets
            :market="market"
            :currency="currency"
            :untitled="Boolean(current)"
          />
          <details v-if="same.length">
            <summary class="market-fold">
              Same offers · {{ names(same) }}
            </summary>
            <market-tickets
              v-for="other in same"
              :key="other.code"
              :market="other"
              :currency="currency"
            />
          </details>
        </div>
      </div>
    </article>
  `,
};

// The prices of an ended market comparison: the cheaper markets by total, the
// market of the search, and the names of all others.
export default {
  name: 'MarketCompareResult',
  components: { PriceGroup },
  props: { comparison: Object },
  setup(props) {
    return {
      view: computed(() => resultView(props.comparison)),
      countryName,
    };
  },
  template: /* HTML */ `
    <h3 v-if="view.notice" class="market-notice">{{ view.notice }}</h3>
    <price-group
      v-for="group in view.groups"
      :key="group.total"
      :group="group"
      :currency="comparison.currency"
    />
    <details v-if="view.more" class="market-more">
      <summary class="market-fold">{{ view.more.label }}</summary>
      <price-group
        v-for="group in view.more.groups"
        :key="group.total"
        :group="group"
        :currency="comparison.currency"
      />
    </details>
    <price-group
      v-if="view.own"
      :group="view.own"
      :currency="comparison.currency"
      :current="countryName(comparison.current)"
    />
    <details v-if="view.rest.length" class="market-more">
      <summary class="market-fold">
        {{ view.rest.map((section) => section.title).join(' · ') }}
      </summary>
      <section v-for="section in view.rest" :key="section.title">
        <h4>{{ section.title }}</h4>
        <p v-for="tier in section.tiers" :key="tier.label" class="muted">
          <strong class="market-tier">{{ tier.label }}</strong> ·
          <span>{{ tier.names.join(', ') }}</span>
        </p>
      </section>
    </details>
  `,
};
