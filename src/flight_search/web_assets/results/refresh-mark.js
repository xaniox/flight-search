import {
  computed,
  onBeforeUnmount,
  watch,
} from '../vendor/vue.esm-browser.prod.js';
import { cityHeld, cityRefreshing, currentRun, useStore } from '../store.js';

// The clock of a stale price, or the arrow of its refresh.
export const AgeIcon = {
  name: 'AgeIcon',
  props: { refresh: Boolean },
  template: /* HTML */ `
    <svg class="age-icon" viewBox="0 0 24 24" aria-hidden="true">
      <path v-if="refresh" d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7" />
      <template v-else>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </template>
    </svg>
  `,
};

// The mark of stale prices as the button that refreshes them, for a city and
// for a card. It is disabled while a job holds the city and turns while the
// city is refreshed; `pointed` shows what a click does in place of the clock.
export const RefreshMark = {
  name: 'RefreshMark',
  components: { AgeIcon },
  props: { cityKey: String, pointed: Boolean },
  setup(props) {
    const store = useStore();
    const run = computed(() => currentRun(store));
    return {
      held: computed(() => cityHeld(run.value, props.cityKey)),
      refreshing: computed(() => cityRefreshing(run.value, props.cityKey)),
    };
  },
  template: /* HTML */ `
    <button
      class="price-age stale-mark"
      :class="{ busy: refreshing, pointed }"
      type="button"
      :disabled="held"
    >
      <age-icon :refresh="refreshing || pointed" /><slot
        :refreshing="refreshing"
      />
    </button>
  `,
};

// While `isOpen()`, calls `onEscape` for the Escape key and `onOutside` for a
// click outside of the elements `inside()` returns.
export function useDismiss(isOpen, inside, { onEscape, onOutside }) {
  const onKey = (event) => {
    if (event.key === 'Escape') onEscape();
  };
  const onClick = ({ target }) => {
    if (!inside().some((element) => element?.contains(target))) onOutside();
  };
  const listen = (change) => {
    document[change]('keydown', onKey);
    document[change]('click', onClick);
  };
  watch(isOpen, (open) =>
    listen(open ? 'addEventListener' : 'removeEventListener'),
  );
  onBeforeUnmount(() => listen('removeEventListener'));
}
