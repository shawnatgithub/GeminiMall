<script setup>
/* MD3 下拉选择（原生 select 增强，可访问性友好）。 */
import { computed, ref } from 'vue'
import MdIcon from './MdIcon.vue'
const props = defineProps({
  modelValue: { type: [String, Number, Boolean], default: '' },
  label: { type: String, default: '' },
  options: { type: Array, default: () => [] },  // [{value,label}] 或 [string]
  placeholder: { type: String, default: '请选择' },
  disabled: { type: Boolean, default: false },
  dense: { type: Boolean, default: false },
  error: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])
const focused = ref(false)
const norm = computed(() => props.options.map((o) => (typeof o === 'object' ? o : { value: o, label: String(o) })))
const filled = computed(() => props.modelValue !== '' && props.modelValue != null)
const floated = computed(() => focused.value || filled.value)
</script>

<template>
  <div :class="['md-select', { 'is-focused': focused, 'is-error': !!error, 'is-disabled': disabled, 'md-select--dense': dense }]">
    <div class="md-select__box">
      <select class="md-select__input" :value="modelValue" :disabled="disabled"
              @change="emit('update:modelValue', $event.target.value)"
              @focus="focused = true" @blur="focused = false">
        <option value="" disabled>{{ placeholder }}</option>
        <option v-for="o in norm" :key="o.value" :value="o.value">{{ o.label }}</option>
      </select>
      <label v-if="label" :class="['md-select__label', { 'is-floated': floated }]">{{ label }}</label>
      <MdIcon name="chevron_down" :size="20" class="md-select__arrow" />
    </div>
    <p v-if="error" class="md-select__support">{{ error }}</p>
  </div>
</template>

<style scoped>
.md-select { display: flex; flex-direction: column; gap: 4px; width: 100%; }
.md-select__box { position: relative; display: flex; align-items: center; min-height: 56px; border-radius: var(--shape-xs); border: 1px solid var(--md-outline); background: var(--md-surface); transition: border-color var(--motion-short) var(--motion-easing); }
.md-select--dense .md-select__box { min-height: 44px; }
.md-select.is-focused .md-select__box { border-color: var(--md-primary); border-width: 2px; }
.md-select.is-error .md-select__box { border-color: var(--md-error); }
.md-select.is-disabled { opacity: .38; }
.md-select__input { flex: 1; min-width: 0; appearance: none; border: none; outline: none; background: transparent; color: var(--md-on-surface); font-size: 1rem; padding: 16px 36px 8px 16px; cursor: pointer; }
.md-select--dense .md-select__input { padding: 10px 36px 10px 16px; font-size: .875rem; }
.md-select__label { position: absolute; left: 12px; top: 50%; transform: translateY(-50%); color: var(--md-on-surface-variant); font-size: 1rem; pointer-events: none; transition: all var(--motion-short) var(--motion-easing); background: var(--md-surface); padding: 0 4px; }
.md-select__label.is-floated { top: 0; transform: translateY(-50%) scale(.75); transform-origin: left center; }
.md-select.is-focused .md-select__label { color: var(--md-primary); }
.md-select__arrow { position: absolute; right: 12px; color: var(--md-on-surface-variant); pointer-events: none; }
.md-select__support { margin: 0; padding: 0 16px; font-size: .75rem; color: var(--md-error); }
</style>