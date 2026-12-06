import {
  computed,
  nextTick,
  onBeforeUnmount,
  ref,
  watch,
} from '../vendor/vue.esm-browser.prod.js';
import { json } from '../api.js';
import {
  dayOptions,
  dayValues,
  destinationPick,
  destinationValue,
  emptyForm,
  linkedForm,
  mirrored,
  pickedDestination,
  restoreForm,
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
import { fieldErrors } from './field-errors.js';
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

// The fields inside "More search filters".
const filterFields = new Set([
  'depart_days',
  'return_days',
  'min_nights',
  'max_nights',
  ...timeFields.map(({ name }) => name),
]);
const dateFields = [
  { name: 'start', label: 'Start' },
  { name: 'end', label: 'End' },
];
const nightFields = [
  { name: 'min_nights', label: 'Min. nights' },
  { name: 'max_nights', label: 'Max. nights' },
];
const validityFlags = [
  'valueMissing',
  'rangeUnderflow',
  'badInput',
  'stepMismatch',
];

// The invalid controls of `form` with a copy of their validity flags.
// An End whose `min` is the Start date lies before the start date
// (`beforeStart`), not before the earliest day.
function browserFindings(form) {
  const start = form.elements.namedItem('start')?.value;
  return Array.from(form.elements)
    .filter((control) => control.willValidate && !control.validity.valid)
    .map(({ name, type, min, validity }) => ({
      name,
      type,
      validity: {
        ...Object.fromEntries(
          validityFlags.map((flag) => [flag, validity[flag]]),
        ),
        beforeStart:
          name === 'end' &&
          validity.rangeUnderflow &&
          Boolean(start) &&
          min === start,
      },
    }));
}

// The later of the earliest day and `start`, as the `min` of End, so its
// calendar opens at the chosen Start.
function laterDate(earliest, start) {
  return start > earliest ? start : earliest;
}

// The picker options of the catalogs and the values each form field may take.
// The destination picker prefixes its values with their form field
// (destinationPick). The defaults of the server config are the form defaults.
function fromCatalogs(data) {
  const { defaults, configured_destination: preset } = data;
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
    value: destinationValue('dest', option.value),
  }));
  const airlines = data.airlines.map(({ code, name }) => ({
    value: code,
    label: `${code} · ${name}`,
    chip: code,
  }));
  const unknown = (value, code) => ({ value, label: code });
  const airportCodes = new Set(data.airports.map(({ code }) => code));
  const airlineCodes = new Set(data.airlines.map(({ code }) => code));
  for (const code of defaults.origin) {
    if (!airportCodes.has(code)) airports.unshift(unknown(code, code));
  }
  for (const code of defaults.dest) {
    if (!airportCodes.has(code))
      destinationAirports.unshift(
        unknown(destinationValue('dest', code), code),
      );
  }
  for (const code of defaults.airlines) {
    if (!airlineCodes.has(code)) airlines.unshift(unknown(code, code));
  }
  // Each group names the kind of its options in the singular, shown beside
  // a match while typing, so a match says what it is.
  const groups = {
    origin: [{ heading: 'Airports', kind: 'Airport', options: airports }],
    destination: [
      {
        heading: 'Regions',
        kind: 'Region',
        options: data.regions.map((code) => ({
          value: destinationValue('region', code),
          label: labelForRegion(code),
        })),
      },
      {
        heading: 'Countries',
        kind: 'Country',
        options: data.countries.map((code) => ({
          value: destinationValue('countries', code),
          label: countryName(code),
          code,
        })),
      },
      { heading: 'Airports', kind: 'Airport', options: destinationAirports },
    ],
    airlines: [{ heading: 'Airlines', kind: 'Airline', options: airlines }],
  };
  const values = (list) =>
    list.flatMap(({ options }) => options.map(({ value }) => value));
  const choices = {
    origin: values(groups.origin),
    ...pickedDestination(values(groups.destination)),
    airlines: values(groups.airlines),
  };
  return { groups, choices, formDefaults: defaults };
}

