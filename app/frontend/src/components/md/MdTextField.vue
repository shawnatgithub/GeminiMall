<script setup>
/* MD3  outlined 文本框：浮动标签、leading/trailing 图标、错误/辅助文本、多行。 */
import { computed, ref } from 'vue'
import MdIcon from './MdIcon.vue'

const props = defineProps({
  modelValue: { type: [String, Number], default: '' },
  label: { type: String, default: '' },
  type: { type: String, default: 'text' },
  placeholder: { type: String, default: '' },
  leadingIcon: { type: String, default: '' },
  trailingIcon: { type: String, default: '' },
  error: { type: String, default: '' },
  helper: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
  readonly: { type: Boolean, default: false },
  multiline: { type: Boolean, default: false },
  rows: { type: Number, default: 3 },
  dense: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'trailing-click', 'enter'])
const focused = ref(false)
const filled = computed(() => props.modelValue !== '' && props.modelValue != null)
const floated = computed(() => focused.value || filled.value || !!props.placeholder)
const inputType = computed(() => props.type)
function onInput(e) { emit('update:modelValue', e.target.value) }
</script>

<template>
  <div :class="['md-field', { 'is-focused': focused, 'is-filled': filled, 'is-error': !!error, 'is-disabled': disabled, 'md-field--dense': dense }]">
    <div class="md-field__box">
      <MdIcon v-if="leadingIcon" :name="leadingIcon" :size="20" class="md-field__lead" />
      <component :is="multiline ? 'textarea' : 'input'"
                 class="md-field__input"
                 :type="multiline ? undefined : inputType"
                 :rows="multiline ? rows : undefined"
                 :value="modelValue"
                 :placeholder="focused ? placeholder : ''"
                 :disabled="disabled" :readonly="readonly"
                 @input="onInput" @focus="focused = true" @blur="focused = false"
                 @keydown.enter="!multiline && emit('enter')" />
      <label v-if="label" :class="['md-field__label', { 'is-floated': floated }]">{{ label }}</label>
      <button v-if="trailingIcon" type="button" class="md-field__trail state-layer" tabindex="-1"
              @click="emit('trailing-click')">
        <MdIcon :name="trailingIcon" :size="20" />
      </button>
    </div>
    <p v-if="error || helper" :class="['md-field__support', { 'is-error': !!error }]">{{ error || helper }}</p>
  </div>
</template>

<style scoped>
.md-field { display: flex; flex-direction: column; gap: 4px; width: 100%; }
.md-field__box {
  position: relative; display: flex; align-items: center; gap: 8px;
  min-height: 56px; padding: 0 16px; border-radius: var(--shape-xs);
  border: 1px solid var(--md-outline); background: var(--md-surface);
  transition: border-color var(--motion-short) var(--motion-easing);
}
.md-field--dense .md-field__box { min-height: 44px; }
.md-field.is-focused .md-field__box { border-color: var(--md-primary); border-width: 2px; padding: 0 15px; }
.md-field.is-error .md-field__box { border-color: var(--md-error); }
.md-field.is-disabled .md-field__box { opacity: .38; }
.md-field__lead { color: var(--md-on-surface-variant); }
.md-field__input {
  flex: 1; min-width: 0; border: none; outline: none; background: transparent;
  color: var(--md-on-surface); font-size: 1rem; padding: 16px 0 8px; line-height: 1.4;
}
.md-field--dense .md-field__input { padding: 10px 0; font-size: .875rem; }
textarea.md-field__input { resize: vertical; padding-top: 20px; }
.md-field__input::placeholder { color: var(--md-on-surface-variant); opacity: .6; }
.md-field__label {
  position: absolute; left: 16px; top: 50%; transform: translateY(-50%);
  color: var(--md-on-surface-variant); font-size: 1rem; pointer-events: none;
  transition: all var(--motion-short) var(--motion-easing); background: var(--md-surface); padding: 0 4px;
}
.md-field--dense .md-field__label { font-size: .875rem; }
.md-field__label.is-floated { top: 0; transform: translateY(-50%) scale(.75); transform-origin: left center; }
.md-field.is-focused .md-field__label { color: var(--md-primary); }
.md-field.is-error .md-field__label { color: var(--md-error); }
.md-field__trail { display: inline-flex; align-items: center; justify-content: center; width: 32px; height: 32px; border: none; background: transparent; color: var(--md-on-surface-variant); border-radius: var(--shape-full); }
.md-field__support { margin: 0; padding: 0 16px; font-size: .75rem; color: var(--md-on-surface-variant); }
.md-field__support.is-error { color: var(--md-error); }
</style>