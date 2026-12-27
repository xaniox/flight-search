import {
  computed,
  nextTick,
  onMounted,
  onUnmounted,
  ref,
  watch,
} from '../vendor/vue.esm-browser.prod.js';
import {
  cancelMarketCompare,
  closeMarketCompare,
  comparisonInTheWay,
  sameComparisonTarget,
  setMarketCompareAdults,
  setMarketCompareThorough,
  startMarketCompare,
  useStore,
} from '../store.js';
import {
  countLabel,
  countryName,
  dayLabel,
  elapsedTime,
  flightNumbers,
} from '../format.js';
import {
  ADULT_COUNTS,
  dialogView,
  endLine,
  estimateDuration,
  gapsOf,
  missingFlights,
  stepsOf,
  tripLabel,
  vendorPagesLabel,
} from '../market-compare.js';
import MarketCompareResult from './market-compare-result.js';
import { TripSegments } from './trip-parts.js';

const WarningBar = {
  name: 'WarningBar',
  template: /* HTML */ `
    <div class="warning-bar">
      <svg class="warning-icon" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="9" />
        <path d="M12 6v7m0 2v2" />
      </svg>
      <div><slot /></div>
    </div>
  `,
};

// The steps of a running comparison and the time since its start.
const ComparisonSteps = {
  name: 'ComparisonSteps',
  props: { comparison: Object },
  setup(props) {
    const now = ref(Date.now());
    const clock = setInterval(() => (now.value = Date.now()), 1000);
    onUnmounted(() => clearInterval(clock));
    const opened = now.value;
    return {
      steps: computed(() => stepsOf(props.comparison)),
      elapsed: computed(() => {
        const start = Date.parse(props.comparison.started_at) || opened;
        return elapsedTime((now.value - start) / 1000);
      }),
    };
  },
  template: /* HTML */ `
    <ol class="market-steps market-panel">
      <li v-for="(step, index) in steps" :key="index" :class="step.state">
        <span class="step-number" aria-hidden="true"
          >{{ step.state === 'done' ? '✓' : index + 1 }}</span
        >
        <div>
          <div class="market-row">
            <strong class="step-title">{{ step.title }}</strong>
            <span v-if="step.state === 'waiting'">Waiting</span>
            <span v-else-if="step.state === 'done'" class="good"
              >{{ step.done }} of {{ step.total }}</span
            >
            <span v-else class="step-progress">
              <small class="market-hint">{{ elapsed }} elapsed</small>
              <strong aria-live="polite"
                >{{ step.done }} of {{ step.total }} {{ step.unit }}</strong
              >
            </span>
          </div>
          <progress
            v-if="step.state === 'running'"
            :value="step.done"
            :max="Math.max(1, step.total)"
            :aria-label="step.title"
          ></progress>
        </div>
      </li>
    </ol>
  `,
};

