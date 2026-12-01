import {
  computed,
  onBeforeUnmount,
  reactive,
  ref,
  watch,
} from '../vendor/vue.esm-browser.prod.js';
import { json, pollSearch, startSearch } from '../api.js';
import {
  clearRun,
  dayOptions,
  dayValues,
  timeFields,
  restoreForm,
  saveForm,
  searchFields,
  showRun,
  useStore,
  updateEstimate,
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
  ];
  const airports = data.airports.map(({ code, name, city }) => [
    code,
    `${code} · ${name}${city && city !== name ? ' · ' + city : ''}`,
    code,
  ]);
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
    ],
  };
  return { groups, choices, formDefaults };
}

export default {
  name: 'SearchForm',
  components: { PickerField, RequestEstimate, TimeField },
  setup() {
    const store = useStore();
    const form = computed(() => store.forms[store.mode]);
    const groups = ref({});
    const minDate = ref('');
    const ready = ref(false);
    const fields = computed(() =>
      ready.value ? searchFields(form.value) : null,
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
        updateEstimate(store, fields, invalid?.validationMessage);
      },
      { flush: 'post' },
    );
    onBeforeUnmount(() => updateEstimate(store));

    const busy = ref(false);
    const status = reactive({
      shown: false,
      title: '',
      note: '',
      progress: null,
      error: false,
    });

    function setStatus(title, note = '', completed = null, error = false) {
      Object.assign(status, {
        shown: true,
        title,
        note,
        progress: completed,
        error,
      });
    }

    async function initialize() {
      const data = await json('/api/catalogs');
      const {
        groups: pickerGroups,
        choices,
        formDefaults,
      } = fromCatalogs(data);
      restoreForm(store, formDefaults, choices);
      minDate.value = data.defaults.start;
      groups.value = pickerGroups;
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

    async function submit() {
      busy.value = true;
      clearRun(store);
      setStatus('Suche wird vorbereitet', '', {});
      try {
        const url = await startSearch(fields.value);
        const state = await pollSearch(url, (running) =>
          setStatus(
            running.phase,
            running.total > 0 ? `${running.done} / ${running.total}` : '',
            running,
          ),
        );
        const pairs = state.result.pairs;
        const warnings = state.warnings.join(' ');
        const pendingCities = Object.keys(state.result.pending || {}).length;
        if (
          !pairs.length &&
          !state.result.outbound_choices.outbound_groups.length &&
          !pendingCities
        ) {
          setStatus(
            'Keine bestätigten Paare gefunden',
            warnings || 'Passe die Suchfilter oder den Zeitraum an.',
          );
          return;
        }
        if (warnings) setStatus('Suche abgeschlossen', warnings);
        else status.shown = false;
        showRun(store, url, state.result);
      } catch (error) {
        setStatus('Suche fehlgeschlagen', error.message, null, true);
      } finally {
        busy.value = false;
      }
    }

    initialize().catch((error) =>
      setStatus(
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
      weekdays,
      days: dayOptions,
      timeFields,
      onEdit,
      setDay,
      submit,
    };
  },
  template: /* HTML */ `
    <form
      id="search"
      ref="formElement"
      aria-label="Wochenendsuche"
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
            <label
              >Mind. Nächte<input
                :value="form.min_nights"
                @input="form.min_nights = $event.target.value"
                name="min_nights"
                type="number"
                min="0"
                required
            /></label>
            <label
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
