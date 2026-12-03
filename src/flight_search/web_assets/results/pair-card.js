import { computed } from '../vendor/vue.esm-browser.prod.js';
import FlightCard from './flight-card.js';
import { countLabel, dateRange, money } from '../format.js';

export default {
  name: 'PairCard',
  components: { FlightCard },
  props: { row: Object },
  setup(props) {
    const card = computed(() => {
      const { pair } = props.row;
      return {
        dates: dateRange(pair.depart_date, pair.return_date),
        facts: `${countLabel(pair.nights, 'night', 'nights')} · ${countLabel(props.row.keys.stops, 'stop', 'stops')}`,
        total: money(pair.total, pair.currency),
        links: [
          [pair.outbound_url, 'Outbound'],
          [pair.return_url, 'Return'],
          [pair.booking_url, 'Round trip'],
        ],
      };
    });
    return { card };
  },
  template: /* HTML */ `
    <flight-card
      :outbound="row.pair.outbound"
      :inbound="row.pair.return"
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
