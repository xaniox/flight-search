import {
  computed,
  onBeforeUnmount,
  ref,
  watch,
} from '../vendor/vue.esm-browser.prod.js';
import { json } from '../api.js';
import {
  dayOptions,
  dayValues,
  emptyForm,
  roundtripOnly,
  timeFields,
  saveForm,
  searchFields,
  setStatus,
  submitSearch,
  switchMode,
  updateEstimate,
  useStore,
} from '../store.js';
import { countryName } from '../format.js';
import PickerField from '../picker/picker-field.js';
import RequestEstimate from './request-estimate.js';
import TimeField from './time-field.js';

const weekdays = [
  { name: 'depart_days', legend: 'Departure days', id: 'departure-days' },
  { name: 'return_days', legend: 'Return days', id: 'return-days' },
];
const regions = new Map([
  ['europe', 'Europe and neighbouring countries'],
  ['weekend', 'Weekend radius'],
]);

// The picker options of the catalogs, and the form defaults of the server
// config in the shape of the form.
function fromCatalogs(data) {
  const { defaults } = data;
  const preset = defaults.configured_destination;
  const labelForRegion = (code) =>
    code === preset?.id ? preset.label : regions.get(code) || code;
  const airport = ({ code, name, city, country }) => ({
    value: code,
    label: `${code} · ${name}`,
    chip: code,
    detail:
      [city, country && countryName(country)].filter(Boolean).join(', ') ||
      undefined,
  });
  const airports = data.airports.map(airport);
  // Individual destination airports join regions and countries in both
  // modes; a configured add_dest is preselected.
  const destinationAirports = airports.map((option) => ({
    ...option,
    value: `airport:${option.value}`,
  }));
  const airlines = data.airlines.map(({ code, name }) => ({
    value: code,
    label: `${code} · ${name}`,
    chip: code,
  }));
  const unknown = (value, code) => ({ value, label: code });
  const airportCodes = new Set(data.airports.map(({ code }) => code));
  const airlineCodes = new Set(data.airlines.map(({ code }) => code));
  for (const code of defaults.home) {
    if (!airportCodes.has(code)) airports.unshift(unknown(code, code));
  }
  for (const code of defaults.airports) {
    if (!airportCodes.has(code))
      destinationAirports.unshift(unknown(`airport:${code}`, code));
  }
  for (const code of defaults.airline_codes) {
    if (!airlineCodes.has(code)) airlines.unshift(unknown(code, code));
  }
  // Each group names the kind of its options in the singular, shown beside
  // a match while typing (LOG-DECISION-38, G12).
  const groups = {
    home: [{ heading: 'Airports', kind: 'Airport', options: airports }],
    destination: [
      {
        heading: 'Regions',
        kind: 'Region',
        options: data.regions.map((code) => ({
          value: `region:${code}`,
          label: labelForRegion(code),
        })),
      },
      {
        heading: 'Countries',
        kind: 'Country',
        options: data.countries.map((code) => ({
          value: `country:${code}`,
          label: countryName(code),
          code,
        })),
      },
      { heading: 'Airports', kind: 'Airport', options: destinationAirports },
    ],
    airline_codes: [
      { heading: 'Airlines', kind: 'Airline', options: airlines },
    ],
  };
  const choices = Object.fromEntries(
    Object.entries(groups).map(([name, list]) => [
      name,
      list.flatMap(({ options }) => options.map(({ value }) => value)),
    ]),
  );
  const formDefaults = {
    ...defaults,
    destination: [
      ...defaults.regions.map((code) => `region:${code}`),
      ...defaults.countries.map((code) => `country:${code}`),
      ...defaults.airports.map((code) => `airport:${code}`),
    ],
  };
  return { groups, choices, formDefaults };
}

