import { computed, watch } from '../vendor/vue.esm-browser.prod.js';
import { currentRun, store } from '../store.js';
import { cheapestByCity, keptSelection, returnEntries } from '../view-model.js';
import CityGroup from './city-group.js';
import {
  clocks,
  countLabel,
  dateLabel,
  money,
  route,
  segmentCount,
} from './format.js';
import {
  BookingLinks,
  PriceBox,
  TripDirection,
  TripMetrics,
  TripSegments,
} from './trip-parts.js';

const ReturnCard = {
  name: 'ReturnCard',
  components: {
    BookingLinks,
    PriceBox,
    TripDirection,
    TripMetrics,
    TripSegments,
  },
  props: {
    outbound: Object,
    entry: Object,
    surcharge: Number,
    currency: String,
    bookingUrl: String,
  },
  setup(props) {
    const stay = computed(() => {
      const { arrival_utc } = props.outbound;
      const { departure_utc } = props.entry.option;
      return Number.isInteger(arrival_utc) && Number.isInteger(departure_utc)
        ? Math.floor((departure_utc - arrival_utc) / 60)
        : null;
    });
    const links = computed(() => [
      [props.bookingUrl, 'Reise bei Google Flights öffnen'],
      [props.outbound.booking_url, 'Hinflug öffnen'],
      [props.entry.option.booking_url, 'Rückflug öffnen'],
    ]);
    return { dateLabel, segmentCount, stay, links };
  },
  template: /* HTML */ `
    <details class="trip">
      <summary>
        <div class="trip-heading">
          <strong>{{ dateLabel(entry.date) }}</strong>
          <small>{{ segmentCount(outbound, entry.option) }}</small>
          <price-box
            :surcharge="surcharge"
            :total="entry.price"
            :currency="currency"
          />
          <span class="chevron" aria-hidden="true">⌄</span>
        </div>
        <trip-direction label="Rückflug" :option="entry.option" />
        <trip-metrics :stay="stay" :travel="entry.keys.travel" />
      </summary>
      <div class="detail-body">
        <div class="details-grid">
          <trip-segments label="Hinflug" :option="outbound" />
          <trip-segments label="Rückflug" :option="entry.option" />
        </div>
        <booking-links :links="links" />
      </div>
    </details>
  `,
};

// The tab `Hinflug zuerst`: outbound flights by city, and the return flights
// of the chosen one.
export default {
  name: 'OutboundFirst',
  components: { CityGroup, PriceBox, ReturnCard },
  props: { rows: Array, groups: Array, pendingGroups: Array, currency: String },
  setup(props) {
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
        'Rückflug',
        'Rückflüge',
      );
      return `${route(outbound)} · ${money(outbound.price, outbound.currency)} Hinflug · ${count} · Preise als Summe zweier Einzeltickets`;
    });
    const bookingUrl = (entry) => {
      const query = new URLSearchParams({
        outbound: selected.value.id,
        return: entry.id,
      });
      return `${currentRun(store).url}/booking?${query}`;
    };
    const optionTitle = (row) =>
      `${dateLabel(row.date)} · ${clocks(row.outbound)}`;
    const outboundPrice = ({ outbound }) =>
      `${money(outbound.price, outbound.currency)} Hinflug`;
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
      optionTitle,
      outboundPrice,
      route,
    };
  },
  template: /* HTML */ `
    <section class="list-panel" aria-labelledby="outbound-heading">
      <h3 id="outbound-heading">Hinflüge</h3>
      <div id="outbounds" class="options">
        <p v-if="!rows.length && !pendingGroups.length" class="muted">
          Keine passenden Hinflüge gefunden.
        </p>
        <city-group
          v-for="group in groups"
          :key="group.key"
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
                <strong>{{ optionTitle(row) }}</strong>
                <price-box
                  :surcharge="row.price - cheapest.get(row.cityKey)"
                  :total="row.price"
                  :currency="currency"
                  prefix="ab "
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
          :city-key="group.key"
          :city="group.city"
          :country="group.country"
          panel="outbound"
        />
      </div>
    </section>
    <section class="list-panel" aria-labelledby="return-heading">
      <h3 id="return-heading">Passende Rückflüge</h3>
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
