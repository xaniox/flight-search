import { computed } from '../vendor/vue.esm-browser.prod.js';
import FlightCard from './flight-card.js';
import { dateLabel, money, segmentCount } from './format.js';

export default {
  name: 'PairCard',
  components: { FlightCard },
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
    <flight-card
      :outbound="row.pair.outbound"
      :inbound="row.pair.return"
      outbound-line
      :stay="row.pair.stay_minutes"
      :travel="row.keys.travel"
      :links="card.links"
    >
      <template #heading>
        <strong>{{ card.dates }}</strong>
        <small>{{ card.facts }}</small>
        <strong class="price">{{ card.total }}</strong>
      </template>
    </flight-card>
  `,
};
