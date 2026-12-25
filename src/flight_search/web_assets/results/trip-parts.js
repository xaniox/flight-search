import { computed } from '../vendor/vue.esm-browser.prod.js';
import {
  arrivalTime,
  atCheapest,
  dayLabel,
  daysLater,
  duration,
  flightNumbers,
  localTime,
  money,
  priceAge,
  staleLabel,
  staleTitle,
  stayLabel,
} from '../format.js';
import { priceChange } from '../refresh-marks.js';
import { connectionMarks } from '../view-model.js';
import CardRefresh from './card-refresh.js';

export const TripMetrics = {
  name: 'TripMetrics',
  props: { stay: Number, travel: Number },
  setup() {
    return {
      stayLabel,
      travelLabel: (travel) => `${duration(travel)} total travel time`,
    };
  },
  template: /* HTML */ `
    <p class="metrics">
      <span>{{ stayLabel(stay) }}</span>
      <span>{{ travelLabel(travel) }}</span>
    </p>
  `,
};

function segmentLines(option) {
  const stops = routeStops(option);
  return option.legs.flatMap((leg, index) => {
    const lines = [
      {
        attrs: {},
        text: `${leg.origin} ${localTime(leg.departure)} → ${leg.destination} `,
        // The arrival keeps its `+1` on its line.
        clock: arrivalTime(leg.departure, leg.arrival),
        after: ` · ${leg.airline_name} ${leg.airline}${leg.flight_number}`,
      },
    ];
    const stop = stops[index];
    if (stop) {
      lines.push({
        text: `Connection ${stop.place} · ${duration(option.layovers[index].minutes)}`,
        attrs: { class: 'connection' },
      });
    }
    return lines;
  });
}

export const TripSegments = {
  name: 'TripSegments',
  // `day`, if given, names the day of the flight in the heading.
  props: { label: String, option: Object, day: String },
  setup(props) {
    return {
      heading: () =>
        [
          props.label,
          ...(props.day ? [dayLabel(props.day)] : []),
          duration(props.option.duration),
        ].join(' · '),
      segmentLines,
    };
  },
  template: /* HTML */ `
    <section>
      <h3>{{ heading() }}</h3>
      <ul class="segments">
        <li v-for="line in segmentLines(option)" v-bind="line.attrs">
          {{ line.text }}<span v-if="line.clock" class="clock"
            >{{ line.clock }}</span
          >{{ line.after }}
        </li>
      </ul>
    </section>
  `,
};

// The connections of a flight, each as the airport with a mark of its
// length; a warning or a change of airport makes the mark amber.
function routeStops(option) {
  return connectionMarks(option).map((mark) => {
    const change = mark.next !== mark.airport;
    return {
      place: change ? `${mark.airport} ⇢ ${mark.next}` : mark.airport,
      mark: [
        duration(mark.minutes),
        ...(mark.warning ? [mark.warning] : []),
      ].join(' · '),
      warn: Boolean(mark.warning) || change,
    };
  });
}

// One connection: its airport, kept on one line, and the mark of its length
// (see .stop-mark).
const StopMark = {
  name: 'StopMark',
  props: { stop: Object },
  template: /* HTML */ `<span class="stop-mark"
    ><span class="stop-place">{{ stop.place }}</span>{{ ' ' }}<span
      class="stop"
      :class="{ warn: stop.warn }"
      >{{ stop.mark }}</span
    ></span
  >`,
};

// The route of a flight with a mark per connection and its duration:
// `MUC → ATH (8h 55m · night) → KGS · 12h 20m`.
export const RouteLine = {
  name: 'RouteLine',
  components: { StopMark },
  props: { option: Object },
  setup(props) {
    return {
      origin: () => props.option.legs[0].origin,
      destination: () => props.option.legs.at(-1).destination,
      stops: () => routeStops(props.option),
      length: () => duration(props.option.duration),
    };
  },
  template: /* HTML */ `
    <span class="route"
      >{{ origin() }}
      <template v-for="(stop, index) in stops()" :key="index"
        >→ <stop-mark :stop="stop" />
      </template>
      → {{ destination() }}
      <span v-if="!stops().length" class="tag">direct</span>
      · {{ length() }}</span
    >
  `,
};

// The connections of a flight as marks, `SKG 1h 20m`, or `direct`.
export const ConnectionMarks = {
  name: 'ConnectionMarks',
  components: { StopMark },
  props: { option: Object },
  setup(props) {
    return { stops: () => routeStops(props.option) };
  },
  template: /* HTML */ `
    <template v-for="(stop, index) in stops()" :key="index"
      ><stop-mark :stop="stop" />
    </template>
    <span v-if="!stops().length" class="tag">direct</span>
  `,
};

