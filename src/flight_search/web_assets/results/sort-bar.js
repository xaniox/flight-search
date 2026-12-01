import { toggleSort, useStore } from '../store.js';

const criteria = [
  { key: 'price', label: 'Preis' },
  { key: 'travel', label: 'Reisezeit' },
  { key: 'stops', label: 'Stopps' },
];

// One button per sort criterion; a button that is not active shows the
// ascending direction it starts with.
export default {
  name: 'SortBar',
  setup() {
    const store = useStore();
    const ascending = (key) =>
      store.view.sort.key !== key || store.view.sort.ascending;
    return {
      store,
      criteria,
      ascending,
      toggle: (key) => toggleSort(store, key),
    };
  },
  template: /* HTML */ `
    <div
      class="tabs sort-options"
      role="group"
      aria-label="Ergebnisliste sortieren"
    >
      <button
        v-for="criterion in criteria"
        :key="criterion.key"
        class="tab"
        type="button"
        :aria-pressed="String(store.view.sort.key === criterion.key)"
        @click="toggle(criterion.key)"
      >
        {{ criterion.label }}
        <span aria-hidden="true"
          >{{ ascending(criterion.key) ? '↑' : '↓' }}</span
        ><span class="sr-only"
          >{{ ascending(criterion.key) ? ' aufsteigend' : ' absteigend' }}</span
        >
      </button>
    </div>
  `,
};
