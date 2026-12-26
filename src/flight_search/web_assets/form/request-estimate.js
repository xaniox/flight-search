import { computed } from '../vendor/vue.esm-browser.prod.js';
import { useStore } from '../store.js';
import { countLabel } from '../format.js';

// The request count beside the search button. It keeps its place: the last
// count stays, dimmed, until the answer to an edit comes, and a form with
// errors shows `No estimate`. A `failure` of the estimate
// itself shows its message, muted like the count.
export default {
  name: 'RequestEstimate',
  props: { none: Boolean, failure: { type: String, default: '' } },
  setup(props) {
    const store = useStore();
    const text = computed(() => {
      if (props.none) return 'No estimate';
      if (props.failure) return props.failure;
      const { estimate } = store;
      if (!estimate) return '';
      return `≈ ${countLabel(estimate.requests, 'request', 'requests')}`;
    });
    return {
      text,
      warning: computed(
        () => !props.none && !props.failure && store.estimate?.over_limit,
      ),
      pending: computed(() => store.estimatePending),
    };
  },
  template: /* HTML */ `
    <span
      class="request-estimate"
      :class="{ warning, pending, none }"
      data-testid="request-estimate"
      >{{ text }}</span
    >
  `,
};
