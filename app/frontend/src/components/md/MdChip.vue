<script setup>
/* MD3 芯片：assist / filter / input / suggestion；可选中、可删除。 */
import MdIcon from './MdIcon.vue'
const props = defineProps({
  label: { type: String, default: '' },
  icon: { type: String, default: '' },
  selected: { type: Boolean, default: false },
  deletable: { type: Boolean, default: false },
  outlined: { type: Boolean, default: false },
  small: { type: Boolean, default: false },
  color: { type: String, default: '' },
})
const emit = defineEmits(['click', 'delete'])
</script>

<template>
  <button type="button"
          :class="['md-chip', { 'is-selected': selected, 'md-chip--outlined': outlined && !selected, 'md-chip--small': small }]"
          class="state-layer" :style="color ? { '--chip-accent': color } : null"
          @click="emit('click', $event)">
    <MdIcon v-if="selected && !icon" name="check" :size="small ? 14 : 18" />
    <MdIcon v-else-if="icon" :name="icon" :size="small ? 14 : 18" />
    <span class="md-chip__label"><slot>{{ label }}</slot></span>
    <span v-if="deletable" class="md-chip__del state-layer" @click.stop="emit('delete', $event)">
      <MdIcon name="close" :size="small ? 12 : 16" />
    </span>
  </button>
</template>

<style scoped>
.md-chip {
  display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 14px;
  border-radius: var(--shape-sm); border: 1px solid transparent;
  background: var(--md-surface-container-high); color: var(--md-on-surface-variant);
  font-size: .8125rem; font-weight: 500; transition: all var(--motion-short) var(--motion-easing);
  white-space: nowrap;
}
.md-chip--small { height: 26px; padding: 0 10px; font-size: .75rem; }
.md-chip--outlined { background: transparent; border-color: var(--md-outline); }
.md-chip.is-selected {
  background: var(--md-secondary-container); color: var(--md-on-secondary-container);
  border-color: transparent;
}
.md-chip__label { display: inline-flex; align-items: center; }
.md-chip__del { display: inline-flex; align-items: center; justify-content: center; border-radius: var(--shape-full); margin-right: -6px; width: 20px; height: 20px; }
</style>