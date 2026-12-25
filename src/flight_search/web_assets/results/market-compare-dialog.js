import { computed, onMounted, ref } from '../vendor/vue.esm-browser.prod.js';
import {
  cancelMarketCompare,
  closeMarketCompare,
  sameComparisonTarget,
  setMarketCompareAdults,
  setMarketCompareThorough,
  startMarketCompare,
  useStore,
} from '../store.js';
import {
  countLabel,
  countryName,
  dateLabel,
  duration,
  money,
} from '../format.js';
import {
  ADULT_COUNTS,
  confirmedLabel,
  deltaLabel,
  estimateDuration,
  isRanked,
  itineraryLines,
  legLabel,
  marketLinkAria,
  marketLinkLabel,
  missingFlightText,
  progressOf,
  stopLabel,
  totalLabel,
  usesShoppingFallback,
  vendorAria,
  vendorLinks,
  vendorPagesLabel,
  winnerText,
} from '../market-compare.js';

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
    // The itinerary is independent of the adult count; keep the last known
    // target while a new count's estimate loads so the header does not vanish.
    const target = computed(
      () =>
        comparison.value?.target ??
        dialog.target ??
        dialog.estimate?.target ??
        null,
    );
    const adults = computed(() => dialog.adults);
    // The search total is only comparable for the count it was priced for.
    const shoppingTotal = computed(() => {
      const value = target.value;
      if (value?.shopping_total == null) return null;
      return value.adults === adults.value ? value.shopping_total : null;
    });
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
    const markets = computed(() => comparison.value?.markets ?? []);
    const rows = computed(() =>
      markets.value.filter((market) => showAll.value || isRanked(market)),
    );
    const hiddenCount = computed(
      () => markets.value.filter((market) => !isRanked(market)).length,
    );
    const progress = computed(() =>
      comparison.value ? progressOf(comparison.value) : { done: 0, total: 0 },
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
      adults,
      shoppingTotal,
      ADULT_COUNTS,
      currency,
      hasReturn,
      itinerary,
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
      legLabel,
      confirmedLabel,
      vendorLinks,
      vendorAria,
      itineraryLines,
      stopLabel,
      marketLinkLabel,
      marketLinkAria,
      deltaLabel,
      totalLabel,
      usesShoppingFallback,
      estimateDuration,
      vendorPagesLabel,
      winnerText,
      missingFlightText,
      close: () => closeMarketCompare(store),
      start: () => startMarketCompare(store),
      startAllMarkets: () => startMarketCompare(store, { allMarkets: true }),
      cancel: () => cancelMarketCompare(store),
      setThorough: (value) => setMarketCompareThorough(store, value),
      setAdults: (value) => setMarketCompareAdults(store, value),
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
        <template v-if="shoppingTotal != null">
          · {{ money(shoppingTotal, target.currency) }}
        </template>
        · {{ countLabel(adults, 'adult', 'adults') }}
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
      <div class="market-options">
        <label class="market-adults">
          Adults
          <select
            class="market-adults-select"
            :value="adults"
            :disabled="dialog.starting || comparison?.status === 'running'"
            @change="setAdults($event.target.value)"
          >
            <option v-for="count in ADULT_COUNTS" :key="count" :value="count">
              {{ count }}
            </option>
          </select>
        </label>
        <label
          v-if="comparison?.status !== 'running'"
          class="check market-thorough"
        >
          <input
            type="checkbox"
            :checked="Boolean(dialog.thorough)"
            @change="setThorough($event.target.checked)"
          />
          Thorough: check every vendor page a second time
        </label>
      </div>
      <p v-if="dialog.estimate" class="market-estimate">
        {{ countLabel(dialog.estimate.markets, 'market', 'markets') }} · ≈ {{
        dialog.estimate.requests }} search requests for {{ countLabel(adults,
        'adult', 'adults') }}<template v-if="dialog.estimate.over_limit">
          (above the request limit)</template
        >
        · ≈ {{ vendorPagesLabel(dialog.estimate) }} vendor pages · {{
        estimateDuration(dialog.estimate.estimated_seconds) }}
        <template v-if="dialog.estimate.passes > 1"> · 2 passes</template>
      </p>
      <p v-else-if="!comparison && !dialog.error" class="muted">
        Requests are being estimated …
      </p>
      <p class="muted market-note">
        An offscreen Chrome window (not headless) opens the booking pages of
        every eligible market one after the other, with pauses so that Google
        answers them. Pages with an incomplete vendor list are loaded once more
        at the end, which can reveal more or cheaper OTAs and make the run
        longer. If a vendor page fails, the row falls back to the Google
        shopping price and is marked. A comparison sends many requests from your
        IP; Google may answer with an unusual-traffic page or block that address
        for a while, which also affects normal Google use. Google can
        personalise prices by IP; the cheapest market may require a local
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
              Checking markets … {{ progress.done }}/{{ progress.total }}
            </template>
          </template>
          <template v-else-if="comparison.status === 'cancelled'"
            >cancelled</template
          >
          <template v-else-if="comparison.status === 'error'">failed</template>
          <template v-else-if="comparison.stopped">Comparison stopped</template>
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
        <p v-if="comparison.shopping_error" class="error" role="alert">
          Market check incomplete: {{ comparison.shopping_error }}. Markets not
          checked are missing from the table.
        </p>
        <p v-if="comparison.history_save_failed" class="error" role="alert">
          Not saved to history.
        </p>

        <p v-if="comparison.stopped" class="winner-summary" role="alert">
          {{ missingFlightText(comparison) }}. The other markets were not
          checked.
        </p>
        <p
          v-else-if="comparison.status === 'done' && comparison.winner"
          class="winner-summary"
        >
          {{ winnerText(comparison) }}
        </p>
        <p v-else-if="comparison.status === 'done'" class="muted">
          No market with a comparable price.
        </p>
      </template>

      <p v-if="dialog.error" class="error" role="alert">{{ dialog.error }}</p>

      <table v-if="rows.length" class="market-table">
        <thead>
          <tr>
            <th>Market</th>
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
                  v-for="(vendor, index) in vendorLinks(market)"
                  :key="index"
                >
                  <form
                    v-if="vendor.click"
                    method="post"
                    target="_blank"
                    rel="noopener"
                    :action="vendor.click.url"
                  >
                    <input
                      v-for="([name, value], field) in vendor.click.fields"
                      :key="field"
                      type="hidden"
                      :name="name"
                      :value="value"
                    />
                    <button
                      type="submit"
                      class="dialog-link"
                      :aria-label="vendorAria(market, vendor)"
                    >
                      {{ vendor.label }} ↗
                    </button>
                  </form>
                  <div v-else>{{ vendor.label }}</div>
                </template>
              </template>
              <template v-else>—</template>
            </td>
          </tr>
        </tbody>
      </table>

      <button
        v-if="hiddenCount && !comparison.stopped"
        type="button"
        class="dialog-link"
        @click="showAll = !showAll"
      >
        {{ showAll ? 'Show fewer' : 'Show all markets' }}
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
        <button
          v-if="comparison?.stopped"
          type="button"
          class="outline"
          :disabled="dialog.starting"
          @click="startAllMarkets"
        >
          Check all markets anyway
        </button>
        <button type="button" class="outline" @click="close">Close</button>
      </div>
    </dialog>
  `,
};
