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
import PickerField from './picker-field.js';
import RequestEstimate from './request-estimate.js';
import TimeField from './time-field.js';

const weekdays = [
  { name: 'depart_days', legend: 'Hinflugtage', id: 'departure-days' },
  { name: 'return_days', legend: 'Rückflugtage', id: 'return-days' },
];
const regions = new Map([
  ['europe', 'Europa und angrenzende Länder'],
  ['weekend', 'Wochenendumkreis'],
]);
const countryNames = new Intl.DisplayNames(['de'], { type: 'region' });

// The picker groups of the catalogs, and the form defaults of the server
// config in the shape of the form.
function fromCatalogs(data) {
  const { defaults } = data;
  const preset = defaults.configured_destination;
  const labelForRegion = (code) =>
    code === preset?.id ? preset.label : regions.get(code) || code;
  const airports = data.airports.map(({ code, name, city }) => [
    code,
    `${code} · ${name}${city && city !== name ? ' · ' + city : ''}`,
    code,
  ]);
  // Individual destination airports join regions and countries
  // (LOG-DECISION-37); a configured add_dest is preselected (LOG-DECISION-90).
  const destinationAirports = airports.map(([code, caption, chip]) => [
    `airport:${code}`,
    caption,
    chip,
  ]);
  const destination = [
    [
      'Regionen',
      data.regions.map((code) => [
        `region:${code}`,
        labelForRegion(code),
        labelForRegion(code),
      ]),
    ],
    [
      'Länder',
      data.countries.map((code) => [
        `country:${code}`,
        countryNames.of(code),
        countryNames.of(code),
        code,
      ]),
    ],
    ['Flughäfen', destinationAirports],
  ];
  const airlines = data.airlines.map(({ code, name }) => [
    code,
    `${code} · ${name}`,
    code,
  ]);
  const airportCodes = new Set(data.airports.map((airport) => airport.code));
  const airlineCodes = new Set(data.airlines.map((airline) => airline.code));
  for (const code of defaults.home) {
    if (!airportCodes.has(code)) airports.unshift([code, code, code]);
  }
  for (const code of defaults.airports) {
    if (!airportCodes.has(code))
      destinationAirports.unshift([`airport:${code}`, code, code]);
  }
  for (const code of defaults.airline_codes) {
    if (!airlineCodes.has(code)) airlines.unshift([code, code, code]);
  }
  const groups = {
    home: [['Flughäfen', airports]],
    destination,
    airline_codes: [['Airlines', airlines]],
  };
  const choices = Object.fromEntries(
    Object.entries(groups).map(([name, list]) => [
      name,
      list.flatMap(([, items]) => items.map(([value]) => value)),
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
        'Kataloge konnten nicht geladen werden',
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
      setDay,
      selectMode,
      submit: () =>
        submitSearch(store, fields.value, () =>
          window.confirm('Laufende Suche abbrechen?'),
        ),
    };
  },
  template: /* HTML */ `
    <div class="tabs mode-tabs" role="group" aria-label="Suchmodus">
      <button
        class="tab"
        type="button"
        :aria-pressed="String(!roundtrip)"
        :disabled="!ready"
        @click="selectMode('oneway')"
      >
        Einweg
      </button>
      <button
        class="tab"
        type="button"
        :aria-pressed="String(roundtrip)"
        :disabled="!ready"
        @click="selectMode('roundtrip')"
      >
        Hin &amp; zurück
      </button>
    </div>
    <form
      v-if="form"
      id="search"
      :key="roundtrip"
      ref="formElement"
      aria-label="Flugsuche"
      @input="onEdit"
      @change="onEdit"
      @submit.prevent="submit"
    >
      <div class="fields">
        <picker-field
          v-model="form.home"
          name="home"
          label="Abflughäfen"
          picker-id="home-picker"
          label-id="home-label"
          search-label="Flughäfen suchen"
          search-placeholder="Name oder IATA-Code"
          placeholder="Abflughäfen wählen"
          :groups="groups.home"
        />
        <label
          >Von<input
            v-model="form.start"
            name="start"
            type="date"
            :min="minDate || null"
            required
        /></label>
        <label
          >Bis<input
            v-model="form.end"
            name="end"
            type="date"
            :min="minDate || null"
            required
        /></label>
        <picker-field
          v-model="form.destination"
          class="destination-field"
          name="destination"
          label="Ziele"
          picker-id="destination-picker"
          label-id="destination-label"
          search-label="Zielregionen und Länder suchen"
          search-placeholder="Region oder Land"
          placeholder="Region oder Land wählen"
          :groups="groups.destination"
          @edit="form.destinationChanged = true"
        />
        <picker-field
          v-model="form.airline_codes"
          class="airline-field"
          name="airline_codes"
          label="Airlines"
          picker-id="airline-picker"
          label-id="airline-label"
          search-label="Airlines suchen"
          search-placeholder="Name oder Airline-Code"
          placeholder="Alle Airlines"
          :groups="groups.airline_codes"
        />
      </div>
      <div class="form-footer">
        <details>
          <summary>Weitere Suchfilter</summary>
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
              >Mind. Nächte<input
                :value="form.min_nights"
                @input="form.min_nights = $event.target.value"
                name="min_nights"
                type="number"
                min="0"
                required
            /></label>
            <label v-if="roundtrip"
              >Max. Nächte<input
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
              />Codeshares erlauben</label
            >
          </div>
        </details>
        <div class="form-actions">
          <request-estimate />
          <button class="primary" type="submit" :disabled="!ready || busy">
            Flüge suchen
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
        aria-label="Suchfortschritt"
        :hidden="status.progress === null"
        :max="status.progress?.total > 0 ? status.progress.total : null"
        :value="status.progress?.total > 0 ? status.progress.done : null"
      ></progress>
    </div>
  `,
};
