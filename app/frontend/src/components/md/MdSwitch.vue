<script setup>
/* MD3 开关。 */
import MdIcon from './MdIcon.vue'
const props = defineProps({
  modelValue: { type: Boolean, default: false },
  disabled: { type: Boolean, default: false },
  label: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])
</script>

<template>
  <label :class="['md-switch', { 'is-on': modelValue, 'is-disabled': disabled }]">
    <button type="button" role="switch" :aria-checked="modelValue" :disabled="disabled"
            class="md-switch__track" @click="emit('update:modelValue', !modelValue)">
      <span class="md-switch__thumb">
        <MdIcon v-if="modelValue" name="check" :size="16" />
      </span>
    </button>
    <span v-if="label" class="md-switch__label">{{ label }}</span>
  </label>
</template>

<style scoped>
.md-switch { display: inline-flex; align-items: center; gap: 12px; cursor: pointer; }
.md-switch.is-disabled { opacity: .38; pointer-events: none; }
.md-switch__track {
  position: relative; width: 52px; height: 32px; border-radius: var(--shape-full);
  border: 2px solid var(--md-outline); background: var(--md-surface-container-highest);
  transition: all var(--motion-medium) var(--motion-easing); flex-shrink: 0; padding: 0;
}
.md-switch.is-on .md-switch__track { background: var(--md-primary); border-color: var(--md-primary); }
.md-switch__thumb {
  position: absolute; top: 50%; left: 6px; transform: translateY(-50%);
  width: 16px; height: 16px; border-radius: var(--shape-full);
  background: var(--md-outline); display: flex; align-items: center; justify-content: center;
  transition: all var(--motion-medium) var(--motion-easing-emphasized); color: var(--md-on-primary-container);
}
.md-switch.is-on .md-switch__thumb { left: 26px; width: 24px; height: 24px; background: var(--md-on-primary); }
.md-switch__label { font-size: .875rem; color: var(--md-on-surface); }
</style>