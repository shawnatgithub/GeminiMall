<script setup>
/* 业务状态徽标：颜色 + 图标 + 文字三通道（FR-15）。 */
import { computed } from 'vue'
import { stateMeta } from '@/utils/states'
import MdIcon from '@/components/md/MdIcon.vue'
const props = defineProps({
  item: { type: Object, default: null },
  size: { type: String, default: 'md' },  // sm | md
  showLabel: { type: Boolean, default: true },
})
const m = computed(() => stateMeta(props.item))
</script>

<template>
  <span :class="['st-badge', `st-badge--${size}`, m.css]" :title="m.label">
    <MdIcon :name="m.icon" :size="size === 'sm' ? 13 : 15" />
    <span v-if="showLabel" class="st-badge__label">{{ m.short }}</span>
  </span>
</template>

<style scoped>
.st-badge { display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: var(--shape-full); font-weight: 600; line-height: 1.4; white-space: nowrap; }
.st-badge--md { font-size: .75rem; }
.st-badge--sm { font-size: .6875rem; padding: 1px 6px; }
.st-badge.st-critical { background: var(--st-critical); color: var(--st-critical-on); }
.st-badge.st-delayed { background: var(--st-delayed); color: var(--st-delayed-on); }
.st-badge.st-warning { background: var(--st-warning); color: var(--st-warning-on); }
.st-badge.st-progress { background: var(--st-progress); color: var(--st-progress-on); }
.st-badge.st-completed { background: var(--st-completed); color: var(--st-completed-on); }
.st-badge.st-unconfigured { background: var(--st-unconfigured); color: #fff; }
.st-badge.st-na { background: var(--st-na); color: var(--md-on-surface); }
</style>