import { computed, onMounted, ref } from '../vendor/vue.esm-browser.prod.js';
import {
  cancelMarketCompare,
  closeMarketCompare,
  sameComparisonTarget,
  setMarketCompareThorough,
  startMarketCompare,
  useStore,
} from '../store.js';
import {
  countLabel,
  countryName,
  dateLabel,
  duration,
  localTime,
  money,
} from '../format.js';

const statusLabels = {
  not_seen: 'not seen',
  no_price: 'no price',
  currency_mismatch: 'different currency',
  failed: 'failed',
};

const statusOf = (market) =>
  statusLabels[market.status] ??
  statusLabels[market.outbound?.status] ??
  'not checked';

// A row is listed when it has a ranking total; `status` keeps older payloads.
function isRanked(market) {
  return market.ranked ?? market.status === 'priced';
}

function usesShoppingFallback(market) {
  return market.confirmation_status !== 'full' && market.ranking_total != null;
}

function totalLabel(market, currency) {
  if (market.ranking_total != null)
    return money(market.ranking_total, currency);
  if (market.total != null) return money(market.total, currency);
  return statusOf(market);
}

function estimateDuration(seconds) {
  const minutes = Math.max(1, Math.round((seconds ?? 0) / 60));
  return countLabel(minutes, 'minute', 'minutes');
}

// One market's leg, priced or with the reason it is not part of the ranking.
function legLabel(leg, currency) {
  if (!leg) return '—';
  if (leg.status === 'priced' && leg.price != null)
    return money(leg.price, leg.currency ?? currency);
  return statusLabels[leg.status] ?? leg.status;
}

function confirmedLabel(market, currency) {
  if (market.confirmed_total == null) return '—';
  const partial =
    market.confirmation_status === 'partial' ? ' · partially confirmed' : '';
  return `${money(market.confirmed_total, currency)}${partial}`;
}

function vendorLinks(market) {
  const seen = new Set();
  const links = [];
  for (const confirmed of [
    market.outbound?.confirmed,
    market.return?.confirmed,
  ]) {
    if (confirmed?.status !== 'full') continue;
    const label =
      confirmed.vendor ||
      (confirmed.airline_direct ? 'Airline direct' : 'Provider');
    const key = `${label}|${confirmed.booking_url ?? ''}`;
    if (seen.has(key)) continue;
    seen.add(key);
    links.push({ label, url: confirmed.booking_url });
  }
  return links;
}

function itineraryLines(leg) {
  return (leg?.flights ?? []).map(
    (flight) =>
      `${flight.origin} ${localTime(flight.departure)} → ${flight.destination} ${localTime(flight.arrival)} · ${flight.airline_name} ${flight.airline}${flight.flight_number}`,
  );
}

function stopLabel(leg) {
  if (leg?.stops == null) return '';
  return leg.stops === 0
    ? 'direct'
    : `${leg.stops} ${leg.stops === 1 ? 'stop' : 'stops'}`;
}

function marketLinkLabel(market) {
  return market.status === 'priced' ? 'Open' : 'Search';
}

function marketLinkAria(market) {
  return `Open Google Flights in ${countryName(market.code)}`;
}

function deltaLabel(value, currency) {
  if (value == null) return '—';
  if (value === 0) return 'current';
  return `${value > 0 ? '+' : ''}${money(value, currency)}`;
}

