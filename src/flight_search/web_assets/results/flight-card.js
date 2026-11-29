import {
  BookingLinks,
  TripDirection,
  TripMetrics,
  TripSegments,
} from './trip-parts.js';

// One round trip as a card. The slot `heading` fills its heading; the
// segments of both directions and the booking links sit in its fold.
export default {
  name: 'FlightCard',
  components: { BookingLinks, TripDirection, TripMetrics, TripSegments },
  props: {
    outbound: Object,
    inbound: Object,
    // Whether the summary shows the outbound line next to the return line.
    outboundLine: Boolean,
    stay: Number,
    travel: Number,
    // Pairs of [url, label], see BookingLinks.
    links: Array,
  },
  template: /* HTML */ `
    <details class="trip">
      <summary>
        <div class="trip-heading">
          <slot name="heading" />
          <span class="chevron" aria-hidden="true">⌄</span>
        </div>
        <trip-direction
          v-if="outboundLine"
          label="Hinflug"
          :option="outbound"
        />
        <trip-direction label="Rückflug" :option="inbound" />
        <trip-metrics :stay="stay" :travel="travel" />
      </summary>
      <div class="detail-body">
        <div class="details-grid">
          <trip-segments label="Hinflug" :option="outbound" />
          <trip-segments label="Rückflug" :option="inbound" />
        </div>
        <booking-links :links="links" />
      </div>
    </details>
  `,
};
