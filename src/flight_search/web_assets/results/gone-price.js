import { dateRange, dayLabel, localTime } from '../format.js';
import { PriceWas, airportsOf } from './trip-parts.js';

// The placeholder of a one-way flight or a date pair that a refresh no longer
// found; it stays until the next search.
export default {
  name: 'GonePrice',
  components: { PriceWas },
  // `gone`: a placeholder of the city in the result.
  props: { gone: Object, currency: String },
  setup(props) {
    return {
      what() {
        const { date, flight, depart, return: ret } = props.gone;
        return flight
          ? `${dayLabel(date)} · ${localTime(flight.departure)} ${airportsOf(flight)}`
          : dateRange(depart, ret);
      },
    };
  },
  template: /* HTML */ `
    <p class="gone-price">
      <strong>{{ what() }}</strong>
      <span
        >No longer offered after the refresh ·
        <price-was :price="gone.was" :currency="currency" /> · removed at the
        next search</span
      >
    </p>
  `,
};
