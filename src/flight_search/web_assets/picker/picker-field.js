import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  shallowRef,
  watch,
} from '../vendor/vue.esm-browser.prod.js';
import { catalog, initial, step, view } from './core.js';

// A picker as a combobox with a listbox popup (WAI-ARIA APG), a thin shell
// around core.js: it keeps the state, turns DOM events into actions and
// renders the view (ADR 0011). `v-model` binds both ways; only a
// change by the user is reported through `update:modelValue`.

// IDs unique across Vue apps on the same page; useId() counts per app.
let pickers = 0;

const sameValues = (a, b) =>
  a.length === b.length && a.every((value, index) => value === b[index]);

export default {
  name: 'PickerField',
  props: {
    modelValue: { type: [Array, String], default: undefined },
    // option[] or group[] (see core.js); null until the catalogs are there.
    options: { type: Array, default: null },
    label: String,
    // The field text while nothing is chosen.
    placeholder: String,
    single: Boolean,
    selectOnly: Boolean,
    // The form field it stands for, and its error, shown below the field;
    // without an error, its `warning` stands there as a hint.
    name: { type: String, default: null },
    error: { type: String, default: null },
    warning: { type: String, default: null },
  },
  emits: ['update:modelValue'],
  setup(props, { emit }) {
    const id = `picker-${(pickers += 1)}`;
    const source = computed(() => catalog(props.options));
    const selection = () =>
      [props.modelValue ?? []].flat().filter((value) => value !== '');
    const state = shallowRef(
      initial(source.value, { single: props.single, selected: selection() }),
    );
    const shown = computed(() => view(source.value, state.value));
    const input = ref(null);
    const list = ref(null);

    function send(action) {
      const before = state.value;
      const { state: next, consumed } = step(source.value, before, action);
      state.value = next;
      if (action.type !== 'set' && !sameValues(before.selected, next.selected))
        emit(
          'update:modelValue',
          props.single ? (next.selected[0] ?? '') : [...next.selected],
        );
      // The marked row scrolls into view after a key or a pick, not while
      // the pointer moves or the window grows.
      if (action.type === 'key' || action.type === 'pick') nextTick(reveal);
      return consumed;
    }

    watch(
      () => props.modelValue,
      () => {
        if (!sameValues(selection(), state.value.selected))
          send({ type: 'set', value: selection() });
      },
      { deep: true },
    );
    // Options that arrive later relabel the value of a single picker.
    watch(source, () => send({ type: 'set', value: selection() }));
    // After correcting a field error, keep focus but clear its popup so it
    // cannot cover the form's next action (ADR 0012).
    watch(
      () => props.error,
      (error, previous) => {
        if (previous && !error && state.value.open) send({ type: 'blur' });
      },
    );

    function onKeydown(event) {
      if (event.isComposing) return;
      const key = props.selectOnly && event.key === ' ' ? 'Enter' : event.key;
      if (props.selectOnly && key === 'Enter' && !state.value.open) {
        event.preventDefault();
        send({ type: 'focus' });
        return;
      }
      if (send({ type: 'key', key })) event.preventDefault();
    }

    function onFocus() {
      send({ type: 'focus' });
      if (props.single) input.value.select();
    }

    function reopen() {
      if (document.activeElement !== input.value) input.value.focus();
      else if (!state.value.open) send({ type: 'focus' });
    }

    function toggle() {
      input.value.focus();
      send({ type: state.value.open ? 'blur' : 'focus' });
    }

    // A press on a chip or the free space of the field keeps the focus in
    // the search; the buttons in the field act on their own.
    function onFieldDown(event) {
      if (event.target === input.value) return;
      event.preventDefault();
      if (!event.target.closest('button')) reopen();
    }

    function remove(value) {
      send({ type: 'remove', value });
    }

    function clear() {
      send({ type: 'clear' });
      input.value.focus();
    }

    // The window grows when its end scrolls into the list.
    let sentinel = null;
    let observer = null;
    function watchSentinel(element) {
      if (element === sentinel) return;
      if (sentinel) observer?.unobserve(sentinel);
      sentinel = element;
      if (sentinel) observer?.observe(sentinel);
    }
    onMounted(() => {
      observer = new IntersectionObserver(
        (entries) => {
          if (!entries.some((entry) => entry.isIntersecting)) return;
          send({ type: 'more' });
          // Look again once the new rows are there: a sentinel still in view
          // reports no change by itself.
          nextTick(() => {
            if (!sentinel) return;
            observer.unobserve(sentinel);
            observer.observe(sentinel);
          });
        },
        { root: list.value, rootMargin: '0px 0px 120px 0px' },
      );
      if (sentinel) observer.observe(sentinel);
    });
    onBeforeUnmount(() => observer?.disconnect());

    const optionId = (row) => `${id}-option-${row.id}`;
    const activeDescendant = computed(() =>
      state.value.open && shown.value.activeId !== null
        ? `${id}-option-${shown.value.activeId}`
        : null,
    );
    function reveal() {
      if (activeDescendant.value)
        document
          .getElementById(activeDescendant.value)
          ?.scrollIntoView({ block: 'nearest' });
    }

    return {
      labelId: `${id}-label`,
      errorId: computed(() => (props.error ? `error-${props.name}` : null)),
      warningId: computed(() =>
        !props.error && props.warning ? `warning-${props.name}` : null,
      ),
      listId: `${id}-list`,
      state,
      shown,
      input,
      list,
      grouped: computed(() => source.value.grouped),
      activeDescendant,
      optionId,
      send,
      onKeydown,
      onFocus,
      reopen,
      toggle,
      onFieldDown,
      remove,
      clear,
      watchSentinel,
    };
  },
  template: /* HTML */ `
    <div class="picker-field" :class="{ 'select-only': selectOnly }">
      <span class="picker-label" :id="labelId">{{ label }}</span>
      <div
        class="combo-field"
        :class="{ 'has-text': shown.clearable, invalid: error }"
        role="group"
        :aria-labelledby="labelId"
        @mousedown="onFieldDown"
      >
        <span
          v-for="chip in shown.chips"
          :key="chip.value"
          class="selected-chip"
          :class="{ marked: chip.marked }"
          >{{ chip.label }}<button
            type="button"
            class="chip-remove"
            tabindex="-1"
            :aria-label="'Remove ' + chip.label"
            @click="remove(chip.value)"
          ></button
        ></span>
        <!-- No name: typing a filter stays out of the form's onEdit and of
             FormData; only the chosen chips are values. -->
        <button
          v-if="selectOnly"
          ref="input"
          class="picker-trigger"
          type="button"
          role="combobox"
          :aria-expanded="String(state.open)"
          :aria-controls="listId"
          :aria-activedescendant="activeDescendant"
          :aria-labelledby="labelId"
          :aria-invalid="error ? 'true' : null"
          :aria-describedby="errorId || warningId"
          @keydown="onKeydown"
          @blur="send({ type: 'blur' })"
          @click="toggle"
        >
          {{ shown.text || placeholder }}
        </button>
        <input
          v-else
          ref="input"
          role="combobox"
          aria-autocomplete="list"
          :aria-expanded="String(state.open)"
          :aria-controls="listId"
          :aria-activedescendant="activeDescendant"
          :aria-labelledby="labelId"
          :aria-invalid="error ? 'true' : null"
          :aria-describedby="errorId || warningId"
          autocomplete="off"
          spellcheck="false"
          :placeholder="shown.chips.length ? null : placeholder"
          :value="shown.text"
          @input="send({ type: 'input', text: $event.target.value })"
          @keydown="onKeydown"
          @focus="onFocus"
          @blur="send({ type: 'blur' })"
          @click="reopen"
        />
        <!-- No tab stop: a picker has one, and Esc clears the text. -->
        <button
          v-if="shown.clearable"
          type="button"
          class="picker-search-clear"
          tabindex="-1"
          aria-label="Clear search text"
          @click="clear"
        ></button>
      </div>
      <p class="sr-only" aria-live="polite">{{ shown.announcement }}</p>
      <div
        v-show="state.open"
        ref="list"
        :id="listId"
        class="listbox"
        :class="{ single }"
        role="listbox"
        :aria-labelledby="labelId"
        :aria-multiselectable="single ? null : 'true'"
        @mousedown.prevent
      >
        <template v-if="state.open">
          <template
            v-for="row in shown.rows"
            :key="row.value ?? 'heading:' + row.heading"
          >
            <div
              v-if="row.value === undefined"
              class="group-head"
              role="presentation"
            >
              {{ row.heading }}
            </div>
            <div
              v-else
              :id="optionId(row)"
              class="option-row"
              :class="{ active: row.active }"
              role="option"
              :aria-selected="String(row.selected)"
              @click="send({ type: 'pick', value: row.value })"
              @mousemove="row.active || send({ type: 'hover', value: row.value })"
            >
              <span v-if="single" class="option-tick" aria-hidden="true"
                >✓</span
              >
              <span v-else class="check-box" aria-hidden="true"></span>
              <span class="option-text"
                ><span class="option-label"
                  ><template
                    v-for="(piece, index) in row.labelPieces"
                    :key="index"
                    ><mark v-if="piece.mark">{{ piece.text }}</mark
                    ><template v-else>{{ piece.text }}</template></template
                  ></span
                ><span v-if="row.detail" class="option-detail"
                  ><template
                    v-for="(piece, index) in row.detailPieces"
                    :key="index"
                    ><mark v-if="piece.mark">{{ piece.text }}</mark
                    ><template v-else>{{ piece.text }}</template></template
                  ></span
                ></span
              ><span v-if="grouped && shown.searching" class="option-kind"
                >{{ row.kind }}</span
              >
            </div>
          </template>
          <div v-if="shown.empty" class="listbox-empty">No suggestions</div>
          <div
            v-if="shown.more"
            :ref="watchSentinel"
            class="listbox-more"
            aria-hidden="true"
          ></div>
        </template>
      </div>
      <p v-if="error" :id="errorId" class="field-error">{{ error }}</p>
      <p v-else-if="warning" :id="warningId" class="field-warning">
        {{ warning }}
      </p>
    </div>
  `,
};
