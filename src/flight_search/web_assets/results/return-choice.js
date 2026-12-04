import { computed } from '../vendor/vue.esm-browser.prod.js';
import { countLabel, money } from '../format.js';
import FlightCard from './flight-card.js';
import FlightOption from './flight-option.js';

// The return flights of the chosen outbound flight and the combination of
// the chosen return flight with it, `#combination`.
export default {
  name: 'ReturnChoice',
  components: { FlightCard, FlightOption },
  props: {
    // The row of the chosen outbound flight.
    row: Object,
    // `{ entries, cheapest }`, see returnEntries.
    returns: Object,
    // The entry of the chosen return flight.
    chosen: Object,
    currency: String,
    bookingUrl: String,
    // The line naming the return flights and the chosen outbound flight.
    context: String,
  },
  emits: ['choose'],
  setup(props) {
    const links = computed(() => [
      [props.row.outbound.booking_url, 'Outbound'],
      [props.chosen.option.booking_url, 'Return'],
      [props.bookingUrl, 'Round trip'],
    ]);
    return { links, countLabel, money };
  },
  template: /* HTML */ `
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
        :pressed="entry.id === chosen?.id"
        @select="$emit('choose', entry)"
      />
    </div>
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
        <strong class="price">{{ money(chosen.keys.price, currency) }}</strong>
      </template>
    </flight-card>
  `,
};
