import {
  computed,
  nextTick,
  onBeforeUnmount,
  ref,
  watch,
} from '../vendor/vue.esm-browser.prod.js';
import { currentRun, useStore } from '../store.js';
import {
  cheapestByCity,
  keptSelection,
  returnEntries,
  shownPerCity,
} from '../view-model.js';
import { countLabel, dayLabel, localTime, money } from '../format.js';
import CityGroup from './city-group.js';
import FlightOption from './flight-option.js';
import ReturnChoice from './return-choice.js';

// The one-column rule of .split in styles.css: below it the return flights
// stand right after the chosen outbound flight.
const NARROW = '(width <= 820px)';

// Whether the window is narrow, kept up to date.
function useNarrow() {
  const query = window.matchMedia(NARROW);
  const narrow = ref(query.matches);
  const update = (event) => {
    narrow.value = event.matches;
  };
  query.addEventListener('change', update);
  onBeforeUnmount(() => query.removeEventListener('change', update));
  return narrow;
}

// The tab `Outbound first`: outbound flights by city, and the return flights
// of the chosen one with the chosen combination, beside them or, on a narrow
// window, right after the chosen outbound flight.
export default {
  name: 'OutboundFirst',
  components: { CityGroup, FlightOption, ReturnChoice },
  props: { rows: Array, groups: Array, pendingGroups: Array, currency: String },
  setup(props) {
    const store = useStore();
    const narrow = useNarrow();
    watch(
      [() => props.rows, () => store.view.selectedOutbound],
      ([rows], [previous]) => {
        store.view.selectedOutbound = keptSelection(
          rows,
          previous ?? [],
          store.view.selectedOutbound,
          store.view.sort,
        );
      },
      { immediate: true },
    );
    const cheapest = computed(() => cheapestByCity(props.rows));
    const selected = computed(() =>
      props.rows.find((row) => row.id === store.view.selectedOutbound),
    );
    const returns = computed(() =>
      selected.value ? returnEntries(selected.value, store.view.sort) : null,
    );
    // The chosen return flight stays while the outbound flight offers it,
    // else the first of the sort is chosen.
    watch(
      () => returns.value?.entries,
      (entries) => {
        if (!entries) return;
        store.view.selectedReturn = keptSelection(
          entries,
          [],
          store.view.selectedReturn,
          store.view.sort,
        );
      },
      { immediate: true },
    );
    // On a narrow window the return flights hang below the chosen outbound
    // flight, so a choice, a new sort or a crossing of the breakpoint opens
    // the fold `n more` that holds it. A fold the user closes stays closed
    // until then (LOG-DECISION-86, -87).
    watch(
      [() => store.view.selectedOutbound, () => store.view.sort, narrow],
      () => {
        const row = selected.value;
        if (!narrow.value || !row) return;
        const group = props.groups.find((each) => each.key === row.cityKey);
        const index = group?.rows.findIndex((each) => each.id === row.id);
        if (index >= shownPerCity(currentRun(store).data))
          store.view.folds.outbound[row.cityKey] = true;
      },
      { immediate: true, flush: 'post' },
    );
    const chosen = computed(() =>
      returns.value?.entries.find(
        (entry) => entry.id === store.view.selectedReturn,
      ),
    );
    const bookingUrl = computed(() => {
      if (!chosen.value) return '';
      const query = new URLSearchParams({
        outbound: selected.value.id,
        return: chosen.value.id,
      });
      return `${currentRun(store).url}/booking?${query}`;
    });
    const context = computed(() => {
      if (!returns.value) return '';
      const count = countLabel(
        returns.value.entries.length,
        'return flight',
        'return flights',
      );
      return `${count} for ${dayLabel(selected.value.date)} ${localTime(selected.value.outbound.departure)}`;
    });
    // Said by the one live region, which stays in place while the return
    // flights move with the chosen outbound flight.
    const announcement = computed(() => {
      if (!chosen.value) return context.value;
      const { option, date, keys } = chosen.value;
      return `${context.value} · return ${dayLabel(date)} ${localTime(option.departure)} · round trip ${money(keys.price, props.currency)}`;
    });
    return {
      store,
      narrow,
      cheapest,
      selected,
      returns,
      chosen,
      bookingUrl,
      context,
      announcement,
      // On a narrow window the return flights leave from above the clicked
      // card and appear below it; the page scrolls by the difference, so
      // the card stays in place, also without the browser's scroll anchoring.
      async select(row, event) {
        const card = event?.currentTarget;
        const before = card?.getBoundingClientRect().top;
        store.view.selectedOutbound = row.id;
        if (!card) return;
        await nextTick();
        window.scrollBy(0, card.getBoundingClientRect().top - before);
      },
      choose(entry) {
        store.view.selectedReturn = entry.id;
      },
    };
  },
  template: /* HTML */ `
    <p class="sr-only" aria-live="polite">{{ announcement }}</p>
    <section class="list-panel" aria-labelledby="outbound-heading">
      <h3 id="outbound-heading">Outbound flights</h3>
      <p class="col-note">
        Price: cheapest round trip with this outbound · below: extra over the
        cheapest of the city
      </p>
      <div id="outbounds" class="options">
        <p v-if="!rows.length && !pendingGroups.length" class="muted">
          No matching outbound flights found.
        </p>
        <city-group
          v-for="group in groups"
          :key="group.key"
          :id="'outbound-' + group.key"
          :city-key="group.key"
          :city="group.city"
          :country="group.country"
          :rows="group.rows"
          panel="outbound"
        >
          <template #row="{ row }">
            <flight-option
              :option="row.outbound"
              :day="row.date"
              :total="row.price"
              :surcharge="row.price - cheapest.get(row.cityKey)"
              :currency="currency"
              prefix="from "
              ticket="outbound"
              :pressed="row.id === store.view.selectedOutbound"
              @select="select(row, $event)"
            />
            <div
              v-if="narrow && returns && row.id === selected.id"
              class="nest"
              role="group"
              aria-labelledby="selected-context"
            >
              <return-choice
                :row="selected"
                :returns="returns"
                :chosen="chosen"
                :currency="currency"
                :booking-url="bookingUrl"
                :context="context"
                @choose="choose"
              />
            </div>
          </template>
        </city-group>
        <city-group
          v-for="group in pendingGroups"
          :key="group.key"
          :id="'outbound-' + group.key"
          :city-key="group.key"
          :city="group.city"
          :country="group.country"
          panel="outbound"
        />
      </div>
    </section>
    <section
      v-if="!narrow"
      class="list-panel returns-col"
      aria-labelledby="return-heading"
    >
      <h3 id="return-heading">Return flights</h3>
      <return-choice
        v-if="returns"
        :row="selected"
        :returns="returns"
        :chosen="chosen"
        :currency="currency"
        :booking-url="bookingUrl"
        :context="context"
        @choose="choose"
      />
    </section>
  `,
};