export default {
  name: 'SearchForm',
  components: { PickerField, RequestEstimate, TimeField },
  setup() {
    const store = useStore();
    // Keep edits before catalog setup outside the forms used for mode switching.
    const draft = ref(emptyForm());
    const form = computed(() => store.forms[store.mode] ?? draft.value);
    // The destination picker sees the three destination lists as one
    // list; a choice writes all three in one step.
    const destination = computed({
      get: () => destinationPick(form.value),
      set: (values) => Object.assign(form.value, pickedDestination(values)),
    });
    const groups = ref({});
    const minDate = ref('');
    const ready = ref(false);
    const fields = computed(() =>
      ready.value ? searchFields(form.value, store.mode) : null,
    );
    const formElement = ref(null);
    const filters = ref(null);
    const edits = ref(0);
    // The browser's findings on the controls, checked after every edit.
    const invalid = ref([]);
    // An edit that changes neither the fields nor the findings, such as the
    // change event when a field loses the focus, keeps the last answer.
    let checked = '';
    // A form created anew, as on a mode switch, gets its values from v-model
    // only after this watcher's flush, so the controls are read a tick later.
    watch([fields, edits], () =>
      nextTick(() => {
        if (!fields.value || !formElement.value) return;
        const findings = browserFindings(formElement.value);
        const request = { type: store.mode, ...fields.value };
        const check = JSON.stringify([request, findings]);
        if (check === checked) return;
        checked = check;
        invalid.value = findings;
        updateEstimate(store, request, findings.length > 0);
      }),
    );
    onBeforeUnmount(() => updateEstimate(store));
    const answer = computed(() =>
      store.answer?.mode === store.mode ? store.answer : null,
    );
    // Only input errors (400) are errors of the form; a runtime failure of
    // the estimate stands in its place and holds nothing back.
    const errors = computed(() =>
      fieldErrors(invalid.value, answer.value?.input ? answer.value : null),
    );
    const failure = computed(() =>
      answer.value && !answer.value.input ? answer.value.error : '',
    );
    const filterErrors = computed(
      () =>
        Object.keys(errors.value.byField).filter((name) =>
          filterFields.has(name),
        ).length,
    );
    // Browser findings, and an input error of the server until the answer to
    // a later edit is pending, hold the search back.
    const blocked = computed(
      () =>
        invalid.value.length > 0 ||
        Boolean(answer.value?.input && !store.estimatePending),
    );
    const described = (name) => {
      const error = errors.value.byField[name];
      return error
        ? { 'aria-invalid': 'true', 'aria-describedby': `error-${name}` }
        : {};
    };

    // Open the filters if the first error is there and focus its field; an
    // error of the whole form focuses its line.
    function showFirstError() {
      const target = formElement.value.querySelector('[aria-invalid="true"]');
      if (!target) {
        formElement.value.querySelector('.form-error')?.focus();
        return;
      }
      if (filters.value.contains(target)) filters.value.open = true;
      (target.matches('fieldset')
        ? target.querySelector('input')
        : target
      ).focus();
    }

    const busy = computed(
      () => store.switchingSearch || store.active?.mode === store.mode,
    );
    const status = computed(() => store.statuses[store.mode]);
    const roundtrip = computed(() => store.mode === 'roundtrip');
    let catalogForm;

    async function initialize() {
      const data = await json('/api/catalogs');
      catalogForm = fromCatalogs(data);
      // An opened link wins over the saved form of its mode and becomes the
      // saved form; it fills the form, the search waits for a click. The
      // address this page mirrored itself, kept by a reload, gives only its
      // mode; the entries come from storage.
      const link = linkedForm(window.location.search);
      if (window.history.state?.formLink === mirrored.formLink) {
        if (link) store.mode = link.mode;
      } else if (link) {
        store.mode = link.mode;
        restoreForm(
          store,
          catalogForm.formDefaults,
          catalogForm.choices,
          link.entries,
        );
        saveForm(store);
      }
      selectMode(store.mode);
      minDate.value = data.defaults.start;
      groups.value = catalogForm.groups;
      ready.value = true;
    }

    function onEdit(event) {
      // Save only once the catalogs have set the form up.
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
      destination,
      formElement,
      filters,
      errors,
      filterErrors,
      failure,
      described,
      groups,
      minDate,
      laterDate,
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
      dateFields,
      nightFields,
      timeFields: computed(() =>
        timeFields.filter(
          ({ name }) => roundtrip.value || !roundtripOnly.has(name),
        ),
      ),
      onEdit,
      onPick,
      setDay,
      selectMode,
      submit() {
        if (blocked.value) {
          showFirstError();
          return;
        }
        submitSearch(store, fields.value, () =>
          window.confirm('Cancel the running search?'),
        );
      },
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
      novalidate
      @input="onEdit"
      @change="onEdit"
      @submit.prevent="submit"
    >
      <div class="fields">
        <picker-field
          v-model="form.origin"
          name="origin"
          label="Origins"
          placeholder="Choose origins"
          :options="groups.origin"
          :error="errors.byField.origin"
          @update:model-value="onPick('origin')"
        />
        <div v-for="date in dateFields" :key="date.name" class="field">
          <label
            >{{ date.label }}<input
              v-model="form[date.name]"
              :name="date.name"
              type="date"
              :min="
                (date.name === 'end'
                  ? laterDate(minDate, form.start)
                  : minDate) || null
              "
              required
              v-bind="described(date.name)"
          /></label>
          <!-- Outside the label, so the error is read as the field's
               description and does not become part of its name (ADR 0012). -->
          <p
            v-if="errors.byField[date.name]"
            :id="'error-' + date.name"
            class="field-error"
          >
            {{ errors.byField[date.name] }}
          </p>
        </div>
        <picker-field
          v-model="destination"
          class="destination-field"
          name="destination"
          label="Destinations"
          placeholder="Choose region or country"
          :options="groups.destination"
          :error="errors.byField.destination"
          @update:model-value="onPick('destination')"
        />
        <picker-field
          v-model="form.airlines"
          class="airline-field"
          label="Airlines"
          placeholder="All airlines"
          :options="groups.airlines"
          @update:model-value="onPick('airlines')"
        />
      </div>
      <div class="form-footer">
        <details ref="filters">
          <summary>
            More search filters<span v-if="filterErrors" class="error-mark">
              · {{ filterErrors }} {{ filterErrors === 1 ? 'error' : 'errors'
              }}</span
            >
          </summary>
          <div class="fields advanced-fields">
            <fieldset
              v-for="weekday in weekdays"
              :key="weekday.name"
              class="weekdays"
              v-bind="described(weekday.name)"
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
              <p
                v-if="errors.byField[weekday.name]"
                :id="'error-' + weekday.name"
                class="field-error"
              >
                {{ errors.byField[weekday.name] }}
              </p>
            </fieldset>
            <template v-if="roundtrip">
              <div
                v-for="nights in nightFields"
                :key="nights.name"
                class="field"
              >
                <label
                  >{{ nights.label }}<input
                    :value="form[nights.name]"
                    @input="form[nights.name] = $event.target.value"
                    :name="nights.name"
                    type="number"
                    min="0"
                    required
                    v-bind="described(nights.name)"
                /></label>
                <p
                  v-if="errors.byField[nights.name]"
                  :id="'error-' + nights.name"
                  class="field-error"
                >
                  {{ errors.byField[nights.name] }}
                </p>
              </div>
            </template>
            <time-field
              v-for="field in timeFields"
              :key="field.name"
              v-model="form[field.name]"
              :name="field.name"
              :label="field.label"
              :error="errors.byField[field.name]"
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
          <request-estimate
            :none="Boolean(errors.form || Object.keys(errors.byField).length)"
            :failure="failure"
          />
          <button class="primary" type="submit" :disabled="!ready || busy">
            Search flights
          </button>
        </div>
      </div>
      <p v-if="errors.form" class="form-error" tabindex="-1">
        {{ errors.form }}
      </p>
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
