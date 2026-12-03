import { computed, ref } from '../vendor/vue.esm-browser.prod.js';
import { openDeepSearch, useStore } from '../store.js';
import {
  MATRIX_PAGE_SIZE as pageSize,
  MATRIX_PREVIEW_SIZE as previewSize,
  cityName,
  matrixAxis,
  matrixCity,
  matrixDates,
  matrixRows,
  overviewReturns,
  showsDatePairs,
  visibleMatrixRows,
} from '../view-model.js';
import { money } from './format.js';

const dateLabel = new Intl.DateTimeFormat('de', {
  weekday: 'short',
  day: '2-digit',
  month: '2-digit',
  timeZone: 'UTC',
});
const labels = {
  found: 'Geprüft',
  estimate: 'Geschätzt',
  empty: 'Kein Treffer',
  excluded: 'Ausgeschlossen',
  failed: 'Abfrage fehlgeschlagen',
};
const symbols = { empty: '—', excluded: '×', failed: '!' };
const variants = [
  { id: 'overview', label: 'Ziele × Hinflug' },
  { id: 'pairs', label: 'Hinflug × Rückflug' },
];

export default {
  name: 'PriceMatrix',
  props: { data: { type: Object, required: true } },
  emits: ['show-city'],
  setup(props) {
    const store = useStore();
    const state = computed(() => store.view.matrix);
    const origin = computed(() => state.value.origin || props.data.origins[0]);
    const roundtrip = computed(() => props.data.type === 'roundtrip');
    const datePairs = computed(() => showsDatePairs(props.data, state.value));
    const axis = computed(() => matrixAxis(props.data, state.value));
    const offset = computed(() => state.value.page * pageSize);
    const dates = computed(() => matrixDates(axis.value, state.value.page));
    const city = computed(() =>
      matrixCity(props.data, origin.value, state.value),
    );
    const rows = computed(() =>
      matrixRows(props.data, origin.value, state.value),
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
          ? `${previewSize} Ziele anzeigen`
          : `Alle ${rows.value.length} Ziele anzeigen`,
      ),
      selectOrigin: (code) => {
        state.value.origin = code;
        expanded.value = null;
      },
      cityLink: (key) =>
        `#${roundtrip.value ? store.view.tab : 'oneway'}-${encodeURIComponent(key)}`,
      dayLabel: (day) => dateLabel.format(new Date(day)),
      cityName: (key) => cityName(props.data, key),
      returnLabel: (cell) =>
        dateLabel.format(new Date(props.data.axis.ret[cell[2].return])),
      cellLabel: ([status, price]) =>
        typeof price === 'number'
          ? `${status === 'estimate' ? '≈ ' : ''}${money(price, props.data.currency)}`
          : symbols[status],
    };
  },
  template: /* HTML */ `
    <section class="price-matrix" aria-labelledby="matrix-title">
      <h3 id="matrix-title">Preismatrix</h3>
      <div class="matrix-controls">
        <label>
          Abflughafen
          <select :value="origin" @change="selectOrigin($event.target.value)">
            <option v-for="code in data.origins" :key="code" :value="code">
              {{ code }}
            </option>
          </select>
        </label>
        <div
          v-if="roundtrip"
          class="tabs"
          role="group"
          aria-label="Matrixansicht"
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
        <label v-if="datePairs">
          Zielstadt
          <select :value="city" @change="state.city = $event.target.value">
            <option
              v-for="item in data.cities"
              :key="item.key"
              :value="item.key"
            >
              {{ item.name }}
            </option>
          </select>
        </label>
        <label v-if="!datePairs" class="check"
          ><input v-model="state.showEmpty" type="checkbox" /> Ziele ohne
          Treffer anzeigen</label
        >
        <div class="matrix-pages">
          <button
            class="outline"
            type="button"
            :disabled="state.page === 0"
            @click="page(-1)"
          >
            Zurück
          </button>
          <button
            class="outline"
            type="button"
            :disabled="offset + pageSize >= axis.length"
            @click="page(1)"
          >
            Weiter
          </button>
        </div>
      </div>
      <div
        class="matrix-scroll"
        tabindex="0"
        role="region"
        aria-labelledby="matrix-title"
      >
        <table aria-labelledby="matrix-title">
          <thead>
            <tr>
              <th scope="col">
                {{ datePairs ? 'Hinflug / Rückflug' : 'Ziel' }}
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
                  <small>Rück {{ returnLabel(cell) }}</small>
                </button>
                <template v-else>
                  {{ cellLabel(cell) }}
                  <small v-if="cell[2]">Rück {{ returnLabel(cell) }}</small>
                </template>
              </td>
            </tr>
            <tr v-if="!visibleRows.length">
              <td :colspan="dates.length + 1">Keine Treffer</td>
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
          >Weitere Rückflugtage · {{ cityName(expanded.key) }} · Hinflug {{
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
              prüfen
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
