import { computed } from '../vendor/vue.esm-browser.prod.js';
import { useStore } from '../store.js';

export default {
  name: 'RequestEstimate',
  setup() {
    const store = useStore();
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
