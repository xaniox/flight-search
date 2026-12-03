import { computed, watch } from '../vendor/vue.esm-browser.prod.js';
import { currentRun, useStore } from '../store.js';
import { cheapestByCity, keptSelection, returnEntries } from '../view-model.js';
import CityGroup from './city-group.js';
import { clocks, countLabel, dateLabel, money, route } from '../format.js';
import FlightCard from './flight-card.js';
import { PriceBox } from './trip-parts.js';

const ReturnCard = {
  name: 'ReturnCard',
  components: { FlightCard, PriceBox },
  props: {
    outbound: Object,
    entry: Object,
    surcharge: Number,
    currency: String,
    bookingUrl: String,
  },
  setup(props) {
    const links = computed(() => [
      [props.outbound.booking_url, 'Outbound'],
      [props.entry.option.booking_url, 'Return'],
      [props.bookingUrl, 'Round trip'],
    ]);
    return { countLabel, dateLabel, links };
  },
  template: /* HTML */ `
    <flight-card
      :outbound="outbound"
      :inbound="entry.option"
      :stay="entry.stay_minutes"
      :travel="entry.keys.travel"
      :links="links"
    >
      <template #heading>
        <strong>{{ dateLabel(entry.date) }}</strong>
        <small>{{ countLabel(entry.keys.stops, 'stop', 'stops') }}</small>
        <price-box
          :surcharge="surcharge"
          :total="entry.price"
          :currency="currency"
        />
      </template>
    </flight-card>
  `,
};

// The tab `Outbound first`: outbound flights by city, and the return flights
// of the chosen one.
export default {
  name: 'OutboundFirst',
  components: { CityGroup, PriceBox, ReturnCard },
  props: { rows: Array, groups: Array, pendingGroups: Array, currency: String },
  setup(props) {
    const store = useStore();
    watch(
      [() => props.rows, () => store.view.selectedOutbound],
      ([rows], [previous]) => {
        store.view.selectedOutbound = keptSelection(
          rows,
          previous ?? [],
          store.view.selectedOutbound,
          store.view.sort,
        );
      },
      { immediate: true },
    );
    const cheapest = computed(() => cheapestByCity(props.rows));
    const selected = computed(() =>
      props.rows.find((row) => row.id === store.view.selectedOutbound),
    );
    const returns = computed(() =>
      selected.value ? returnEntries(selected.value, store.view.sort) : null,
    );
    const context = computed(() => {
      if (!selected.value) return '';
      const { outbound } = selected.value;
      const count = countLabel(
        returns.value.entries.length,
        'return flight',
        'return flights',
      );
      return `${route(outbound)} · ${money(outbound.price, outbound.currency)} outbound · ${count} · Prices are the sum of two one-way tickets`;
    });
    const bookingUrl = (entry) => {
      const query = new URLSearchParams({
        outbound: selected.value.id,
        return: entry.id,
      });
      return `${currentRun(store).url}/booking?${query}`;
    };
    const outboundPrice = ({ outbound }) =>
      `${money(outbound.price, outbound.currency)} outbound`;
    const select = (row) => {
      store.view.selectedOutbound = row.id;
    };
    return {
      store,
      cheapest,
      selected,
      returns,
      context,
      bookingUrl,
      select,
      clocks,
      dateLabel,
      outboundPrice,
      route,
    };
  },
  template: /* HTML */ `
    <section class="list-panel" aria-labelledby="outbound-heading">
      <h3 id="outbound-heading">Outbound flights</h3>
      <div id="outbounds" class="options">
        <p v-if="!rows.length && !pendingGroups.length" class="muted">
          No matching outbound flights found.
        </p>
        <city-group
          v-for="group in groups"
          :key="group.key"
          :id="'outbound-' + group.key"
          :city-key="group.key"
          :city="group.city"
          :country="group.country"
          :rows="group.rows"
          panel="outbound"
        >
          <template #row="{ row }">
            <button
              class="option"
              type="button"
              :aria-pressed="String(row.id === store.view.selectedOutbound)"
              @click="select(row)"
            >
              <span class="top">
                <strong
                  >{{ dateLabel(row.date) }} ·
                  <span class="clock">{{ clocks(row.outbound) }}</span></strong
                >
                <price-box
                  :surcharge="row.price - cheapest.get(row.cityKey)"
                  :total="row.price"
                  :currency="currency"
                  prefix="from "
                />
              </span>
              <span class="route">{{ route(row.outbound) }}</span>
              <small>{{ outboundPrice(row) }}</small>
            </button>
          </template>
        </city-group>
        <city-group
          v-for="group in pendingGroups"
          :key="group.key"
          :id="'outbound-' + group.key"
          :city-key="group.key"
          :city="group.city"
          :country="group.country"
          panel="outbound"
        />
      </div>
    </section>
    <section class="list-panel" aria-labelledby="return-heading">
      <h3 id="return-heading">Matching return flights</h3>
      <p
        class="muted selected-context"
        id="selected-context"
        aria-live="polite"
      >
        {{ context }}
      </p>
      <div id="returns" class="options">
        <template v-if="returns">
          <return-card
            v-for="entry in returns.entries"
            :key="selected.id + entry.id"
            :outbound="selected.outbound"
            :entry="entry"
            :surcharge="entry.option.price - returns.cheapest"
            :currency="currency"
            :booking-url="bookingUrl(entry)"
          />
        </template>
      </div>
    </section>
  `,
};
