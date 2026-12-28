import { computed, watch } from '../vendor/vue.esm-browser.prod.js';
import {
  bookingLink,
  chooseFlight,
  currentRun,
  isChecked,
  linkedParty,
  useStore,
} from '../store.js';
import {
  cheapestByCity,
  datePairId,
  keptSelection,
  returnEntries,
  shownPerCity,
} from '../view-model.js';
import { countLabel, dayLabel, localTime, money } from '../format.js';
import { cardTarget } from '../refresh-marks.js';
import CityGroup from './city-group.js';
import FlightOption from './flight-option.js';
import ReturnChoice from './return-choice.js';
import { keepInPlace, useNarrow } from './viewport.js';

// The tab `Outbound first`: outbound flights by city, and the shown
// combination with the return flights of its outbound flight, beside them or,
// on a narrow window, right after that outbound flight.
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
    // The shown return flight stays while the outbound flight offers it,
    // else the first of the sort is shown.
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
    // until then.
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
    const bookingUrl = computed(() =>
      chosen.value
        ? bookingLink(currentRun(store).url, selected.value.id, chosen.value.id)
        : '',
    );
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
      pressed: ({ id }) => isChecked(store, id),
      party: (row) => linkedParty(store, row.id),
      announcement,
      refresh: ({ cityKey, date, tripReturn }) =>
        cardTarget(
          currentRun(store).data,
          cityKey,
          datePairId(cityKey, date, tripReturn),
        ),
      // On a narrow window the return flights leave from above the clicked
      // card and appear below it; the card stays in place.
      select(row, event) {
        return keepInPlace(event?.currentTarget, () => {
          store.view.selectedOutbound = row.id;
          chooseFlight(store, row.id);
        });
      },
      // Also here the combination above the clicked return flight changes;
      // beside the outbound flights the list scrolls on its own.
      choose(entry, event) {
        return keepInPlace(narrow.value ? event.currentTarget : null, () => {
          store.view.selectedReturn = entry.id;
          chooseFlight(store, [selected.value.id, entry.id].join(','));
        });
      },
    };
  },
  // The live region stays mounted at the root across outbound changes: a
  // region mounted anew with its content is announced unreliably.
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
              :id="'result-flight-' + row.id"
              :option="row.outbound"
              :day="row.date"
              :total="row.price"
              :surcharge="row.price - cheapest.get(row.cityKey)"
              :currency="currency"
              prefix="from "
              ticket="outbound"
              :stale="row.stale"
              :fetched-at="row.fetched_at"
              :refresh="refresh(row)"
              :was="row.was"
              :pressed="pressed(row)"
              :shown="row.id === store.view.selectedOutbound"
              :party="party(row)"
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
      <return-choice
        v-if="returns"
        :row="selected"
        :returns="returns"
        :chosen="chosen"
        :currency="currency"
        :booking-url="bookingUrl"
        :context="context"
        @choose="choose"
      >
        <h3 id="return-heading">Return flights</h3>
      </return-choice>
    </section>
  `,
};
