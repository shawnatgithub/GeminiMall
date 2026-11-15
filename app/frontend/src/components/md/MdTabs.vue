<script setup>
/* MD3 标签页：primary（图标+文字）/ secondary；激活指示器。 */
import MdIcon from './MdIcon.vue'
const props = defineProps({
  modelValue: { type: [String, Number], default: '' },
  tabs: { type: Array, default: () => [] },  // [{value,label,icon,badge}]
  variant: { type: String, default: 'primary' },
  stretch: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue'])
</script>

<template>
  <div :class="['md-tabs', `md-tabs--${variant}`, { 'md-tabs--stretch': stretch }]" role="tablist">
    <button v-for="t in tabs" :key="t.value" type="button" role="tab"
            :aria-selected="modelValue === t.value"
            :class="['md-tab', 'state-layer', { 'is-active': modelValue === t.value }]"
            @click="emit('update:modelValue', t.value)">
      <MdIcon v-if="t.icon" :name="t.icon" :size="20" />
      <span class="md-tab__label">{{ t.label }}</span>
      <span v-if="t.badge != null" class="md-tab__badge">{{ t.badge }}</span>
      <span class="md-tab__indicator" />
    </button>
  </div>
</template>

<style scoped>
.md-tabs { display: flex; align-items: stretch; gap: 0; border-bottom: 1px solid var(--md-outline-variant); overflow-x: auto; scrollbar-width: none; }
.md-tabs::-webkit-scrollbar { display: none; }
.md-tabs--stretch .md-tab { flex: 1; }
.md-tab {
  position: relative; display: inline-flex; align-items: center; justify-content: center; gap: 8px;
  min-height: 48px; padding: 0 16px; border: none; background: transparent;
  color: var(--md-on-surface-variant); font-size: .875rem; font-weight: 500; white-space: nowrap;
  transition: color var(--motion-short) var(--motion-easing);
}
.md-tab.is-active { color: var(--md-primary); }
.md-tab__indicator { position: absolute; left: 12px; right: 12px; bottom: 0; height: 3px; border-radius: 3px 3px 0 0; background: transparent; transition: background var(--motion-short) var(--motion-easing); }
.md-tab.is-active .md-tab__indicator { background: var(--md-primary); }
.md-tab__badge { display: inline-flex; align-items: center; justify-content: center; min-width: 18px; height: 18px; padding: 0 5px; border-radius: var(--shape-full); background: var(--md-error); color: var(--md-on-error); font-size: .6875rem; font-weight: 600; }
</style>