export default {
  name: 'SearchForm',
  components: { PickerField, RequestEstimate, TimeField },
  setup() {
    const store = useStore();
    // Keep edits before catalog setup outside the forms used for mode switching.
    const draft = ref(emptyForm());
    const form = computed(() => store.forms[store.mode] ?? draft.value);
    const groups = ref({});
    const minDate = ref('');
    const ready = ref(false);
    const fields = computed(() =>
      ready.value ? searchFields(form.value, store.mode) : null,
    );
    const formElement = ref(null);
    const edits = ref(0);
    watch(
      [fields, edits],
      ([fields]) => {
        if (!fields) return;
        const invalid = Array.from(formElement.value.elements).find(
          (control) => control.willValidate && !control.validity.valid,
        );
        updateEstimate(
          store,
          { type: store.mode, ...fields },
          invalid?.validationMessage,
        );
      },
      { flush: 'post' },
    );
    onBeforeUnmount(() => updateEstimate(store));

    const busy = computed(
      () => store.switchingSearch || store.active?.mode === store.mode,
    );
    const status = computed(() => store.statuses[store.mode]);
    const roundtrip = computed(() => store.mode === 'roundtrip');
    let catalogForm;

    async function initialize() {
      const data = await json('/api/catalogs');
      catalogForm = fromCatalogs(data);
      selectMode(store.mode);
      minDate.value = data.defaults.start;
      groups.value = catalogForm.groups;
      ready.value = true;
    }

    function onEdit(event) {
      // Like app.js, save only once the catalogs have set the form up.
      if (!ready.value || !event.target.name) return;
      saveForm(store);
      // A partially edited native input can change validity while its value stays empty.
      edits.value += 1;
    }

    // A choice in a picker saves the form; the pickers are no form controls.
    function onPick(name) {
      if (!ready.value) return;
      if (name === 'destination') form.value.destinationChanged = true;
      saveForm(store);
      edits.value += 1;
    }

    function setDay(name, day, checked) {
      const chosen = form.value[name];
      form.value[name] = dayValues.filter((value) =>
        value === day ? checked : chosen.includes(value),
      );
    }

    function selectMode(mode) {
      switchMode(store, mode, catalogForm.formDefaults, catalogForm.choices);
    }

    initialize().catch((error) =>
      setStatus(
        store,
        store.mode,
        'Catalogues could not be loaded',
        error.message,
        null,
        true,
      ),
    );

    return {
      form,
      formElement,
      groups,
      minDate,
      ready,
      busy,
      status,
      roundtrip,
      weekdays: computed(() =>
        weekdays.filter(
          ({ name }) => roundtrip.value || !roundtripOnly.has(name),
        ),
      ),
      days: dayOptions,
      timeFields: computed(() =>
        timeFields.filter(
          ({ name }) => roundtrip.value || !roundtripOnly.has(name),
        ),
      ),
      onEdit,
      onPick,
      setDay,
      selectMode,
      submit: () =>
        submitSearch(store, fields.value, () =>
          window.confirm('Cancel the running search?'),
        ),
    };
  },
  template: /* HTML */ `
    <div class="tabs mode-tabs" role="group" aria-label="Search mode">
      <button
        class="tab"
        type="button"
        :aria-pressed="String(!roundtrip)"
        :disabled="!ready"
        @click="selectMode('oneway')"
      >
        One-way
      </button>
      <button
        class="tab"
        type="button"
        :aria-pressed="String(roundtrip)"
        :disabled="!ready"
        @click="selectMode('roundtrip')"
      >
        Round trip
      </button>
    </div>
    <form
      v-if="form"
      id="search"
      :key="roundtrip"
      ref="formElement"
      aria-label="Flight search"
      @input="onEdit"
      @change="onEdit"
      @submit.prevent="submit"
    >
      <div class="fields">
        <picker-field
          v-model="form.home"
          label="Home airports"
          placeholder="Choose home airports"
          :options="groups.home"
          @update:model-value="onPick('home')"
        />
        <label
          >Start<input
            v-model="form.start"
            name="start"
            type="date"
            :min="minDate || null"
            required
        /></label>
        <label
          >End<input
            v-model="form.end"
            name="end"
            type="date"
            :min="minDate || null"
            required
        /></label>
        <picker-field
          v-model="form.destination"
          class="destination-field"
          label="Destinations"
          placeholder="Choose region or country"
          :options="groups.destination"
          @update:model-value="onPick('destination')"
        />
        <picker-field
          v-model="form.airline_codes"
          class="airline-field"
          label="Airlines"
          placeholder="All airlines"
          :options="groups.airline_codes"
          @update:model-value="onPick('airline_codes')"
        />
      </div>
      <div class="form-footer">
        <details>
          <summary>More search filters</summary>
          <div class="fields advanced-fields">
            <fieldset
              v-for="weekday in weekdays"
              :key="weekday.name"
              class="weekdays"
            >
              <legend>{{ weekday.legend }}</legend>
              <div class="day-options" :id="weekday.id">
                <label v-for="[value, label] in days" :key="value">
                  <input
                    type="checkbox"
                    :name="weekday.name"
                    :value="value"
                    :checked="form[weekday.name].includes(value)"
                    @change="setDay(weekday.name, value, $event.target.checked)"
                  /><span>{{ label }}</span>
                </label>
              </div>
            </fieldset>
            <label v-if="roundtrip"
              >Min. nights<input
                :value="form.min_nights"
                @input="form.min_nights = $event.target.value"
                name="min_nights"
                type="number"
                min="0"
                required
            /></label>
            <label v-if="roundtrip"
              >Max. nights<input
                :value="form.max_nights"
                @input="form.max_nights = $event.target.value"
                name="max_nights"
                type="number"
                min="0"
                required
            /></label>
            <time-field
              v-for="field in timeFields"
              :key="field.name"
              v-model="form[field.name]"
              :name="field.name"
              :label="field.label"
            />
            <label class="check"
              ><input
                v-model="form.allow_codeshare"
                name="allow_codeshare"
                type="checkbox"
              />Allow codeshares</label
            >
          </div>
        </details>
        <div class="form-actions">
          <request-estimate />
          <button class="primary" type="submit" :disabled="!ready || busy">
            Search flights
          </button>
        </div>
      </div>
    </form>
    <div
      id="status"
      class="status"
      :class="{ error: status.error }"
      role="status"
      :hidden="!status.shown"
    >
      <strong id="status-title">{{ status.title }}</strong>
      <p id="status-note" class="muted">{{ status.note }}</p>
      <progress
        id="progress"
        aria-label="Search progress"
        :hidden="status.progress === null"
        :max="status.progress?.total > 0 ? status.progress.total : null"
        :value="status.progress?.total > 0 ? status.progress.done : null"
      ></progress>
    </div>
  `,
};
