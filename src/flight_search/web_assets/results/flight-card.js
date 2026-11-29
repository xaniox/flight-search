import { BookingLinks, TripMetrics, TripSegments } from './trip-parts.js';

// One flight or round trip, with a heading supplied by the caller.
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
  },
  template: /* HTML */ `
    <article class="trip">
      <div class="trip-heading"><slot name="heading" /></div>
      <div class="trip-segments" :class="{ 'two-directions': inbound }">
        <trip-segments label="Hinflug" :option="outbound" />
        <trip-segments v-if="inbound" label="Rückflug" :option="inbound" />
      </div>
      <div class="trip-footer">
        <trip-metrics v-if="inbound" :stay="stay" :travel="travel" />
        <booking-links :links="links" />
      </div>
    </article>
  `,
};
