import { computed } from '../vendor/vue.esm-browser.prod.js';
import {
  cancelMarketCompare,
  sameComparisonTarget,
  useStore,
} from '../store.js';
import { countryName, money } from '../format.js';

// One notice per run with a market comparison while its dialog is closed
// (ADR 0015): progress and cancel while it runs, the winner or the final
// status afterwards, and a way back into the dialog.
export default {
  name: 'MarketCompareToasts',
  emits: ['show-comparison'],
  setup(_, { emit }) {
    const store = useStore();
    const toasts = computed(() =>
      Object.entries(store.runs).flatMap(([mode, run]) => {
        const comparison = run?.comparison;
        if (!comparison || run.dismissed.__comparison__) return [];
        if (
          store.marketDialog?.mode === mode &&
          sameComparisonTarget(comparison.target, store.marketDialog)
        )
          return [];
        return [{ id: `${mode}:comparison`, mode, run, comparison }];
      }),
    );
    const dismiss = (toast) => {
      toast.run.dismissed.__comparison__ = true;
    };
    const winnerText = (comparison) => {
      const winner = comparison.winner;
      if (!winner) return 'no country with a price';
      const row = comparison.markets.find((market) => market.code === winner);
      const currency =
        comparison.currency || comparison.target?.currency || 'EUR';
      const delta = row?.delta_to_current;
      const saving =
        delta == null
          ? ''
          : delta < 0
            ? ` · ${money(-delta, currency)} cheaper`
            : ' · already cheapest';
      return `Cheapest country: ${countryName(winner)}${saving}`;
    };
    const searchProgress = (comparison) =>
      comparison.search ?? {
        done: comparison.done ?? 0,
        total: comparison.total ?? 0,
      };
    const vendorProgress = (comparison) =>
      comparison.vendors ?? { done: 0, total: 0 };
    const progress = (comparison) =>
      comparison.phase === 'vendors'
        ? vendorProgress(comparison)
        : searchProgress(comparison);
    return {
      toasts,
      dismiss,
      winnerText,
      progress,
      cancel: (toast) => cancelMarketCompare(store, toast.run),
      show: (toast) =>
        emit('show-comparison', { mode: toast.mode, run: toast.run }),
    };
  },
  template: /* HTML */ `
    <div v-if="toasts.length" class="market-toasts">
      <div v-for="toast in toasts" :key="toast.id" class="toast">
        <template v-if="toast.comparison.status === 'running'">
          <span
            ><strong>Market comparison</strong> ·
            <template v-if="toast.comparison.phase === 'vendors'">
              Vendor prices … {{ progress(toast.comparison).done }}/{{
              progress(toast.comparison).total }}
            </template>
            <template v-else>
              Checking countries … {{ progress(toast.comparison).done }}/{{
              progress(toast.comparison).total }}
            </template>
          </span>
          <progress
            :value="progress(toast.comparison).done"
            :max="Math.max(1, progress(toast.comparison).total)"
          ></progress>
          <button type="button" class="link" @click="show(toast)">show</button>
          <button type="button" @click="cancel(toast)">Cancel</button>
        </template>
        <template v-else-if="toast.comparison.status === 'error'">
          <span
            ><strong>Market comparison</strong> · failed<template
              v-if="toast.comparison.error"
            >
              · {{ toast.comparison.error }}</template
            ></span
          >
          <button type="button" class="link" @click="show(toast)">show</button>
        </template>
        <template v-else-if="toast.comparison.status === 'cancelled'">
          <span><strong>Market comparison</strong> · cancelled</span>
          <button type="button" class="link" @click="show(toast)">show</button>
        </template>
        <template v-else>
          <span
            ><strong>Market comparison</strong> · {{
            winnerText(toast.comparison) }}</span
          >
          <button type="button" class="link" @click="show(toast)">show</button>
        </template>
        <button type="button" aria-label="Close" @click="dismiss(toast)">
          ×
        </button>
      </div>
    </div>
  `,
};
