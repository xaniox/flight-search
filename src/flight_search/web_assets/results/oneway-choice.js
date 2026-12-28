import { computed } from '../vendor/vue.esm-browser.prod.js';
import { chooseFlight, isChecked, useStore } from '../store.js';
import FlightOption from './flight-option.js';
import OnewayCard from './oneway-card.js';
import { keepInPlace } from './viewport.js';

export default {
  name: 'OnewayChoice',
  components: { FlightOption, OnewayCard },
  props: { rows: Array, cityKey: String, cheapest: Number },
  setup(props) {
    const store = useStore();
    const shown = computed(() => {
      const id = store.view.combinations[props.cityKey]?.chosen;
      return props.rows.find((row) => row.id === id) ?? props.rows[0];
    });
    return {
      shown,
      pressed: (row) => isChecked(store, row.id),
      // On a narrow window the card above the clicked flight changes.
      choose(row, event) {
        return keepInPlace(event.currentTarget, () => {
          store.view.combinations[props.cityKey] = { chosen: row.id };
          chooseFlight(store, row.id);
        });
      },
    };
  },
  template: /* HTML */ `
    <div class="oneway-choice">
      <oneway-card class="oneway-detail" :row="shown" />
      <div
        class="group-list oneway-options"
        role="group"
        aria-label="Choose a flight"
      >
        <flight-option
          v-for="row in rows"
          :key="row.id"
          :option="row.option"
          :day="row.date"
          :total="row.price"
          :surcharge="row.price - cheapest"
          :currency="row.option.currency"
          :stale="row.option.stale"
          :fetched-at="row.option.fetched_at"
          :pressed="pressed(row)"
          :shown="row.id === shown.id"
          @select="choose(row, $event)"
        />
      </div>
    </div>
  `,
};
