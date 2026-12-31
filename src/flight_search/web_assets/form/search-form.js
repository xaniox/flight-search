import {
  computed,
  nextTick,
  onBeforeUnmount,
  ref,
  shallowRef,
  watch,
} from '../vendor/vue.esm-browser.prod.js';
import { json } from '../api.js';
import { cabinLabel, cabinOptions, countLabel, dateRange } from '../format.js';
import { ADULT_COUNTS } from '../market-compare.js';
import {
  dayOptions,
  dayValues,
  currentRun,
  destinationPick,
  emptyForm,
  linkedForm,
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
import { hasResults } from '../view-model.js';
import PickerField from '../picker/picker-field.js';
import { fromCatalogs, withChosen } from './catalog-options.js';
import {
  destinationHint,
  fieldErrors,
  unknownChoices,
} from './field-errors.js';
import RequestEstimate from './request-estimate.js';
import TimeField from './time-field.js';

const directions = [
  { name: 'depart_days', legend: 'Departure days', id: 'departure-days' },
  { name: 'return_days', legend: 'Return days', id: 'return-days' },
].map((direction) => ({
  ...direction,
  times: timeFields.filter(
    ({ name }) => roundtripOnly.has(name) === roundtripOnly.has(direction.name),
  ),
}));

// The fields inside "More search filters".
const filterFields = new Set([
  'depart_days',
  'return_days',
  'min_nights',
  'max_nights',
  'adults',
  'max_stops',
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
const adultMin = ADULT_COUNTS[0];
const adultMax = ADULT_COUNTS.at(-1);
const stopOptions = [
  ['ANY', 'Any'],
  ['0', 'Non-stop'],
  ['1', 'Up to 1'],
  ['2', 'Up to 2'],
];
// `Up to 1 stop`, also away from the legend `Max. stops`.
const stopText = ([value, label]) =>
  value === '0' ? label : `${label} ${value === '1' ? 'stop' : 'stops'}`;
const stopAliases = new Map([
  ['NON_STOP', '0'],
  ['NONSTOP', '0'],
  ['ONE_STOP', '1'],
  ['ONE_STOP_OR_FEWER', '1'],
  ['2+', '2'],
  ['TWO_PLUS_STOPS', '2'],
  ['TWO_OR_FEWER_STOPS', '2'],
]);

// Display recognized link and config values without changing their spelling.
function selectedStopLimit(value) {
  const code = value.trim().toUpperCase();
  if (/^[+-]?\d+$/.test(code)) {
    const count = Number(code);
    return count < 0 ? 'ANY' : String(Math.min(count, 2));
  }
  return stopAliases.get(code) ?? code;
}

const validityFlags = [
  'valueMissing',
  'rangeUnderflow',
  'rangeOverflow',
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
    .map(({ name, type, min, max, validity }) => ({
      name,
      type,
      min,
      max,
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

export default {
  name: 'SearchForm',
  components: { PickerField, RequestEstimate, TimeField },
  setup() {
    const store = useStore();
    const opening = {
      search: window.location.search,
      tab: window.history.state?.tab,
    };
    let pendingLink = linkedForm(opening.search);
    // Keep edits before catalog setup outside the forms used for mode switching.
    const draft = ref(emptyForm());
    const form = computed(() => store.forms[store.mode] ?? draft.value);
    // The destination picker sees the three destination lists as one
    // list; a choice writes all three in one step.
    const destination = computed({
      get: () => destinationPick(form.value),
      set: (values) => Object.assign(form.value, pickedDestination(values)),
    });
    // The options of the catalogs, and with them the codes the form chooses
    // that no catalog knows, marked unknown, so their chips show; a removed
    // unknown code is no longer offered.
    const catalogGroups = shallowRef(null);
    const groups = computed(() =>
      catalogGroups.value ? withChosen(catalogGroups.value, form.value) : {},
    );
    // The destination and airline values no catalog knows, kept from the
    // config, a link or a saved form. Only destination values carry a
    // prefix, so the two pickers' values cannot meet.
    const unknown = computed(
      () =>
        new Set(
          [
            ...(groups.value.destination ?? []),
            ...(groups.value.airlines ?? []),
          ]
            .flatMap(({ options }) => options)
            .filter((option) => option.unknown)
            .map(({ value }) => value),
        ),
    );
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
        const findings = [
          ...browserFindings(formElement.value),
          ...unknownChoices(
            'destination',
            destination.value,
            unknown.value,
            catalogForm.unknownMessages,
          ),
          ...unknownChoices(
            'airlines',
            form.value.airlines,
            unknown.value,
            catalogForm.unknownMessages,
          ),
        ];
        const request = { mode: store.mode, ...fields.value };
        const check = JSON.stringify([request, findings]);
        if (check === checked) return;
        checked = check;
        invalid.value = findings;
        if (pendingLink) {
          pendingLink = null;
          if (!findings.length)
            submitSearch(store, fields.value, () => false, opening);
        } else updateEstimate(store, request, findings.length > 0);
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
    const destinationWarning = computed(() =>
      destinationHint(
        errors.value,
        store.estimate,
        failure.value,
        store.estimateStale,
      ),
    );
    const filterErrors = computed(
      () =>
        Object.keys(errors.value.byField).filter((name) =>
          filterFields.has(name),
        ).length,
    );
    const filterDigest = computed(() => {
      const digest = [];
      const adults = Number(form.value.adults);
      if (
        adults > 1 &&
        ADULT_COUNTS.includes(adults) &&
        !errors.value.byField.adults
      )
        digest.push(`${adults} adults`);

      const stops = selectedStopLimit(form.value.max_stops);
      const option = stopOptions.find(([value]) => value === stops);
      if (option && stops !== 'ANY' && !errors.value.byField.max_stops)
        digest.push(stopText(option));
      return digest;
    });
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
      // Keep validation priority when controls move in the responsive grid.
      const [first] = Object.keys(errors.value.byField);
      const target = formElement.value.querySelector(
        `[aria-describedby="error-${CSS.escape(first ?? '')}"]`,
      );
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
    const run = computed(() => currentRun(store));
    const hasRunResults = computed(
      () => run.value && hasResults(store.mode, run.value.data),
    );
    const collapsed = computed(() => Boolean(run.value?.formCollapsed));
    const summary = computed(() => {
      const {
        origin,
        start,
        end,
        adults,
        cabin,
        max_stops: stops,
      } = form.value;
      const destinations = groups.value.destination
        ?.flatMap((group) => group.options)
        .filter((option) => destination.value.includes(option.value))
        .map((option) => option.label);
      const dates = start && end ? dateRange(start, end) : start || end;
      const limit = stopOptions.find(
        ([value]) => value === selectedStopLimit(stops),
      );
      return {
        route: [origin.join(', '), destinations?.join(', ')].join(' → '),
        details: [
          roundtrip.value ? 'Round trip' : 'One-way',
          dates,
          countLabel(Number(adults), 'adult', 'adults'),
          cabinLabel(cabin),
          limit && stopText(limit),
        ]
          .filter(Boolean)
          .join(' · '),
      };
    });
    // A link reads the cache without an estimate; the open form shows one
    // before a search starts (ADR 0005).
    watch(
      () => busy.value || collapsed.value,
      (held) => {
        if (held || blocked.value || store.estimate || store.estimatePending)
          return;
        updateEstimate(store, { mode: store.mode, ...fields.value });
      },
    );
    function toggleForm() {
      run.value.formCollapsed = !collapsed.value;
    }
    const cacheNotice = computed(() => {
      if (run.value?.data.cache_coverage === 'empty')
        return 'No cached results. Search flights to get results.';
      if (run.value?.data.cache_coverage === 'partial')
        return 'Cached results are incomplete. Search flights for the missing results.';
      return '';
    });
    let catalogForm;

    async function initialize() {
      const data = await json('/api/catalogs');
      catalogForm = fromCatalogs(data);
      catalogGroups.value = catalogForm.groups;
      const link = pendingLink;
      if (link) {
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
    function onPick() {
      if (!ready.value) return;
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
      destinationWarning,
      filterErrors,
      filterDigest,
      failure,
      described,
      groups,
      minDate,
      laterDate,
      ready,
      busy,
      run,
      hasRunResults,
      collapsed,
      summary,
      cacheNotice,
      toggleForm,
      status,
      roundtrip,
      directions: computed(() =>
        directions.filter(
          ({ name }) => roundtrip.value || !roundtripOnly.has(name),
        ),
      ),
      days: dayOptions,
      dateFields,
      nightFields,
      cabinOptions,
      adultMin,
      adultMax,
      stopOptions,
      selectedStopLimit,
      onEdit,
      onPick,
      setDay,
      selectMode,
      submit() {
        if (blocked.value) {
          if (collapsed.value) toggleForm();
          nextTick(showFirstError);
          return;
        }
        submitSearch(store, fields.value, () =>
          window.confirm('Cancel the running search?'),
        );
      },
    };
  },
  template: /* HTML */ `
    <div
      v-if="hasRunResults"
      class="search-summary"
      :class="{ folded: collapsed }"
    >
      <div v-if="collapsed">
        <strong class="search-route">{{ summary.route }}</strong>
        <p class="search-details muted">{{ summary.details }}</p>
      </div>
      <button class="search-toggle" type="button" @click="toggleForm">
        {{ collapsed ? 'Edit search' : 'Hide search' }}
      </button>
    </div>
    <form
      v-if="form"
      id="search"
      class="search-form"
      :key="roundtrip"
      ref="formElement"
      aria-label="Flight search"
      novalidate
      :hidden="collapsed"
      @input="onEdit"
      @change="onEdit"
      @submit.prevent="submit"
    >
      <div class="search-mode-fields">
        <div class="field">
          <span class="trip-label">Trip type</span>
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
        </div>
        <picker-field
          v-model="form.cabin"
          single
          select-only
          name="cabin"
          label="Cabin"
          placeholder="Choose cabin"
          :options="cabinOptions"
          :error="errors.byField.cabin"
          @update:model-value="onPick()"
        />
      </div>
      <div class="search-card">
        <div class="fields search-fields">
          <picker-field
            v-model="form.origin"
            class="origin-field"
            name="origin"
            label="Origins"
            placeholder="Choose origins"
            :options="groups.origin"
            :error="errors.byField.origin"
            @update:model-value="onPick()"
          />
          <picker-field
            v-model="destination"
            class="destination-field"
            name="destination"
            label="Destinations"
            placeholder="Choose region or country"
            :options="groups.destination"
            :error="errors.byField.destination"
            :warning="destinationWarning"
            @update:model-value="onPick()"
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
            v-model="form.airlines"
            class="airline-field"
            name="airlines"
            label="Airlines"
            placeholder="All airlines"
            :options="groups.airlines"
            :error="errors.byField.airlines"
            @update:model-value="onPick()"
          />
        </div>
        <div class="form-footer">
          <details ref="filters">
            <summary>
              More search filters
              <span v-if="filterDigest.length" class="filter-digest">
                <span
                  v-for="value in filterDigest"
                  :key="value"
                  class="filter-digest-value"
                >
                  {{ value }}
                </span>
              </span>
              <span v-if="filterErrors" class="error-mark">
                · {{ filterErrors }} {{ filterErrors === 1 ? 'error' : 'errors'
                }}</span
              >
            </summary>
            <div class="travel-filters">
              <div class="field">
                <label
                  >Adults
                  <input
                    :value="form.adults"
                    @input="form.adults = $event.target.value"
                    name="adults"
                    type="number"
                    :min="adultMin"
                    :max="adultMax"
                    required
                    v-bind="described('adults')"
                  />
                </label>
                <p
                  v-if="errors.byField.adults"
                  id="error-adults"
                  class="field-error"
                >
                  {{ errors.byField.adults }}
                </p>
              </div>
              <fieldset
                class="weekdays stop-filter"
                v-bind="described('max_stops')"
              >
                <legend>Max. stops</legend>
                <div class="day-options">
                  <label v-for="[value, label] in stopOptions" :key="value">
                    <input
                      type="radio"
                      name="max_stops"
                      :value="value"
                      :checked="selectedStopLimit(form.max_stops) === value"
                      @change="form.max_stops = value"
                    /><span>{{ label }}</span>
                  </label>
                </div>
                <p
                  v-if="errors.byField.max_stops"
                  id="error-max_stops"
                  class="field-error"
                >
                  {{ errors.byField.max_stops }}
                </p>
              </fieldset>
            </div>
            <div class="advanced-fields">
              <div
                v-for="direction in directions"
                :key="direction.name"
                class="direction-filters"
              >
                <fieldset class="weekdays" v-bind="described(direction.name)">
                  <legend>{{ direction.legend }}</legend>
                  <div class="day-options" :id="direction.id">
                    <label v-for="[value, label] in days" :key="value">
                      <input
                        type="checkbox"
                        :name="direction.name"
                        :value="value"
                        :checked="form[direction.name].includes(value)"
                        @change="setDay(direction.name, value, $event.target.checked)"
                      /><span>{{ label }}</span>
                    </label>
                  </div>
                  <p
                    v-if="errors.byField[direction.name]"
                    :id="'error-' + direction.name"
                    class="field-error"
                  >
                    {{ errors.byField[direction.name] }}
                  </p>
                </fieldset>
                <time-field
                  v-for="field in direction.times"
                  :key="field.name"
                  v-model="form[field.name]"
                  :name="field.name"
                  :label="field.label"
                  :error="errors.byField[field.name]"
                />
              </div>
              <div v-if="roundtrip" class="night-filters">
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
              </div>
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
        <p v-if="errors.form" id="error-form" class="form-error" tabindex="-1">
          {{ errors.form }}
        </p>
      </div>
    </form>
    <div v-if="cacheNotice" class="status" role="status">
      <p>{{ cacheNotice }}</p>
      <button
        v-if="collapsed"
        class="outline"
        type="button"
        :disabled="busy"
        @click="submit"
      >
        Search flights
      </button>
    </div>
    <p v-if="run?.linkedFlightMissing" class="status" role="status">
      The linked flight is not in the cached results.
    </p>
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
