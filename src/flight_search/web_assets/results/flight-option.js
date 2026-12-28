import {
  dateLabel,
  dayLabel,
  daysLater,
  flightNumbers,
  localTime,
  money,
} from '../format.js';
import CardRefresh from './card-refresh.js';
import { PriceAge, PriceAmount, PriceMark, RouteLine } from './trip-parts.js';

// A selectable flight with its day, times, price and connections. In a
// round trip the one-way ticket price sits below the combined price.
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
    // `outbound` or `return` when the price above includes both tickets.
    ticket: String,
    // Whether the address names the flight, and whether the page shows it.
    pressed: Boolean,
    shown: Boolean,
    party: String,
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
      shownDay: () => (props.ticket ? dayLabel : dateLabel)(props.day),
      localTime,
      later: () => daysLater(props.option.departure, props.option.arrival),
      numbers: () => flightNumbers(props.option),
      ticketPrice: () => money(props.option.price, props.option.currency),
    };
  },
  template: /* HTML */ `
    <div class="flight-option">
      <button
        class="option"
        type="button"
        :aria-pressed="String(pressed)"
        :aria-current="String(shown)"
        @click="$emit('select', $event)"
      >
        <span class="check-box" aria-hidden="true"></span>
        <span class="top">
          <strong class="when"
            >{{ shownDay() }} ·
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
        <small
          ><template v-if="ticket">{{ ticketPrice() }} {{ ticket }} · </template
          >{{ numbers() }}</small
        >
        <small v-if="party">{{ party }}</small>
      </button>
      <card-refresh
        v-if="stale && refresh"
        :target="refresh"
        :fetched-at="fetchedAt"
      />
    </div>
  `,
};
