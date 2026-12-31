import { computed, ref } from '../vendor/vue.esm-browser.prod.js';
import { openDeepSearch, useStore } from '../store.js';
import { cityName } from '../view-model.js';
import {
  MATRIX_PAGE_SIZE as pageSize,
  MATRIX_PREVIEW_SIZE as previewSize,
  cellLabel,
  matrixAxis,
  matrixCity,
  matrixDates,
  matrixRows,
  overviewReturns,
  showsDatePairs,
  visibleMatrixRows,
  withPossibleColumns,
} from '../matrix.js';
import { dayLabel } from '../format.js';
import PickerField from '../picker/picker-field.js';

const labels = {
  found: 'Checked',
  estimate: 'Estimated',
  empty: 'No flight',
  excluded: 'Excluded',
  failed: 'Request failed',
  uncached: 'Not cached',
};
const variants = [
  { id: 'overview', label: 'Destinations × outbound' },
  { id: 'pairs', label: 'Outbound × return' },
];

export default {
  name: 'PriceMatrix',
  components: { PickerField },
  props: { data: { type: Object, required: true } },
  emits: ['show-city'],
  setup(props) {
    const store = useStore();
    const state = computed(() => store.view.matrix);
    const origin = computed(() => state.value.origin || props.data.origins[0]);
    const roundtrip = computed(() => props.data.mode === 'roundtrip');
    const datePairs = computed(() => showsDatePairs(props.data, state.value));
    // Only the days some flight can take.
    const shown = computed(() =>
      withPossibleColumns(
        matrixAxis(props.data, state.value),
        matrixRows(props.data, origin.value, state.value),
      ),
    );
    const axis = computed(() => shown.value.axis);
    const rows = computed(() => shown.value.rows);
    const offset = computed(() => state.value.page * pageSize);
    const dates = computed(() => matrixDates(axis.value, state.value.page));
    const city = computed(() =>
      matrixCity(props.data, origin.value, state.value),
    );
    const cityOptions = computed(() =>
      props.data.cities.map(({ key, name }) => ({ value: key, label: name })),
    );
    const visibleRows = computed(() =>
      visibleMatrixRows(rows.value, state.value),
    );
    const expanded = ref(null);
    const alternativeDates = computed(() => {
      if (!expanded.value) return null;
      const { key, day } = expanded.value;
      return overviewReturns(props.data, origin.value, key, day);
    });
    const selectVariant = (variant) => {
      if (state.value.variant === variant) return;
      state.value.variant = variant;
      state.value.page = 0;
      expanded.value = null;
    };
    const page = (delta) => {
      state.value.page += delta;
      expanded.value = null;
    };
    const toggleAlternatives = (key, day) => {
      expanded.value =
        expanded.value?.key === key && expanded.value.day === day
          ? null
          : { key, day };
    };
    // Opens the deep search of the date pair of an estimated price.
    const checkPair = (cityKey, depart, ret) =>
      openDeepSearch(store, cityKey, cityName(props.data, cityKey), {
        depart,
        ret,
      });
    const checkable = (cell) => datePairs.value && cell[0] === 'estimate';
    const selectCell = (row, cell, index) => {
      if (checkable(cell)) checkPair(city.value, row.key, dates.value[index]);
      else if (cell[2]?.alternatives.length)
        toggleAlternatives(row.key, dates.value[index]);
    };
    return {
      alternativeDates,
      axis,
      checkable,
      checkPair,
      selectCell,
      city,
      cityOptions,
      datePairs,
      dates,
      expanded,
      labels,
      origin,
      rows,
      offset,
      pageSize,
      page,
      previewSize,
      roundtrip,
      selectVariant,
      state,
      variants,
      visibleRows,
      toggleLabel: computed(() =>
        state.value.showAll
          ? `Show ${previewSize} destinations`
          : `Show all ${rows.value.length} destinations`,
      ),
      selectOrigin: (code) => {
        state.value.origin = code;
        expanded.value = null;
      },
      cityLink: (key) =>
        `#${roundtrip.value ? store.view.tab : 'oneway'}-${encodeURIComponent(key)}`,
      dayLabel,
      cityName: (key) => cityName(props.data, key),
      returnLabel: (cell) => dayLabel(props.data.axis.ret[cell[2].return]),
      cellLabel: (cell) => cellLabel(cell, props.data.currency),
    };
  },
  template: /* HTML */ `
    <section class="price-matrix" aria-labelledby="matrix-title">
      <h3 id="matrix-title">Price matrix</h3>
      <div class="matrix-controls">
        <picker-field
          single
          label="Departure airport"
          :options="data.origins"
          :model-value="origin"
          @update:model-value="selectOrigin"
        />
        <div
          v-if="roundtrip"
          class="tabs"
          role="group"
          aria-label="Matrix view"
        >
          <button
            v-for="variant in variants"
            :key="variant.id"
            class="tab"
            type="button"
            :aria-pressed="state.variant === variant.id"
            @click="selectVariant(variant.id)"
          >
            {{ variant.label }}
          </button>
        </div>
        <picker-field
          v-if="datePairs"
          single
          label="Destination city"
          :options="cityOptions"
          :model-value="city"
          @update:model-value="(key) => (state.city = key)"
        />
        <label v-if="!datePairs" class="check"
          ><input v-model="state.showEmpty" type="checkbox" /> Show destinations
          without flights</label
        >
        <div class="matrix-pages">
          <button
            class="outline"
            type="button"
            :disabled="state.page === 0"
            @click="page(-1)"
          >
            Back
          </button>
          <button
            class="outline"
            type="button"
            :disabled="offset + pageSize >= axis.length"
            @click="page(1)"
          >
            Next
          </button>
        </div>
      </div>
      <div
        class="matrix-scroll"
        tabindex="0"
        role="region"
        aria-labelledby="matrix-title"
      >
        <table class="matrix-table" aria-labelledby="matrix-title">
          <thead>
            <tr>
              <th scope="col">
                {{ datePairs ? 'Outbound / return' : 'Destination' }}
              </th>
              <th v-for="day in dates" :key="day" scope="col">
                <time :datetime="day">{{ dayLabel(day) }}</time>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in visibleRows" :key="row.key">
              <th scope="row">
                <time v-if="datePairs" :datetime="row.key"
                  >{{ dayLabel(row.key) }}</time
                >
                <a
                  v-else-if="row.city.rows.length || data.pending?.[row.key]"
                  :href="cityLink(row.key)"
                  @click.prevent="$emit('show-city', row.key)"
                  >{{ row.city.name }}</a
                >
                <span v-else>{{ row.city.name }}</span>
              </th>
              <td
                v-for="(cell, index) in row.cells"
                :key="dates[index]"
                :class="'matrix-' + cell[0]"
                :title="labels[cell[0]]"
                @click="selectCell(row, cell, index)"
              >
                <button
                  v-if="checkable(cell)"
                  type="button"
                  class="matrix-cell-button"
                  aria-haspopup="dialog"
                >
                  {{ cellLabel(cell) }}
                </button>
                <button
                  v-else-if="cell[2]?.alternatives.length"
                  type="button"
                  class="matrix-cell-button"
                  :aria-expanded="expanded?.key === row.key && expanded.day === dates[index]"
                  aria-controls="matrix-alternatives"
                >
                  {{ cellLabel(cell) }}
                  <small>Return {{ returnLabel(cell) }}</small>
                </button>
                <template v-else>
                  {{ cellLabel(cell) }}
                  <small v-if="cell[2]">Return {{ returnLabel(cell) }}</small>
                </template>
              </td>
            </tr>
            <tr v-if="!visibleRows.length">
              <td :colspan="dates.length + 1">No results</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div
        v-if="alternativeDates"
        id="matrix-alternatives"
        class="matrix-alternatives"
      >
        <strong
          >More return days · {{ cityName(expanded.key) }} · Outbound {{
          dayLabel(expanded.day) }}</strong
        >
        <ul>
          <li
            v-for="{ day, cell } in alternativeDates.alternatives"
            :key="day"
            :class="'matrix-' + cell[0]"
          >
            {{ dayLabel(day) }} · {{ cellLabel(cell) }}
            <button
              v-if="cell[0] === 'estimate'"
              type="button"
              class="matrix-cell-button"
              aria-haspopup="dialog"
              @click="checkPair(expanded.key, expanded.day, day)"
            >
              check
            </button>
          </li>
        </ul>
      </div>
      <button
        class="outline matrix-toggle"
        v-if="!datePairs && rows.length > previewSize"
        type="button"
        @click="state.showAll = !state.showAll"
      >
        {{ toggleLabel }}
      </button>
    </section>
  `,
};
