import {
  arrivalTime,
  duration,
  localTime,
  money,
  stayLabel,
} from '../format.js';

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
    const layover = option.layovers[index];
    const next = option.legs[index + 1];
    if (layover && next) {
      const airport =
        layover.airport === next.origin
          ? layover.airport
          : `${layover.airport} ⇢ ${next.origin}`;
      lines.push({
        text: `Connection ${airport} · ${duration(layover.minutes)}`,
        attrs: { class: 'connection' },
      });
    }
    return lines;
  });
}

export const TripSegments = {
  name: 'TripSegments',
  props: { label: String, option: Object },
  setup(props) {
    return {
      heading: () => `${props.label} · ${duration(props.option.duration)}`,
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

export const PriceBox = {
  name: 'PriceBox',
  props: {
    surcharge: Number,
    total: Number,
    currency: String,
    prefix: { type: String, default: '' },
  },
  setup(props) {
    return {
      delta: () => `+${money(Math.max(0, props.surcharge), props.currency)}`,
      sum: () => `${props.prefix}${money(props.total, props.currency)} total`,
    };
  },
  template: /* HTML */ `
    <span class="pricebox">
      <span class="delta">{{ delta() }}</span>
      <small>{{ sum() }}</small>
    </span>
  `,
};

export const BookingLinks = {
  name: 'BookingLinks',
  // Pairs of [url, label] for Google Flights; a link without url is left out.
  props: { links: Array },
  template: /* HTML */ `
    <div class="booking-links">
      <template v-for="[url, label] in links" :key="label">
        <a
          v-if="url"
          class="outline"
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
