import { onMounted, ref, watch } from '../vendor/vue.esm-browser.prod.js';
import { setupPicker } from '../picker.js';

// A Vue shell around the vanilla picker of picker.js. The picker builds and
// owns the DOM inside <details> (rendered once), so Vue never patches it. The
// shell sets the picker up once, after it is mounted and the groups are there,
// and reports the checked values in option order through `update:modelValue`,
// once when the picker is set up and after every change, and a change by the
// user also through `edit`.
//
// The binding goes one way: the shell reads `modelValue` only at that setup,
// and a later write to it from outside does not reach the picker. A caller
// that sets the value from outside mounts the shell anew (per `:key`).
export default {
  name: 'PickerField',
  props: {
    name: String,
    label: String,
    pickerId: String,
    labelId: String,
    searchLabel: String,
    searchPlaceholder: String,
    // The summary text while nothing is selected.
    placeholder: String,
    // [heading, [[value, caption, chip, shortCode?], …]] per group; null
    // until the catalogs are loaded.
    groups: Array,
    modelValue: { type: Array, default: () => [] },
  },
  emits: ['update:modelValue', 'edit'],
  setup(props, { emit }) {
    const root = ref(null);
    const checked = () =>
      [
        ...(root.value?.querySelectorAll(
          `input[type=checkbox][name="${props.name}"]`,
        ) ?? []),
      ]
        .filter((checkbox) => checkbox.checked)
        .map((checkbox) => checkbox.value);

    let ready = false;
    function setup() {
      if (!props.groups || ready) return;
      ready = true;
      setupPicker(
        `#${props.pickerId}`,
        props.name,
        props.groups,
        props.modelValue,
        props.placeholder,
      );
      emit('update:modelValue', checked());
    }
    onMounted(setup);
    watch(() => props.groups, setup, { flush: 'post' });

    function onChange(event) {
      if (event.target.name !== props.name) return;
      emit('update:modelValue', checked());
      emit('edit');
    }

    return { root, onChange };
  },
  template: /* HTML */ `
    <div ref="root">
      <span class="picker-label" :id="labelId">{{ label }}</span>
      <details
        v-once
        class="field-picker"
        :id="pickerId"
        :aria-labelledby="labelId"
        @change="onChange"
      >
        <summary></summary>
        <div class="picker-popover">
          <input
            type="search"
            :aria-label="searchLabel"
            :placeholder="searchPlaceholder"
          />
          <div class="picker-options"></div>
        </div>
      </details>
    </div>
  `,
};
