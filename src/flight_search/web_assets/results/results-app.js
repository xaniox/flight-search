import { computed, nextTick, watch } from '../vendor/vue.esm-browser.prod.js';
import {
  currentRun,
  reopenMarketCompare,
  searchFields,
  showTab,
  switchMode,
  useStore,
} from '../store.js';
import {
  citiesOf,
  cityGroups,
  currencyOf,
  datePairRows,
  goneGroups,
  hasGonePrices,
  hasResults,
  onewayRows,
  outboundRows,
  pendingGroups,
} from '../view-model.js';
import CityGroup from './city-group.js';
import CityJobToasts from './city-job-toasts.js';
import DeepSearchDialog from './deep-search-dialog.js';
import MarketCompareDialog from './market-compare-dialog.js';
import MarketCompareToasts from './market-compare-toasts.js';
import { countLabel } from '../format.js';
import OnewayChoice from './oneway-choice.js';
import OutboundFirst from './outbound-first.js';
import PairCard from './pair-card.js';
import PriceMatrix from './price-matrix.js';
import RefreshAll from './refresh-all.js';
import SortBar from './sort-bar.js';

const tabs = [
  { key: 'pairs', id: 'pairs-tab', panel: 'pairs', label: 'Complete pairs' },
  {
    key: 'outbound',
    id: 'outbound-tab',
    panel: 'picker',
    label: 'Outbound first',
  },
];

export default {
  name: 'ResultsApp',
  components: {
    CityGroup,
    CityJobToasts,
    DeepSearchDialog,
    MarketCompareDialog,
    MarketCompareToasts,
    OnewayChoice,
    OutboundFirst,
    PairCard,
    PriceMatrix,
    RefreshAll,
    SortBar,
  },
  setup() {
    const store = useStore();
    const oneway = computed(() => store.mode === 'oneway');
    const run = computed(() => {
      const run = currentRun(store);
      return store.active?.mode !== store.mode &&
        run &&
        (hasResults(store.mode, run.data) || hasGonePrices(run.data))
        ? run
        : null;
    });
    const formChanged = computed(
      () =>
        run.value?.submitted &&
        run.value.submitted !==
          JSON.stringify(searchFields(store.forms[store.mode], store.mode)),
    );
    const data = computed(() => run.value.data);
    watch(
      () => run.value?.linkedCard,
      (id) => {
        if (id)
          document
            .getElementById(`result-flight-${id}`)
            ?.scrollIntoView({ block: 'center' });
      },
      { flush: 'post' },
    );
    const currency = computed(() => currencyOf(data.value));
    const flights = computed(() => onewayRows(data.value));
    const flightGroups = computed(() => {
      const groups = cityGroups(flights.value, store.view.sort);
      return [...groups, ...goneGroups(data.value, groups)];
    });
    const pairs = computed(() =>
      datePairRows(
        data.value.pairs,
        data.value.outbound_choices,
        store.view.sort,
      ),
    );
    const outbounds = computed(() => outboundRows(data.value.outbound_choices));
    const pairGroups = computed(() => cityGroups(pairs.value, store.view.sort));
    const outboundGroups = computed(() =>
      cityGroups(outbounds.value, store.view.sort),
    );
    // Cities without a date pair: those to confirm, then those a refresh left
    // without one.
    const pairPending = computed(() => {
      const groups = pendingGroups(data.value.pending || {}, pairGroups.value);
      return [
        ...groups,
        ...goneGroups(data.value, [...pairGroups.value, ...groups]),
      ];
    });
    const outboundPending = computed(() =>
      pendingGroups(data.value.pending || {}, outboundGroups.value),
    );

    const context = computed(() => {
      const [rows, single, plural] = oneway.value
        ? [flights.value, 'one-way flight', 'one-way flights']
        : store.view.tab === 'pairs'
          ? [pairs.value, 'flight pair', 'flight pairs']
          : [outbounds.value, 'outbound flight', 'outbound flights'];
      return `${countLabel(rows.length, single, plural)} in ${countLabel(citiesOf(rows), 'city', 'cities')}`;
    });

    const buttons = {};
    // The toast of a job in the hidden mode switches to that mode
    // first; its form exists, because the mode has a run. Without a city it
    // shows the head of the results.
    async function showCity(cityKey, mode = store.mode) {
      if (mode !== store.mode) {
        switchMode(store, mode);
        await nextTick();
      }
      const panel = oneway.value ? 'oneway' : store.view.tab;
      document
        .getElementById(cityKey ? `${panel}-${cityKey}` : 'results-title')
        ?.scrollIntoView({ block: 'start' });
    }
    async function showComparison({ mode, run }) {
      if (mode !== store.mode) {
        switchMode(store, mode);
        await nextTick();
      }
      reopenMarketCompare(store, run);
    }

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
      showTab(store, next.key);
      await nextTick();
      buttons[next.key].focus();
    }

    return {
      store,
      showTab,
      run,
      oneway,
      flightGroups,
      currency,
      outbounds,
      pairGroups,
      outboundGroups,
      pairPending,
      outboundPending,
      context,
      formChanged,
      showCity,
      showComparison,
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
            <h2 id="results-title">Search results</h2>
            <p class="context muted" id="context">{{ context }}</p>
            <p v-if="formChanged" class="context muted">
              Form changed – search again
            </p>
          </div>
          <div class="results-controls">
            <sort-bar />
            <div
              v-if="!oneway"
              class="tabs"
              role="tablist"
              aria-label="Result view"
            >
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
                @click="showTab(store, tab.key)"
                @keydown="onTabKey($event, tab)"
              >
                {{ tab.label }}
              </button>
            </div>
          </div>
        </div>
        <refresh-all :key="run.url" />
        <price-matrix
          v-if="run.data.matrix"
          :data="run.data"
          @show-city="showCity"
        />
        <div v-if="oneway" id="oneway" class="list-panel">
          <city-group
            v-for="group in flightGroups"
            :key="group.key"
            :id="'oneway-' + group.key"
            :city-key="group.key"
            :city="group.city"
            :country="group.country"
            :rows="group.rows"
            panel="oneway"
          >
            <template #list="{ rows, cheapest }">
              <oneway-choice
                :city-key="group.key"
                :rows="rows"
                :cheapest="cheapest"
              />
            </template>
          </city-group>
        </div>
        <template v-else>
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
              :id="'pairs-' + group.key"
              :city-key="group.key"
              :city="group.city"
              :country="group.country"
              :rows="group.rows"
              panel="pairs"
            >
              <template #row="{ row }"
                ><pair-card :row="row" :currency="currency"
              /></template>
            </city-group>
            <city-group
              v-for="group in pairPending"
              :key="group.key"
              :id="'pairs-' + group.key"
              :city-key="group.key"
              :city="group.city"
              :country="group.country"
              panel="pairs"
            />
            <p v-if="!pairGroups.length && !pairPending.length" class="muted">
              No complete pairs in the search ranking.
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
      </template>
    </section>
    <deep-search-dialog v-if="store.dialog?.mode === store.mode" />
    <div class="toast-region">
      <city-job-toasts @show-city="showCity" />
      <market-compare-toasts @show-comparison="showComparison" />
    </div>
    <market-compare-dialog v-if="store.marketDialog" />
  `,
};