// The dialog of one market comparison: its options, its progress, what is
// missing in the own market, or its result, also that of an earlier comparison
// from the history. It stays mounted while the job streams and only reads the
// run's comparison and the estimate.
export default {
  name: 'MarketCompareDialog',
  components: {
    ComparisonSteps,
    MarketCompareResult,
    TripSegments,
    WarningBar,
  },
  setup() {
    const store = useStore();
    const element = ref(null);
    const title = ref(null);
    const dialog = store.marketDialog;
    // The options stay until a start, also when the chosen adults have a result.
    const choosing = ref(false);
    // The way back from the options leads to the stored comparison, also past
    // one of this session that was cancelled or failed.
    const backToStored = ref(false);
    const session = computed(() => {
      const current = store.runs[dialog.mode]?.comparison;
      return current &&
        !backToStored.value &&
        sameComparisonTarget(current.target, dialog)
        ? current
        : null;
    });
    const stored = computed(() => dialog.estimate?.stored ?? null);
    const comparison = computed(() => session.value ?? stored.value);
    const view = computed(() =>
      dialog.standaloneQuery && dialog.error
        ? 'unavailable'
        : dialogView({
            comparison: session.value,
            stored: stored.value,
            choosing: choosing.value,
            loading: !dialog.estimate && !dialog.error,
          }),
    );
    const inTheWay = computed(() => comparisonInTheWay(store.runs, dialog));
    const ended = computed(() => ['result', 'stored'].includes(view.value));
    onMounted(() => element.value.showModal());
    watch(view, async () => {
      await nextTick();
      title.value?.focus();
    });

    // The itinerary is independent of the adult count; keep the last known
    // target while a new count's estimate loads so the header does not vanish.
    const target = computed(
      () =>
        comparison.value?.target ??
        dialog.target ??
        dialog.estimate?.target ??
        null,
    );
    const own = computed(() => {
      const code = comparison.value?.current ?? dialog.estimate?.current;
      return code ? countryName(code) : null;
    });
    const subtitle = computed(() =>
      ended.value
        ? endLine(comparison.value)
        : [
            ...(own.value ? [own.value, 'Current market'] : []),
            countLabel(dialog.adults, 'adult', 'adults'),
            ...(dialog.thorough ? ['Thorough'] : []),
          ].join(' · '),
    );

    async function start(options) {
      await startMarketCompare(store, options);
      if (dialog.error) return;
      choosing.value = false;
      backToStored.value = false;
    }
    function chooseAgain() {
      const thorough = comparison.value.passes > 1;
      if (thorough !== dialog.thorough)
        setMarketCompareThorough(store, thorough);
      choosing.value = true;
    }
    function showStored() {
      backToStored.value = true;
      choosing.value = false;
    }
    return {
      dialog,
      comparison,
      stored,
      view,
      inTheWay,
      ended,
      target,
      own,
      subtitle,
      element,
      title,
      ADULT_COUNTS,
      // The flights are folded where they would push the start button out of
      // the window.
      wide: matchMedia('(width > 580px)').matches,
      flights: computed(() =>
        [
          ['Outbound', target.value?.outbound],
          ['Return', target.value?.return],
        ]
          .filter(([, leg]) => leg)
          .map(([direction, leg]) => ({
            label: target.value.return ? direction : 'Flight',
            day: leg.date,
            option: { ...leg, legs: leg.flights },
          })),
      ),
      secondLoads: computed(() =>
        dialog.thorough
          ? 'Both vendor lists are combined.'
          : 'Incomplete vendor lists are checked a second time.',
      ),
      gaps: computed(() => gapsOf(comparison.value)),
      missing: computed(() => missingFlights(comparison.value)),
      countLabel,
      dayLabel,
      estimateDuration,
      flightNumbers,
      tripLabel,
      vendorPagesLabel,
      chooseAgain,
      showStored,
      start: () => start(),
      startAllMarkets: () => start({ allMarkets: true }),
      close: () => closeMarketCompare(store),
      cancel: () => cancelMarketCompare(store),
      setThorough: (value) => {
        choosing.value = true;
        setMarketCompareThorough(store, value);
      },
      setAdults: (value) => {
        choosing.value = true;
        setMarketCompareAdults(store, value);
      },
    };
  },
  template: /* HTML */ `
    <dialog
      ref="element"
      class="market-dialog"
      :class="{ wide: ended }"
      aria-labelledby="market-dialog-title"
      @close="close"
    >
      <div class="market-head">
        <div class="market-row">
          <div>
            <h2 id="market-dialog-title" ref="title" tabindex="-1">
              Market prices
            </h2>
            <p class="muted market-subtitle">{{ subtitle }}</p>
          </div>
          <button type="button" class="outline market-close" @click="close">
            Close
          </button>
        </div>
        <details v-if="target" :open="wide && view === 'options'">
          <summary class="market-fold">{{ tripLabel(target) }}</summary>
          <div
            class="trip-segments market-flights"
            :class="{ 'two-directions': flights.length > 1 }"
          >
            <trip-segments
              v-for="flight in flights"
              :key="flight.label"
              :label="flight.label"
              :day="flight.day"
              :option="flight.option"
            />
          </div>
        </details>
      </div>

      <div class="market-body">
        <p v-if="dialog.error" class="error" role="alert">{{ dialog.error }}</p>

        <div
          v-if="(ended || view === 'stopped') && (comparison.error || gaps.length)"
          role="alert"
        >
          <p v-if="comparison.error" class="error">{{ comparison.error }}</p>
          <warning-bar v-if="gaps.length">
            <p v-for="gap in gaps" :key="gap">{{ gap }}</p>
          </warning-bar>
        </div>

        <p v-if="view === 'loading'" class="muted">Loading …</p>

        <template v-else-if="view === 'options'">
          <section class="market-panel">
            <h3 v-if="dialog.estimate">
              Compare {{ countLabel(dialog.estimate.markets, 'market',
              'markets') }}
            </h3>
            <h3 v-else>Compare markets</h3>
            <p v-if="own">
              We check {{ own }} first. If {{ target?.return ? 'either' : 'the'
              }} flight is missing, you decide whether to continue.
            </p>
            <div class="market-options">
              <label class="market-option market-adults">
                <strong>Adults</strong>
                <select
                  class="market-select"
                  :value="dialog.adults"
                  :disabled="dialog.starting"
                  @change="setAdults($event.target.value)"
                >
                  <option
                    v-for="count in ADULT_COUNTS"
                    :key="count"
                    :value="count"
                  >
                    {{ count }}
                  </option>
                </select>
              </label>
              <label class="check market-option">
                <input
                  type="checkbox"
                  :checked="dialog.thorough"
                  :disabled="dialog.starting"
                  @change="setThorough($event.target.checked)"
                />
                <span>
                  <strong>Thorough</strong>
                  <small class="market-hint"
                    >Check every booking page twice.</small
                  >
                </span>
              </label>
            </div>
          </section>
          <template v-if="dialog.estimate">
            <p>
              <strong
                >Allow {{ estimateDuration(dialog.estimate.estimated_seconds)
                }}.</strong
              >
              <span v-if="dialog.estimate.over_limit" class="warning">
                ≈ {{ dialog.estimate.requests }} search requests, above the
                request limit.
              </span>
            </p>
          </template>
          <p v-else-if="!dialog.error" class="muted">Estimating requests …</p>
          <p v-if="inTheWay" class="warning" role="status">
            A market comparison is already running for {{ inTheWay }}.
          </p>
          <warning-bar>
            Google may temporarily block other searches from your IP address.
          </warning-bar>
          <details class="market-more muted">
            <summary class="market-fold">How the comparison works</summary>
            <p v-if="target?.return">
              We compare two separate tickets with one round-trip ticket, which
              we price in your market and the cheapest others.
            </p>
            <p>
              If a flight has no vendor price, we use its price in the flight
              results.
            </p>
            <p v-if="dialog.estimate" aria-live="polite">
              ≈ {{ dialog.estimate.requests }} search requests · ≈ {{
              vendorPagesLabel(dialog.estimate) }} booking page loads. {{
              secondLoads }}
            </p>
            <p>
              An offscreen Chrome window opens the booking pages one by one. It
              pauses at random and slows down when Google returns empty pages.
            </p>
          </details>
        </template>

        <comparison-steps
          v-else-if="view === 'running'"
          :comparison="comparison"
        />

        <template v-else-if="view === 'stopped'">
          <section class="market-panel">
            <p class="muted">
              Comparison stopped · {{ comparison.search.done }} of {{
              countLabel(comparison.search.total, 'market', 'markets') }}
              checked
            </p>
            <h3>{{ missing.title }}</h3>
            <div class="market-found">
              <div
                v-for="flight in missing.flights"
                :key="flight.label"
                class="market-row"
              >
                <div>
                  <strong
                    >{{ flight.label }} · {{ dayLabel(flight.leg.date)
                    }}</strong
                  >
                  <small class="market-hint"
                    >{{ flight.leg.route }} · {{ flightNumbers({ legs:
                    flight.leg.flights }) }}</small
                  >
                </div>
                <strong :class="flight.found === 'Found' ? 'good' : 'warning'"
                  >{{ flight.found }}</strong
                >
              </div>
            </div>
          </section>
          <warning-bar>
            Google Flights did not list every flight there; it may still be
            available. Without a price for {{ own }} we can compare prices, but
            not calculate savings.
          </warning-bar>
          <p v-if="dialog.estimate">
            <strong
              >Allow {{ estimateDuration(dialog.estimate.estimated_seconds)
              }}.</strong
            >
          </p>
        </template>

        <market-compare-result v-else-if="ended" :comparison="comparison" />
      </div>

      <div
        v-if="view !== 'loading' && view !== 'unavailable'"
        class="market-foot"
      >
        <template v-if="view === 'options'">
          <button
            v-if="stored"
            type="button"
            class="link market-action"
            :disabled="dialog.starting"
            @click="showStored"
          >
            Back to stored comparison
          </button>
          <button
            type="button"
            class="primary market-action"
            :disabled="dialog.starting || !dialog.estimate || inTheWay"
            @click="start"
          >
            {{ dialog.starting ? 'Comparison starting …' : 'Start comparison' }}
          </button>
        </template>
        <template v-else-if="view === 'running'">
          <p class="muted">
            Closing this dialog leaves the comparison running.
          </p>
          <button type="button" class="outline market-action" @click="cancel">
            Cancel comparison
          </button>
        </template>
        <template v-else-if="view === 'stopped'">
          <button
            type="button"
            class="outline market-action"
            @click="chooseAgain"
          >
            Back to options
          </button>
          <button
            type="button"
            class="primary market-action"
            :disabled="dialog.starting"
            @click="startAllMarkets"
          >
            Check all markets anyway
          </button>
        </template>
        <template v-else>
          <p v-if="view === 'stored'" class="muted">
            Use Google to book a stored offer.
          </p>
          <p v-else class="muted">
            If a vendor link expires, use Google to open the same flight.
          </p>
          <button
            v-if="!dialog.standaloneQuery"
            type="button"
            class="outline market-action"
            @click="chooseAgain"
          >
            Compare again
          </button>
        </template>
      </div>
    </dialog>
  `,
};