// The dialog of one market comparison. It stays mounted
// while the job streams and only reads its rows from the run's comparison.
export default {
  name: 'MarketCompareDialog',
  setup() {
    const store = useStore();
    const element = ref(null);
    onMounted(() => element.value.showModal());
    const showAll = ref(false);
    const dialog = store.marketDialog;
    const comparison = computed(() => {
      const current = store.runs[dialog.mode]?.comparison;
      return current && sameComparisonTarget(current.target, dialog)
        ? current
        : null;
    });
    const target = computed(
      () => comparison.value?.target ?? dialog.estimate?.target ?? null,
    );
    const currency = computed(
      () =>
        comparison.value?.currency ||
        dialog.estimate?.currency ||
        target.value?.currency ||
        'EUR',
    );
    const hasReturn = computed(() => Boolean(target.value?.return));
    const itinerary = computed(() => {
      if (!target.value) return [];
      return [
        { label: 'Outbound', leg: target.value.outbound },
        target.value.return
          ? { label: 'Return', leg: target.value.return }
          : null,
      ].filter(Boolean);
    });
    const winnerMarket = computed(() =>
      comparison.value?.markets?.find(
        (market) => market.code === comparison.value.winner,
      ),
    );
    const markets = computed(() => comparison.value?.markets ?? []);
    const rows = computed(() =>
      markets.value.filter((market) => showAll.value || isRanked(market)),
    );
    const hiddenCount = computed(
      () => markets.value.filter((market) => !isRanked(market)).length,
    );
    const searchProgress = computed(() => {
      const current = comparison.value;
      return (
        current?.search ?? {
          done: current?.done ?? 0,
          total: current?.total ?? 0,
        }
      );
    });
    const vendorProgress = computed(
      () => comparison.value?.vendors ?? { done: 0, total: 0 },
    );
    const progress = computed(() =>
      comparison.value?.phase === 'vendors'
        ? vendorProgress.value
        : searchProgress.value,
    );
    const canStart = computed(
      () =>
        !dialog.blocked &&
        comparison.value?.status !== 'running' &&
        (Boolean(dialog.estimate) || Boolean(comparison.value)),
    );
    const startLabel = computed(() => {
      if (dialog.starting) return 'Comparison starting …';
      return comparison.value ? 'Compare again' : 'Start comparison';
    });
    return {
      dialog,
      comparison,
      target,
      currency,
      hasReturn,
      itinerary,
      winnerMarket,
      rows,
      hiddenCount,
      progress,
      canStart,
      startLabel,
      showAll,
      element,
      countryName,
      dateLabel,
      duration,
      money,
      countLabel,
      statusOf,
      legLabel,
      confirmedLabel,
      vendorLinks,
      itineraryLines,
      stopLabel,
      marketLinkLabel,
      marketLinkAria,
      deltaLabel,
      totalLabel,
      usesShoppingFallback,
      estimateDuration,
      close: () => closeMarketCompare(store),
      start: () => startMarketCompare(store),
      cancel: () => cancelMarketCompare(store),
      setThorough: (value) => setMarketCompareThorough(store, value),
    };
  },
  template: /* HTML */ `
    <dialog
      ref="element"
      class="market-dialog"
      aria-labelledby="market-dialog-title"
      @close="close"
    >
      <h3 id="market-dialog-title">
        Market prices<template v-if="target"> · {{ target.label }}</template>
      </h3>
      <p v-if="target" class="muted market-target">
        {{ target.outbound.route }} · {{ dateLabel(target.outbound.date) }}
        <template v-if="target.return">
          – {{ target.return.route }} · {{ dateLabel(target.return.date) }}
        </template>
        · {{ money(target.shopping_total, target.currency) }}
      </p>
      <div v-if="itinerary.length" class="market-itinerary">
        <section v-for="entry in itinerary" :key="entry.label">
          <h4>
            {{ entry.label }} · {{ dateLabel(entry.leg.date) }} · {{
            duration(entry.leg.duration) }} · {{ stopLabel(entry.leg) }}
          </h4>
          <ul class="segments">
            <li v-for="line in itineraryLines(entry.leg)" :key="line">
              {{ line }}
            </li>
          </ul>
        </section>
      </div>
      <label
        v-if="comparison?.status !== 'running'"
        class="check market-thorough"
      >
        <input
          type="checkbox"
          :checked="Boolean(dialog.thorough)"
          @change="setThorough($event.target.checked)"
        />
        <span class="check-box"></span>
        Thorough: check every vendor page a second time
      </label>
      <p v-if="dialog.estimate" class="market-estimate">
        {{ countLabel(dialog.estimate.markets, 'country', 'countries') }} · ≈ {{
        dialog.estimate.requests }} search requests · ≈ {{
        dialog.estimate.vendor_requests }} vendor pages · about {{
        estimateDuration(dialog.estimate.estimated_seconds) }}
        <template v-if="dialog.estimate.passes > 1"> · 2 passes</template>
      </p>
      <p v-else-if="!comparison && !dialog.error" class="muted">
        Requests are being estimated …
      </p>
      <p class="muted market-note">
        An offscreen Chrome window (not headless) opens the booking page of
        every eligible country; this takes several minutes. Pages with an
        incomplete vendor list are reloaded once, which can reveal more or
        cheaper OTAs and make the run longer. If a vendor page fails, the row
        falls back to the Google shopping price and is marked. Google can
        personalise prices by IP; the cheapest country may require a local
        billing address or payment method. Prices move while the comparison
        runs. “Not seen” means not on the single returned page, not that the
        flight is not sold. Card-issuer foreign-exchange fees, local taxes or
        payment restrictions can make the cheapest price impractical.
      </p>

      <template v-if="comparison">
        <p class="market-progress" aria-live="polite">
          <template v-if="comparison.status === 'running'">
            <template v-if="comparison.phase === 'vendors'">
              Vendor prices … {{ progress.done }}/{{ progress.total }}
              <template v-if="comparison.passes > 1"
                >· {{ comparison.passes }} passes</template
              >
            </template>
            <template v-else>
              Checking countries … {{ progress.done }}/{{ progress.total }}
            </template>
          </template>
          <template v-else-if="comparison.status === 'cancelled'"
            >cancelled</template
          >
          <template v-else-if="comparison.status === 'error'">failed</template>
          <template v-else>Comparison finished</template>
        </p>
        <progress
          v-if="comparison.status === 'running'"
          :value="progress.done"
          :max="Math.max(1, progress.total)"
        ></progress>
        <p v-if="comparison.error" class="error" role="alert">
          {{ comparison.error }}
        </p>
        <p v-if="comparison.vendor_error" class="error" role="alert">
          Vendor prices incomplete: {{ comparison.vendor_error }}. Rows without
          confirmation use the Google shopping price and are marked.
        </p>

        <p
          v-if="comparison.status === 'done' && comparison.winner"
          class="winner-summary"
        >
          Cheapest country:
          <strong>{{ countryName(comparison.winner) }}</strong>
          <template
            v-if="
              winnerMarket?.delta_to_current != null &&
              winnerMarket.delta_to_current < 0
            "
          >
            · {{ money(-winnerMarket.delta_to_current, currency) }} cheaper than
            {{ countryName(comparison.current) }}
          </template>
        </p>
        <p v-else-if="comparison.status === 'done'" class="muted">
          No country with a comparable price.
        </p>
      </template>

      <p v-if="dialog.error" class="error" role="alert">{{ dialog.error }}</p>

      <table v-if="rows.length" class="market-table">
        <thead>
          <tr>
            <th>Country</th>
            <th>Outbound</th>
            <th v-if="hasReturn">Return</th>
            <th>Total</th>
            <th>Confirmed</th>
            <th>Saving</th>
            <th>Vendor</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="market in rows"
            :key="market.code"
            :class="{
              winner: market.code === comparison.winner,
              current: market.code === comparison.current,
            }"
          >
            <td>
              <strong>{{ countryName(market.code) }}</strong>
              <span
                v-if="market.code === comparison.winner"
                class="badge winner-badge"
                >Cheapest</span
              >
              <span
                v-if="market.code === comparison.current"
                class="badge current-badge"
                >current</span
              >
              <span
                v-if="usesShoppingFallback(market)"
                class="badge fallback-badge"
                >Google price</span
              >
              <a
                v-if="market.booking_url"
                class="market-open"
                :href="market.booking_url"
                target="_blank"
                rel="noopener noreferrer"
                :aria-label="marketLinkAria(market)"
                >{{ marketLinkLabel(market) }} ↗</a
              >
            </td>
            <td>{{ legLabel(market.outbound, currency) }}</td>
            <td v-if="hasReturn">{{ legLabel(market.return, currency) }}</td>
            <td>{{ totalLabel(market, currency) }}</td>
            <td>{{ confirmedLabel(market, currency) }}</td>
            <td>{{ deltaLabel(market.delta_to_current, currency) }}</td>
            <td class="vendor">
              <template v-if="vendorLinks(market).length">
                <template
                  v-for="vendor in vendorLinks(market)"
                  :key="vendor.label + (vendor.url ?? '')"
                >
                  <a
                    v-if="vendor.url"
                    :href="vendor.url"
                    target="_blank"
                    rel="noopener noreferrer"
                    >{{ vendor.label }} ↗</a
                  >
                  <span v-else>{{ vendor.label }}</span>
                </template>
              </template>
              <template v-else>—</template>
            </td>
          </tr>
        </tbody>
      </table>

      <button
        v-if="hiddenCount"
        type="button"
        class="dialog-link"
        @click="showAll = !showAll"
      >
        {{ showAll ? 'Show fewer' : 'Show all countries' }}
      </button>

      <div class="market-controls">
        <button
          v-if="comparison?.status === 'running'"
          type="button"
          class="outline"
          @click="cancel"
        >
          Cancel
        </button>
        <button
          v-else-if="canStart"
          type="button"
          class="primary"
          :disabled="dialog.starting"
          @click="start"
        >
          {{ startLabel }}
        </button>
        <button type="button" class="outline" @click="close">Close</button>
      </div>
    </dialog>
  `,
};
