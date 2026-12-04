import { nextTick, ref, watch } from '../vendor/vue.esm-browser.prod.js';

// A time input that shows `any` while it is empty, has a button to clear it
// and shows its `error` below.
export default {
  name: 'TimeField',
  props: { name: String, label: String, modelValue: String, error: String },
  emits: ['update:modelValue'],
  setup(props, { emit }) {
    const input = ref(null);
    const empty = ref(true);

    function sync() {
      const field = input.value;
      if (!field) return;
      empty.value =
        !field.value &&
        !field.validity.badInput &&
        document.activeElement !== field;
    }

    function clear() {
      const field = input.value;
      // WebKit keeps incomplete time segments when its value is already empty.
      if (field.validity.badInput) field.value = '00:00';
      field.value = '';
      // Refresh native form validation after the time segments have been cleared.
      field.setCustomValidity('');
      field.blur();
      field.dispatchEvent(new Event('input', { bubbles: true }));
    }

    function onInput(event) {
      emit('update:modelValue', event.target.value);
      sync();
    }

    watch(
      () => props.modelValue,
      () => nextTick(sync),
      { immediate: true },
    );

    return { input, empty, sync, clear, onInput };
  },
  // The × stands beside the label: a click on it is no click on the label,
  // which some engines answer by focusing the field again, and it takes no
  // focus on mousedown (LOG-REQUIREMENT-14, design note P2 §9).
  template: /* HTML */ `
    <div class="time-field" :class="{ empty }">
      <label
        >{{ label }}<input
          ref="input"
          :name="name"
          type="time"
          :aria-label="label"
          :aria-invalid="error ? 'true' : null"
          :aria-describedby="error ? 'error-' + name : null"
          :value="modelValue"
          @input="onInput"
          @change="sync"
          @focus="sync"
          @blur="sync"
        /><span class="any" aria-hidden="true">any</span></label
      ><button
        class="clear"
        type="button"
        :aria-label="'Clear ' + label.toLowerCase()"
        @mousedown.prevent
        @click="clear"
      >
        ×
      </button>
      <p v-if="error" :id="'error-' + name" class="field-error">{{ error }}</p>
    </div>
  `,
};
