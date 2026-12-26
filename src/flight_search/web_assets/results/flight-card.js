import { BookingLinks, TripMetrics, TripSegments } from './trip-parts.js';

// One flight or round trip, with a heading supplied by the caller and, in
// the default slot, what follows the links. The caller names the card with
// `aria-label` or `aria-labelledby`.
export default {
  name: 'FlightCard',
  components: { BookingLinks, TripMetrics, TripSegments },
  props: {
    outbound: Object,
    inbound: Object,
    stay: Number,
    travel: Number,
    // Pairs of [url, label], see BookingLinks.
    links: Array,
    // Optional [outbound day, return day] for the segment headings.
    days: { type: Array, default: () => [] },
  },
  template: /* HTML */ `
    <article class="trip">
      <div class="trip-heading"><slot name="heading" /></div>
      <div class="trip-segments" :class="{ 'two-directions': inbound }">
        <trip-segments label="Outbound" :option="outbound" :day="days[0]" />
        <trip-segments
          v-if="inbound"
          label="Return"
          :option="inbound"
          :day="days[1]"
        />
      </div>
      <div class="trip-footer">
        <trip-metrics v-if="inbound" :stay="stay" :travel="travel" />
        <booking-links :links="links" />
      </div>
      <slot />
    </article>
  `,
};
