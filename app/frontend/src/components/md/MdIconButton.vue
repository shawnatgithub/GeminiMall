<script setup>
/* MD3 图标按钮：standard / filled / tonal / outlined；触控目标 ≥44px（FR-15）。 */
import MdIcon from './MdIcon.vue'
const props = defineProps({
  icon: { type: String, required: true },
  variant: { type: String, default: 'standard' },
  size: { type: Number, default: 20 },
  disabled: { type: Boolean, default: false },
  active: { type: Boolean, default: false },
  danger: { type: Boolean, default: false },
  title: { type: String, default: '' },
})
defineEmits(['click'])
</script>

<template>
  <button type="button" :title="title" :aria-label="title" :disabled="disabled"
          :class="['md-icon-btn', `md-icon-btn--${variant}`, { 'is-active': active, 'is-disabled': disabled, 'is-danger': danger }]"
          class="state-layer" @click="$emit('click', $event)">
    <MdIcon :name="icon" :size="size" />
  </button>
</template>

<style scoped>
.md-icon-btn {
  display: inline-flex; align-items: center; justify-content: center;
  width: 44px; height: 44px; border: none; border-radius: var(--shape-full);
  background: transparent; color: var(--md-on-surface-variant); flex-shrink: 0;
  transition: background var(--motion-short) var(--motion-easing);
}
.md-icon-btn--filled { background: var(--md-primary); color: var(--md-on-primary); }
.md-icon-btn--tonal { background: var(--md-secondary-container); color: var(--md-on-secondary-container); }
.md-icon-btn--outlined { border: 1px solid var(--md-outline); }
.md-icon-btn.is-active { color: var(--md-primary); }
.md-icon-btn.is-danger { color: var(--md-error); }
.md-icon-btn.is-disabled { opacity: .38; pointer-events: none; }
</style>