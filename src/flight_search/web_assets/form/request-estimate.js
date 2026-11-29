import { computed } from '../vendor/vue.esm-browser.prod.js';
import { store } from '../store.js';

export default {
  name: 'RequestEstimate',
  setup() {
    return { estimate: computed(() => store.estimate) };
  },
  template: /* HTML */ `
    <span
      v-if="estimate"
      class="request-estimate"
      :class="{ warning: estimate.over_limit }"
    >
      {{ estimate.error || '≈ ' + estimate.requests + ' Anfragen' }}
    </span>
  `,
};
