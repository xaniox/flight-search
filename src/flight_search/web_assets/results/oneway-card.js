import FlightCard from './flight-card.js';
import { countLabel, dateLabel, money } from '../format.js';

export default {
  name: 'OnewayCard',
  components: { FlightCard },
  props: { row: Object },
  setup() {
    return { countLabel, dateLabel, money };
  },
  template: /* HTML */ `
    <flight-card
      :outbound="row.option"
      :links="[[row.option.booking_url, 'Hinflug']]"
    >
      <template #heading>
        <strong>{{ dateLabel(row.date) }}</strong>
        <small>{{ countLabel(row.keys.stops, 'Stopp', 'Stopps') }}</small>
        <strong class="price">
          {{ money(row.keys.price, row.option.currency) }}
        </strong>
      </template>
    </flight-card>
  `,
};
