import { computed, watch } from '../vendor/vue.esm-browser.prod.js';
import { currentRun, useStore } from '../store.js';
import { cheapestByCity, keptSelection, returnEntries } from '../view-model.js';
import CityGroup from './city-group.js';
import FlightOption from './flight-option.js';
import ReturnChoice from './return-choice.js';

// The tab `Outbound first`: outbound flights by city, and the return flights
// of the chosen one with the chosen combination.
export default {
  name: 'OutboundFirst',
  components: { CityGroup, FlightOption, ReturnChoice },
  props: { rows: Array, groups: Array, pendingGroups: Array, currency: String },
  setup(props) {
    const store = useStore();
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
    return {
      store,
      cheapest,
      selected,
      returns,
      chosen,
      bookingUrl,
      select(row) {
        store.view.selectedOutbound = row.id;
      },
      choose(entry) {
        store.view.selectedReturn = entry.id;
      },
    };
  },
  template: /* HTML */ `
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
              @select="select(row)"
            />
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
    <section class="list-panel returns-col" aria-labelledby="return-heading">
      <h3 id="return-heading">Return flights</h3>
      <return-choice
        v-if="returns"
        :row="selected"
        :returns="returns"
        :chosen="chosen"
        :currency="currency"
        :booking-url="bookingUrl"
        @choose="choose"
      />
    </section>
  `,
};
