<script setup>
/* MD3 复选框（支持半选）。 */
import MdIcon from './MdIcon.vue'
const props = defineProps({
  modelValue: { type: Boolean, default: false },
  indeterminate: { type: Boolean, default: false },
  disabled: { type: Boolean, default: false },
  label: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])
</script>

<template>
  <label :class="['md-check', { 'is-on': modelValue || indeterminate, 'is-disabled': disabled }]">
    <button type="button" role="checkbox" :aria-checked="indeterminate ? 'mixed' : modelValue"
            :disabled="disabled" class="md-check__box state-layer"
            @click="emit('update:modelValue', !modelValue)">
      <MdIcon v-if="indeterminate" name="indeterminate" :size="18" />
      <MdIcon v-else-if="modelValue" name="check" :size="18" />
    </button>
    <span v-if="label" class="md-check__label">{{ label }}</span>
  </label>
</template>

<style scoped>
.md-check { display: inline-flex; align-items: center; gap: 10px; cursor: pointer; }
.md-check.is-disabled { opacity: .38; pointer-events: none; }
.md-check__box {
  width: 20px; height: 20px; border-radius: 2px; border: 2px solid var(--md-on-surface-variant);
  background: transparent; display: flex; align-items: center; justify-content: center;
  color: var(--md-on-primary); transition: all var(--motion-short) var(--motion-easing); flex-shrink: 0; padding: 0;
}
.md-check.is-on .md-check__box { background: var(--md-primary); border-color: var(--md-primary); }
.md-check__label { font-size: .875rem; color: var(--md-on-surface); }
</style>