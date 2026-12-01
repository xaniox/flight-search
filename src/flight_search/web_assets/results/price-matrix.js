import { computed } from '../vendor/vue.esm-browser.prod.js';
import { useStore } from '../store.js';
import {
  MATRIX_PAGE_SIZE as pageSize,
  MATRIX_PREVIEW_SIZE as previewSize,
  matrixDates,
  matrixRows,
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
  empty: 'Kein Treffer',
  excluded: 'Ausgeschlossen',
  failed: 'Abfrage fehlgeschlagen',
};
const symbols = { empty: '—', excluded: '×', failed: '!' };

export default {
  name: 'PriceMatrix',
  props: { data: { type: Object, required: true } },
  setup(props) {
    const store = useStore();
    const state = computed(() => store.view.matrix);
    const origin = computed(() => state.value.origin || props.data.origins[0]);
    const offset = computed(() => state.value.page * pageSize);
    const dates = computed(() =>
      matrixDates(props.data.axis.depart, state.value.page),
    );
    const rows = computed(() =>
      matrixRows(props.data, origin.value, state.value),
    );
    const visibleRows = computed(() =>
      visibleMatrixRows(rows.value, state.value),
    );
    return {
      dates,
      labels,
      origin,
      rows,
      offset,
      pageSize,
      previewSize,
      state,
      visibleRows,
      toggleLabel: computed(() =>
        state.value.showAll
          ? `${previewSize} Ziele anzeigen`
          : `Alle ${rows.value.length} Ziele anzeigen`,
      ),
      cityLink: (key) => `#oneway-${encodeURIComponent(key)}`,
      dayLabel: (day) => dateLabel.format(new Date(day)),
      cellLabel: ([status, price]) =>
        status === 'found'
          ? money(price, props.data.currency)
          : symbols[status],
    };
  },
  template: /* HTML */ `
    <section class="price-matrix" aria-labelledby="matrix-title">
      <h3 id="matrix-title">Preismatrix</h3>
      <div class="matrix-controls">
        <label>
          Abflughafen
          <select :value="origin" @change="state.origin = $event.target.value">
            <option v-for="code in data.origins" :key="code" :value="code">
              {{ code }}
            </option>
          </select>
        </label>
        <label
          ><input v-model="state.showEmpty" type="checkbox" /> Ziele ohne
          Treffer anzeigen</label
        >
        <div class="matrix-pages">
          <button
            type="button"
            :disabled="state.page === 0"
            @click="state.page--"
          >
            Zurück
          </button>
          <button
            type="button"
            :disabled="offset + pageSize >= data.axis.depart.length"
            @click="state.page++"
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
              <th scope="col">Ziel</th>
              <th v-for="day in dates" :key="day" scope="col">
                <time :datetime="day">{{ dayLabel(day) }}</time>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in visibleRows" :key="row.key">
              <th scope="row">
                <a v-if="row.city.rows.length" :href="cityLink(row.city.key)"
                  >{{ row.city.name }}</a
                >
                <span v-else>{{ row.city.name }}</span>
              </th>
              <td
                v-for="(cell, index) in row.cells"
                :key="dates[index]"
                :class="'matrix-' + cell[0]"
                :title="labels[cell[0]]"
              >
                {{ cellLabel(cell) }}
              </td>
            </tr>
            <tr v-if="!visibleRows.length">
              <td :colspan="dates.length + 1">Keine Treffer</td>
            </tr>
          </tbody>
        </table>
      </div>
      <button
        v-if="rows.length > previewSize"
        type="button"
        @click="state.showAll = !state.showAll"
      >
        {{ toggleLabel }}
      </button>
    </section>
  `,
};
