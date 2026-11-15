<script setup>
/* MD3 按钮：filled / tonal / outlined / text / elevated；支持图标、加载、危险色。 */
import { computed } from 'vue'
import MdIcon from './MdIcon.vue'

const props = defineProps({
  variant: { type: String, default: 'filled' },
  icon: { type: String, default: '' },
  trailingIcon: { type: String, default: '' },
  loading: { type: Boolean, default: false },
  disabled: { type: Boolean, default: false },
  danger: { type: Boolean, default: false },
  block: { type: Boolean, default: false },
  small: { type: Boolean, default: false },
  type: { type: String, default: 'button' },
})
defineEmits(['click'])
const cls = computed(() => [
  'md-btn', `md-btn--${props.variant}`,
  { 'md-btn--danger': props.danger, 'md-btn--block': props.block, 'md-btn--small': props.small,
    'md-btn--loading': props.loading, 'is-disabled': props.disabled || props.loading },
])
</script>

<template>
  <button :type="type" :class="cls" :disabled="disabled || loading"
          class="state-layer" @click="$emit('click', $event)">
    <MdIcon v-if="loading" name="progress" :size="small ? 16 : 18" spin />
    <MdIcon v-else-if="icon" :name="icon" :size="small ? 16 : 18" />
    <span class="md-btn__label"><slot /></span>
    <MdIcon v-if="trailingIcon && !loading" :name="trailingIcon" :size="small ? 16 : 18" />
  </button>
</template>

<style scoped>
.md-btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 8px;
  height: 40px; padding: 0 24px; border: none; border-radius: var(--shape-full);
  font-size: .875rem; font-weight: 500; letter-spacing: .006em; line-height: 1;
  transition: box-shadow var(--motion-short) var(--motion-easing), background var(--motion-short) var(--motion-easing);
  white-space: nowrap; user-select: none;
}
.md-btn--small { height: 32px; padding: 0 16px; font-size: .8125rem; }
.md-btn--block { width: 100%; }
.md-btn__label { display: inline-flex; align-items: center; }
.md-btn--filled { background: var(--md-primary); color: var(--md-on-primary); }
.md-btn--tonal { background: var(--md-secondary-container); color: var(--md-on-secondary-container); }
.md-btn--elevated { background: var(--md-surface-container-low); color: var(--md-primary); box-shadow: var(--elev-1); }
.md-btn--elevated:hover { box-shadow: var(--elev-2); }
.md-btn--outlined { background: transparent; color: var(--md-primary); border: 1px solid var(--md-outline); }
.md-btn--text { background: transparent; color: var(--md-primary); padding: 0 12px; }
.md-btn--danger.md-btn--filled { background: var(--md-error); color: var(--md-on-error); }
.md-btn--danger.md-btn--tonal { background: var(--md-error-container); color: var(--md-on-error-container); }
.md-btn--danger.md-btn--outlined, .md-btn--danger.md-btn--text { color: var(--md-error); }
.md-btn--danger.md-btn--outlined { border-color: var(--md-error); }
.is-disabled { opacity: .38; pointer-events: none; }
.md-btn--text.is-disabled { background: transparent; }
</style>