// A flight in brief, for the heads of a matrix: its times with `+1`, its
// connections and its one-way price with the flight numbers; with
// `airports` first `FRA → CIA`, where the flights of one side differ in them.
export const FlightBrief = {
  name: 'FlightBrief',
  components: { ConnectionMarks },
  props: { option: Object, airports: Boolean },
  setup(props) {
    return {
      localTime,
      airportsOf,
      later: () => daysLater(props.option.departure, props.option.arrival),
      single: () =>
        `${money(props.option.price, props.option.currency)} · ${flightNumbers(props.option)}`,
    };
  },
  template: /* HTML */ `
    <span v-if="airports" class="airports">{{ airportsOf(option) }}</span>
    <span class="when"
      ><span class="clock"
        >{{ localTime(option.departure) }} – {{ localTime(option.arrival) }}<sup
          v-if="later()"
          class="days"
          >+{{ later() }}</sup
        ></span
      ></span
    >
    <span class="brief"><connection-marks :option="option" /></span>
    <small>{{ single() }}</small>
  `,
};

// The airport a flight leaves from and the one it lands at: `FRA → CIA`.
export function airportsOf(option) {
  return `${option.legs[0].origin} → ${option.legs.at(-1).destination}`;
}

// The age of a stale price, `2d ago`, with the time it was cached in its
// title and with the long age `2 days ago` and that time in its accessible
// name; the server decides which price is stale (ADR 0010).
export const PriceAge = {
  name: 'PriceAge',
  props: { fetchedAt: String },
  setup(props) {
    return {
      short: () => priceAge(props.fetchedAt, new Date(), { short: true }),
      title: () => staleTitle(props.fetchedAt),
      label: () => staleLabel(props.fetchedAt, new Date()),
    };
  },
  template: /* HTML */ `<span
    class="price-age"
    role="img"
    :title="title()"
    :aria-label="label()"
    ><svg viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" /></svg
    >{{ short() }}</span
  >`,
};

// The price before a refresh, `was €89`; only the amount is struck through.
export const PriceWas = {
  name: 'PriceWas',
  props: { price: Number, currency: String },
  setup() {
    return { money };
  },
  template: /* HTML */ `<span class="price-was"
    >was <s>{{ money(price, currency) }}</s></span
  >`,
};

// A price in large type; one a refresh changed shows `was €89 ↓ €6` before it.
export const PriceAmount = {
  name: 'PriceAmount',
  components: { PriceWas },
  props: {
    total: Number,
    currency: String,
    prefix: { type: String, default: '' },
    was: Number,
  },
  setup(props) {
    return {
      money,
      change: computed(() => priceChange(props.total, props.was)),
      sum: () => `${props.prefix}${money(props.total, props.currency)}`,
    };
  },
  template: /* HTML */ `<span v-if="change" class="price-change"
      ><price-was :price="change.was" :currency="currency" />{{ ' ' }}<span
        class="price-delta"
        :class="change.cheaper ? 'down' : 'up'"
        role="img"
        :aria-label="money(change.difference, currency) + (change.cheaper ? ' cheaper' : ' dearer')"
        >{{ change.cheaper ? '↓' : '↑' }} {{ money(change.difference, currency)
        }}</span
      >{{ ' ' }}</span
    ><span class="total" data-testid="price">{{ sum() }}</span>`,
};

// `cheapest` or the surcharge over the cheapest, like `+€4`.
export const PriceMark = {
  name: 'PriceMark',
  props: { surcharge: Number, currency: String },
  setup(props) {
    return {
      cheapest: () => atCheapest(props.surcharge),
      delta: () => `+${money(props.surcharge, props.currency)}`,
    };
  },
  template: /* HTML */ `<span
      v-if="cheapest()"
      class="best"
      data-testid="price-mark"
      >cheapest</span
    ><span v-else class="delta" data-testid="price-mark">{{ delta() }}</span>`,
};

// A price and below it its mark, if a surcharge is given. A stale price shows
// its age left of the price, as a button where `refresh` names the target.
export const PriceBox = {
  name: 'PriceBox',
  components: { CardRefresh, PriceAge, PriceAmount, PriceMark },
  props: {
    surcharge: { type: Number, default: null },
    total: Number,
    currency: String,
    stale: Boolean,
    fetchedAt: String,
    // See cardTarget.
    refresh: Object,
    was: Number,
  },
  template: /* HTML */ `
    <span class="pricebox">
      <span class="price-line"
        ><template v-if="stale"
          ><card-refresh
            v-if="refresh"
            :target="refresh"
            :fetched-at="fetchedAt" /><price-age
            v-else
            :fetched-at="fetchedAt" /></template
        ><price-amount :total="total" :currency="currency" :was="was"
      /></span>
      <span v-if="surcharge !== null" class="marks"
        ><price-mark :surcharge="surcharge" :currency="currency"
      /></span>
    </span>
  `,
};

export const BookingLinks = {
  name: 'BookingLinks',
  // Pairs of [url, label] for Google Flights; a link without url is left out.
  // The round trip is the primary link.
  props: { links: Array },
  template: /* HTML */ `
    <div class="booking-links">
      <template v-for="[url, label] in links" :key="label">
        <a
          v-if="url"
          :class="label === 'Round trip' ? 'primary' : 'outline'"
          :href="url"
          :aria-label="'Google Flights: ' + label"
          target="_blank"
          rel="noopener noreferrer"
        >
          {{ label }} ↗
        </a>
      </template>
    </div>
  `,
};
