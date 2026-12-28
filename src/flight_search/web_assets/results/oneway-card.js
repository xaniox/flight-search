import FlightCard from './flight-card.js';
import {
  currentRun,
  linkedParty,
  openMarketCompare,
  useStore,
} from '../store.js';
import { countLabel, dateLabel } from '../format.js';
import { cardTarget } from '../refresh-marks.js';
import { PriceBox } from './trip-parts.js';

export default {
  name: 'OnewayCard',
  components: { FlightCard, PriceBox },
  props: { row: Object },
  setup(props) {
    const store = useStore();
    return {
      countLabel,
      dateLabel,
      party: () => linkedParty(store, props.row.id),
      refresh: () =>
        cardTarget(currentRun(store).data, props.row.cityKey, props.row.id),
      compare: () =>
        openMarketCompare(store, { kind: 'oneway', row: props.row.id }),
    };
  },
  template: /* HTML */ `
    <flight-card
      :id="'result-flight-' + row.id"
      :aria-label="dateLabel(row.date)"
      :outbound="row.option"
      :links="[[row.option.booking_url, 'Outbound']]"
    >
      <template #heading>
        <strong>{{ dateLabel(row.date) }}</strong>
        <small>{{ countLabel(row.keys.stops, 'stop', 'stops') }}</small>
        <small v-if="party()">{{ party() }}</small>
        <price-box
          class="price-alone"
          :total="row.keys.price"
          :currency="row.option.currency"
          :stale="row.option.stale"
          :fetched-at="row.option.fetched_at"
          :refresh="refresh()"
          :was="row.was"
        />
        <button class="outline compare-btn" type="button" @click.stop="compare">
          Compare markets
        </button>
      </template>
    </flight-card>
  `,
};
