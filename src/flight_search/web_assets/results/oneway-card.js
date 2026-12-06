import FlightCard from './flight-card.js';
import { openMarketCompare, useStore } from '../store.js';
import { countLabel, dateLabel, money } from '../format.js';

export default {
  name: 'OnewayCard',
  components: { FlightCard },
  props: { row: Object },
  setup(props) {
    const store = useStore();
    return {
      countLabel,
      dateLabel,
      money,
      compare: () =>
        openMarketCompare(store, { kind: 'oneway', row: props.row.id }),
    };
  },
  template: /* HTML */ `
    <flight-card
      :outbound="row.option"
      :links="[[row.option.booking_url, 'Outbound']]"
    >
      <template #heading>
        <strong>{{ dateLabel(row.date) }}</strong>
        <small>{{ countLabel(row.keys.stops, 'stop', 'stops') }}</small>
        <strong class="price">
          {{ money(row.keys.price, row.option.currency) }}
        </strong>
        <button class="outline compare-btn" type="button" @click.stop="compare">
          Compare markets
        </button>
      </template>
    </flight-card>
  `,
};
