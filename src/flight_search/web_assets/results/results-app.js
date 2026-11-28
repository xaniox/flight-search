import { computed, nextTick } from '../vendor/vue.esm-browser.prod.js';
import { currentRun, store } from '../store.js';
import {
  citiesOf,
  cityGroups,
  currencyOf,
  outboundRows,
  pairRows,
  pendingGroups,
} from '../view-model.js';
import CityGroup from './city-group.js';
import { countLabel } from './format.js';
import OutboundFirst from './outbound-first.js';
import PairCard from './pair-card.js';

const sorts = {
  'price-asc': { key: 'price', ascending: true },
  'price-desc': { key: 'price', ascending: false },
  travel: { key: 'travel', ascending: true },
};

const tabs = [
  { key: 'pairs', id: 'pairs-tab', panel: 'pairs', label: 'Fertige Paare' },
  {
    key: 'outbound',
    id: 'outbound-tab',
    panel: 'picker',
    label: 'Hinflug zuerst',
  },
];

export default {
  name: 'ResultsApp',
  components: { CityGroup, OutboundFirst, PairCard },
  setup() {
    const run = computed(() => currentRun(store));
    const data = computed(() => run.value.data);
    const currency = computed(() => currencyOf(data.value));
    const pairs = computed(() => pairRows(data.value.pairs));
    const outbounds = computed(() => outboundRows(data.value.outbound_choices));
    const pairGroups = computed(() => cityGroups(pairs.value, store.view.sort));
    const outboundGroups = computed(() =>
      cityGroups(outbounds.value, store.view.sort),
    );
    const pending = (groups) =>
      computed(() => pendingGroups(data.value.pending || {}, groups.value));
    const pairPending = pending(pairGroups);
    const outboundPending = pending(outboundGroups);

    const sort = computed({
      get() {
        const { key, ascending } = store.view.sort;
        if (key === 'travel') return 'travel';
        return ascending ? 'price-asc' : 'price-desc';
      },
      set(value) {
        store.view.sort = { ...sorts[value] };
      },
    });

    const context = computed(() => {
      const [rows, single, plural] =
        store.view.tab === 'pairs'
          ? [pairs.value, 'Flugpaar', 'Flugpaare']
          : [outbounds.value, 'Hinflug', 'Hinflüge'];
      return `${countLabel(rows.length, single, plural)} in ${countLabel(citiesOf(rows), 'Stadt', 'Städten')}`;
    });

    const buttons = {};
    async function onTabKey(event, tab) {
      const moves = {
        ArrowRight: tabs.find((other) => other !== tab),
        ArrowLeft: tabs.find((other) => other !== tab),
        Home: tabs[0],
        End: tabs.at(-1),
      };
      const next = moves[event.key];
      if (!next) return;
      event.preventDefault();
      store.view.tab = next.key;
      await nextTick();
      buttons[next.key].focus();
    }

    return {
      store,
      run,
      currency,
      outbounds,
      pairGroups,
      outboundGroups,
      pairPending,
      outboundPending,
      sort,
      context,
      tabs,
      buttons,
      onTabKey,
    };
  },
  template: /* HTML */ `
    <section id="results" aria-labelledby="results-title" :hidden="!run">
      <template v-if="run">
        <div class="results-header">
          <div>
            <h2 id="results-title">Suchergebnisse</h2>
            <p class="context muted" id="context">{{ context }}</p>
          </div>
          <div class="results-controls">
            <label
              >Sortierung
              <select id="sort" v-model="sort">
                <option value="price-asc">Preis aufsteigend</option>
                <option value="price-desc">Preis absteigend</option>
                <option value="travel">Kürzeste Reisezeit</option>
              </select>
            </label>
            <div class="tabs" role="tablist" aria-label="Ergebnisansicht">
              <button
                v-for="tab in tabs"
                :key="tab.key"
                :ref="(button) => (buttons[tab.key] = button)"
                :id="tab.id"
                class="tab"
                type="button"
                role="tab"
                :aria-selected="String(store.view.tab === tab.key)"
                :aria-controls="tab.panel"
                :tabindex="store.view.tab === tab.key ? 0 : -1"
                @click="store.view.tab = tab.key"
                @keydown="onTabKey($event, tab)"
              >
                {{ tab.label }}
              </button>
            </div>
          </div>
        </div>
        <div
          id="pairs"
          role="tabpanel"
          aria-labelledby="pairs-tab"
          tabindex="0"
          :hidden="store.view.tab !== 'pairs'"
        >
          <city-group
            v-for="group in pairGroups"
            :key="group.key"
            :city-key="group.key"
            :city="group.city"
            :country="group.country"
            :rows="group.rows"
            panel="pairs"
          >
            <template #row="{ row }"><pair-card :row="row" /></template>
          </city-group>
          <city-group
            v-for="group in pairPending"
            :key="group.key"
            :city-key="group.key"
            :city="group.city"
            :country="group.country"
            panel="pairs"
          />
          <p v-if="!pairGroups.length && !pairPending.length" class="muted">
            Keine fertigen Paare in der Suchrangfolge.
          </p>
        </div>
        <div
          id="picker"
          class="split"
          role="tabpanel"
          aria-labelledby="outbound-tab"
          tabindex="0"
          :hidden="store.view.tab !== 'outbound'"
        >
          <outbound-first
            :rows="outbounds"
            :groups="outboundGroups"
            :pending-groups="outboundPending"
            :currency="currency"
          />
        </div>
      </template>
    </section>
  `,
};
