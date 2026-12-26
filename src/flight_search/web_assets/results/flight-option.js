import {
  dayLabel,
  daysLater,
  flightNumbers,
  localTime,
  money,
} from '../format.js';
import CardRefresh from './card-refresh.js';
import { PriceAge, PriceAmount, PriceMark, RouteLine } from './trip-parts.js';

// A selectable flight of `Outbound first`, the same in both columns: day and
// times, the price with `cheapest` or its surcharge, the route with its
// connections, and the price of the one-way ticket with the flight numbers.
// The mark that refreshes a stale price is a button of its own beside that of
// the flight, as a button cannot hold another one.
export default {
  name: 'FlightOption',
  components: { CardRefresh, PriceAge, PriceAmount, PriceMark, RouteLine },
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
    // See cardTarget.
    refresh: Object,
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
    <div class="flight-option">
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
          <span class="price-line"
            ><price-amount
              :total="total"
              :currency="currency"
              :prefix="prefix"
              :was="was"
          /></span>
        </span>
        <span class="marks"
          ><price-mark :surcharge="surcharge" :currency="currency" /><price-age
            v-if="stale && !refresh"
            :fetched-at="fetchedAt"
        /></span>
        <route-line :option="option" />
        <small>{{ single() }}</small>
      </button>
      <card-refresh
        v-if="stale && refresh"
        :target="refresh"
        :fetched-at="fetchedAt"
      />
    </div>
  `,
};
