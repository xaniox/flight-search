import {
  dayLabel,
  daysLater,
  flightNumbers,
  localTime,
  money,
} from '../format.js';
import { PriceBox, RouteLine } from './trip-parts.js';

// A selectable flight of `Outbound first`, the same in both columns: day and
// times, the price with `cheapest` or its surcharge, the route with its
// connections, and the price of the one-way ticket with the flight numbers.
export default {
  name: 'FlightOption',
  components: { PriceBox, RouteLine },
  props: {
    option: Object,
    day: String,
    total: Number,
    surcharge: Number,
    currency: String,
    // `from ` for an outbound flight, whose total is the cheapest round trip.
    prefix: { type: String, default: '' },
    // `outbound` or `return`
    ticket: String,
    pressed: Boolean,
    // The age of the round trip whose price `total` is, from the view model.
    stale: Boolean,
    fetchedAt: String,
    was: Number,
  },
  emits: ['select'],
  setup(props) {
    return {
      dayLabel,
      localTime,
      later: () => daysLater(props.option.departure, props.option.arrival),
      single: () =>
        `${money(props.option.price, props.option.currency)} ${props.ticket} · ${flightNumbers(props.option)}`,
    };
  },
  template: /* HTML */ `
    <button
      class="option"
      type="button"
      :aria-pressed="String(pressed)"
      @click="$emit('select', $event)"
    >
      <span class="check-box" aria-hidden="true"></span>
      <span class="top">
        <strong class="when"
          >{{ dayLabel(day) }} ·
          <span class="clock"
            >{{ localTime(option.departure) }} – {{ localTime(option.arrival)
            }}<sup v-if="later()" class="days">+{{ later() }}</sup></span
          ></strong
        >
        <price-box
          :surcharge="surcharge"
          :total="total"
          :currency="currency"
          :prefix="prefix"
          :stale="stale"
          :fetched-at="fetchedAt"
          :was="was"
          age-in-marks
        />
      </span>
      <route-line :option="option" />
      <small>{{ single() }}</small>
    </button>
  `,
};
