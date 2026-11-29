import { computed } from '../vendor/vue.esm-browser.prod.js';
import { dateLabel, money, segmentCount } from './format.js';
import {
  BookingLinks,
  TripDirection,
  TripMetrics,
  TripSegments,
} from './trip-parts.js';

export default {
  name: 'PairCard',
  components: { BookingLinks, TripDirection, TripMetrics, TripSegments },
  props: { row: Object },
  setup(props) {
    const card = computed(() => {
      const { pair } = props.row;
      return {
        dates: `${dateLabel(pair.depart_date)} – ${dateLabel(pair.return_date)}`,
        facts: `${pair.nights} Nächte · ${segmentCount(pair.outbound, pair.return)}`,
        total: money(pair.total, pair.currency),
        links: [
          [pair.booking_url, 'Reise bei Google Flights öffnen'],
          [pair.outbound_url, 'Hinflug öffnen'],
          [pair.return_url, 'Rückflug öffnen'],
        ],
      };
    });
    return { card };
  },
  template: /* HTML */ `
    <details class="trip">
      <summary>
        <div class="trip-heading">
          <strong>{{ card.dates }}</strong>
          <small>{{ card.facts }}</small>
          <strong class="price">{{ card.total }}</strong>
          <span class="chevron" aria-hidden="true">⌄</span>
        </div>
        <trip-direction label="Hinflug" :option="row.pair.outbound" />
        <trip-direction label="Rückflug" :option="row.pair.return" />
        <trip-metrics :stay="row.pair.stay_minutes" :travel="row.keys.travel" />
      </summary>
      <div class="detail-body">
        <div class="details-grid">
          <trip-segments label="Hinflug" :option="row.pair.outbound" />
          <trip-segments label="Rückflug" :option="row.pair.return" />
        </div>
        <booking-links :links="card.links" />
      </div>
    </details>
  `,
};
