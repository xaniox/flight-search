import { computed } from '../vendor/vue.esm-browser.prod.js';
import { useStore } from '../store.js';
import { countLabel } from '../format.js';

export default {
  name: 'RequestEstimate',
  setup() {
    const store = useStore();
    return { countLabel, estimate: computed(() => store.estimate) };
  },
  template: /* HTML */ `
    <span
      v-if="estimate"
      class="request-estimate"
      :class="{ warning: estimate.over_limit }"
    >
      {{ estimate.error || '≈ ' + countLabel(estimate.requests, 'request',
      'requests') }}
    </span>
  `,
};
