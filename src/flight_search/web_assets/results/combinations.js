import { localTime, money, staleLabel } from '../format.js';
import { cellLabel } from '../matrix.js';
import {
  ConnectionMarks,
  FlightBrief,
  PriceBox,
  airportsOf,
} from './trip-parts.js';

// Whether the flights of one side differ in their airports.
const mixed = (options) => new Set(options.map(airportsOf)).size > 1;

// Which sides of a date pair's combinations differ in their airports:
// `{ outbound, inbound }`. Where one does, its flights name them.
export function mixedSides(combinations) {
  return {
    outbound: mixed(combinations.map((each) => each.outbound)),
    inbound: mixed(combinations.map((each) => each.inbound)),
  };
}

// The departure of a flight, `18:40`, after `FRA → CIA` where its side
// differs in airports.
export function departure(option, airports) {
  const time = localTime(option.departure);
  return airports ? `${airportsOf(option)} ${time}` : time;
}

// What a combination is called for a screen reader: `Outbound 11:05, return
// 08:25: €297`, with the airports of a side that differs in them, the price
// before a refresh, `was €303`, and for a stale price what its age mark says (docs/behaviour.md, Results).
function combinationName(combination, sides, currency) {
  const name = `Outbound ${departure(combination.outbound, sides.outbound)}, return ${departure(combination.inbound, sides.inbound)}: ${money(combination.keys.price, currency)}`;
  return [
    combination.was == null
      ? name
      : `${name}, was ${money(combination.was, currency)}`,
    ...(combination.stale
      ? [staleLabel(combination.fetched_at, new Date())]
      : []),
  ].join('. ');
}

// The combinations of a date pair as outbound flights by return flights,
// each combination a button that emits `choose(combination, event)`.
export const CombinationMatrix = {
  name: 'CombinationMatrix',
  components: { FlightBrief, PriceBox },
  props: {
    grid: Object,
    // See mixedSides.
    sides: Object,
    // The combination the card shows, and whether the address names one.
    shown: Object,
    pressed: Function,
    currency: String,
    label: String,
  },
  emits: ['choose'],
  setup(props) {
    return {
      cellLabel,
      name: (combination) =>
        combinationName(combination, props.sides, props.currency),
    };
  },
  template: /* HTML */ `
    <div class="matrix-scroll">
      <table class="matrix-table combo-matrix" :aria-label="label">
        <thead>
          <tr>
            <th scope="col" class="corner">Outbound ↓ · Return →</th>
            <th v-for="flight in grid.returns" :key="flight.id" scope="col">
              <flight-brief :option="flight.option" :airports="sides.inbound" />
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, index) in grid.rows" :key="row.key">
            <th scope="row">
              <flight-brief
                :option="grid.outbounds[index].option"
                :airports="sides.outbound"
              />
            </th>
            <td
              v-for="(cell, column) in row.cells"
              :key="grid.returns[column].id"
              :class="{ 'matrix-empty': !cell[2] }"
            >
              <button
                v-if="cell[2]"
                class="combo-cell"
                type="button"
                :aria-pressed="String(pressed(cell[2]))"
                :aria-current="String(cell[2].id === shown.id)"
                :aria-label="name(cell[2])"
                @click="$emit('choose', cell[2], $event)"
              >
                <span class="check-box" aria-hidden="true"></span>
                <price-box
                  :total="cell[1]"
                  :surcharge="cell[1] - grid.minimum"
                  :currency="currency"
                  :stale="cell[2].stale"
                  :fetched-at="cell[2].fetched_at"
                  :was="cell[2].was"
                />
              </button>
              <template v-else>{{ cellLabel(cell, currency) }}</template>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  `,
};

// The combinations of a date pair as a list in the order of the sort, for a
// narrow window or more flights than the matrix holds.
export const CombinationList = {
  name: 'CombinationList',
  components: { ConnectionMarks, PriceBox },
  props: {
    combinations: Array,
    // See mixedSides.
    sides: Object,
    minimum: Number,
    // The combination the card shows, and whether the address names one.
    shown: Object,
    pressed: Function,
    currency: String,
    label: String,
  },
  emits: ['choose'],
  setup(props) {
    // Each leg with the departure it names.
    const legs = (combination) => [
      ['Outbound', combination.outbound, props.sides.outbound],
      ['Return', combination.inbound, props.sides.inbound],
    ];
    return { legs, departure };
  },
  template: /* HTML */ `
    <ol class="combo-list" role="list" :aria-label="label">
      <li v-for="combination in combinations" :key="combination.id">
        <button
          class="combo-row"
          type="button"
          :aria-pressed="String(pressed(combination))"
          :aria-current="String(combination.id === shown.id)"
          @click="$emit('choose', combination, $event)"
        >
          <span class="check-box" aria-hidden="true"></span>
          <span class="legs">
            <span
              v-for="[word, option, airports] in legs(combination)"
              :key="word"
              class="leg"
              ><b>{{ word }}</b
              ><span
                ><span class="clock">{{ departure(option, airports) }}</span> ·
                <connection-marks :option="option" /></span
            ></span>
          </span>
          <price-box
            :total="combination.keys.price"
            :surcharge="combination.keys.price - minimum"
            :currency="currency"
            :stale="combination.stale"
            :fetched-at="combination.fetched_at"
            :was="combination.was"
          />
        </button>
      </li>
    </ol>
  `,
};
