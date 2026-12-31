import { computed } from '../vendor/vue.esm-browser.prod.js';
import {
  currentRun,
  isChecked,
  openMarketCompare,
  useStore,
} from '../store.js';
import { countLabel } from '../format.js';
import { cardTarget } from '../refresh-marks.js';
import { datePairId } from '../view-model.js';
import FlightCard from './flight-card.js';
import FlightOption from './flight-option.js';
import { PriceBox } from './trip-parts.js';

// The shown combination, `#combination`, and below it, under the heading in
// the slot, the return flights of its outbound flight.
export default {
  name: 'ReturnChoice',
  components: { FlightCard, FlightOption, PriceBox },
  props: {
    // The row of the shown outbound flight.
    row: Object,
    // `{ entries, cheapest }`, see returnEntries.
    returns: Object,
    // The entry of the shown return flight.
    chosen: Object,
    currency: String,
    bookingUrl: String,
    // The line naming the return flights and the shown outbound flight.
    context: String,
  },
  emits: ['choose'],
  setup(props) {
    const store = useStore();
    const links = computed(() => [
      [props.row.outbound.booking_url, 'Outbound'],
      [props.chosen.option.booking_url, 'Return'],
      [props.bookingUrl, 'Round trip'],
    ]);
    return {
      links,
      countLabel,
      pressed: ({ id }) => isChecked(store, id),
      refresh: ({ date }) =>
        cardTarget(
          currentRun(store).data,
          props.row.cityKey,
          datePairId(props.row.cityKey, props.row.date, date),
        ),
      compare: () =>
        openMarketCompare(store, {
          kind: 'combination',
          outbound: props.row.id,
          return: props.chosen.id,
        }),
    };
  },
  template: /* HTML */ `
    <flight-card
      v-if="chosen"
      id="combination"
      class="combination"
      aria-labelledby="combination-heading"
      :outbound="row.outbound"
      :inbound="chosen.option"
      :stay="chosen.stay_minutes"
      :travel="chosen.keys.travel"
      :days="[row.date, chosen.date]"
      :links="links"
    >
      <template #heading>
        <strong id="combination-heading">Your combination</strong>
        <small>{{ countLabel(chosen.keys.stops, 'stop', 'stops') }}</small>
        <price-box
          :total="chosen.keys.price"
          :surcharge="chosen.option.price - returns.cheapest"
          :currency="currency"
          :stale="chosen.stale"
          :fetched-at="chosen.fetched_at"
          :refresh="refresh(chosen)"
          :was="chosen.was"
        />
        <button class="outline compare-btn" type="button" @click.stop="compare">
          Compare markets
        </button>
      </template>
    </flight-card>
    <slot />
    <p class="muted selected-context" id="selected-context">{{ context }}</p>
    <p class="col-note">
      Price: outbound and return together, as two one-way tickets · below: extra
      over the cheapest return
    </p>
    <div id="returns" class="options">
      <flight-option
        v-for="entry in returns.entries"
        :key="entry.id"
        :option="entry.option"
        :day="entry.date"
        :total="entry.keys.price"
        :surcharge="entry.option.price - returns.cheapest"
        :currency="currency"
        ticket="return"
        :stale="entry.stale"
        :fetched-at="entry.fetched_at"
        :refresh="refresh(entry)"
        :was="entry.was"
        :pressed="pressed(entry)"
        :shown="entry.id === chosen?.id"
        @select="$emit('choose', entry, $event)"
      />
    </div>
  `,
};
