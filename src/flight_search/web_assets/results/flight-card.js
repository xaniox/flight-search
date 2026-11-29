import { BookingLinks, TripMetrics, TripSegments } from './trip-parts.js';

// One round trip as a card. The slot `heading` fills its heading; the
// segments of both directions, the metrics and the booking links follow.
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
      <div class="trip-segments">
        <trip-segments label="Hinflug" :option="outbound" />
        <trip-segments label="Rückflug" :option="inbound" />
      </div>
      <div class="trip-footer">
        <trip-metrics :stay="stay" :travel="travel" />
        <booking-links :links="links" />
      </div>
    </article>
  `,
};
