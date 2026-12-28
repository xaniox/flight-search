import { computed, ref } from '../vendor/vue.esm-browser.prod.js';
import {
  bookingLink,
  chooseFlight,
  combinationFlightId,
  comparisonTarget,
  currentRun,
  isChecked,
  linkedParty,
  openMarketCompare,
  useStore,
} from '../store.js';
import { combinationGrid, combinationLayout } from '../matrix.js';
import {
  atCheapest,
  countLabel,
  dateRange,
  money,
  priceRange,
} from '../format.js';
import { cardTarget } from '../refresh-marks.js';
import FlightCard from './flight-card.js';
import {
  CombinationList,
  CombinationMatrix,
  departure,
  mixedSides,
} from './combinations.js';
import { PriceBox } from './trip-parts.js';
import { keepInPlace, useNarrow } from './viewport.js';

// The card of one date pair of `Complete pairs`: the shown combination, at
// first the first of the sort, and below it every combination of the date
// pair as a matrix or a list.
export default {
  name: 'PairCard',
  components: { CombinationList, CombinationMatrix, FlightCard, PriceBox },
  props: { row: Object, currency: String },
  setup(props) {
    const store = useStore();
    const narrow = useNarrow();
    // The choice lives in the view, so it stays when the card moves into or
    // out of the fold and is drawn anew.
    const state = computed(
      () =>
        store.view.combinations[props.row.id] ?? { open: false, chosen: null },
    );
    const remember = (change) => {
      store.view.combinations[props.row.id] = { ...state.value, ...change };
    };
    const combinations = computed(() => props.row.combinations);
    const chosen = computed(
      () =>
        combinations.value.find((each) => each.id === state.value.chosen) ??
        combinations.value[0],
    );
    const prices = computed(() =>
      combinations.value.map((each) => each.keys.price),
    );
    const minimum = computed(() => Math.min(...prices.value));
    // Confirmed pairs the run lists no combination of are no grid of
    // flights: they are chosen from the list, each with its own links.
    const confirmedOnly = computed(() => Boolean(combinations.value[0].pair));
    const grid = computed(() => combinationGrid(combinations.value));
    const layout = computed(() =>
      confirmedOnly.value
        ? 'list'
        : combinationLayout(grid.value, narrow.value),
    );
    const sides = computed(() => mixedSides(combinations.value));
    const announcement = ref('');

    const card = computed(() => {
      const { row } = props;
      const shown = chosen.value;
      const { pair } = shown;
      return {
        dates: dateRange(row.depart, row.ret),
        refresh: pair
          ? null
          : cardTarget(currentRun(store).data, row.cityKey, row.id),
        facts: `${countLabel(row.nights, 'night', 'nights')} · ${countLabel(shown.keys.stops, 'stop', 'stops')}`,
        links: pair
          ? [
              [pair.outbound_url, 'Outbound'],
              [pair.return_url, 'Return'],
              [pair.booking_url, 'Round trip'],
            ]
          : [
              [shown.outbound.booking_url, 'Outbound'],
              [shown.inbound.booking_url, 'Return'],
              [
                bookingLink(
                  currentRun(store).url,
                  shown.outboundId,
                  shown.returnId,
                ),
                'Round trip',
              ],
            ],
      };
    });
    const summary = computed(() => {
      const cheapest = prices.value.filter((price) =>
        atCheapest(price - minimum.value),
      ).length;
      const range = priceRange(
        minimum.value,
        Math.max(...prices.value),
        props.currency,
      );
      return [
        `${combinations.value.length} combinations on this date pair`,
        range,
        ...(cheapest > 1 ? [`${cheapest} cheapest`] : []),
      ].join(' · ');
    });
    const compare = () =>
      openMarketCompare(store, comparisonTarget(chosen.value));
    return {
      announcement,
      compare,
      card,
      party: () => linkedParty(store, props.row.id),
      pressed: (combination) =>
        isChecked(store, combinationFlightId(combination)),
      choosable: computed(() => combinations.value.length > 1),
      chosen,
      grid,
      layout,
      minimum,
      sides,
      state,
      summary,
      label: computed(
        () => `Combinations ${dateRange(props.row.depart, props.row.ret)}`,
      ),
      toggle: (event) => remember({ open: event.target.open }),
      // The card above the clicked combination changes; the combination
      // stays in place, and the live region says what the card shows now.
      choose(combination, event) {
        const { outbound, inbound } = sides.value;
        announcement.value = `Showing outbound ${departure(combination.outbound, outbound)} · return ${departure(combination.inbound, inbound)} · ${money(combination.keys.price, props.currency)}`;
        return keepInPlace(event?.currentTarget, () => {
          remember({ chosen: combination.id });
          chooseFlight(store, combinationFlightId(combination));
        });
      },
    };
  },
  template: /* HTML */ `
    <flight-card
      :id="'result-flight-' + row.id"
      :aria-label="card.dates"
      :outbound="chosen.outbound"
      :inbound="chosen.inbound"
      :stay="chosen.stay_minutes"
      :travel="chosen.keys.travel"
      :links="card.links"
    >
      <template #heading>
        <strong>{{ card.dates }}</strong>
        <small>{{ card.facts }}</small>
        <small v-if="party()">{{ party() }}</small>
        <price-box
          :total="chosen.keys.price"
          :surcharge="chosen.keys.price - minimum"
          :currency="currency"
          :stale="chosen.stale"
          :fetched-at="chosen.fetched_at"
          :refresh="card.refresh"
          :was="chosen.was"
        />
        <button class="outline compare-btn" type="button" @click.stop="compare">
          Compare markets
        </button>
      </template>
      <details
        v-if="choosable"
        class="combinations"
        :open="state.open"
        @toggle="toggle"
      >
        <summary>{{ summary }}</summary>
        <p class="combo-note">
          Price: outbound and return together, as two one-way tickets · same
          price: fewer stops, then shorter, then earlier first
        </p>
        <combination-matrix
          v-if="layout === 'matrix'"
          :grid="grid"
          :sides="sides"
          :shown="chosen"
          :pressed="pressed"
          :currency="currency"
          :label="label"
          @choose="choose"
        />
        <combination-list
          v-else
          :combinations="row.combinations"
          :sides="sides"
          :minimum="minimum"
          :shown="chosen"
          :pressed="pressed"
          :currency="currency"
          :label="label"
          @choose="choose"
        />
      </details>
      <p class="sr-only" aria-live="polite">{{ announcement }}</p>
    </flight-card>
  `,
};
