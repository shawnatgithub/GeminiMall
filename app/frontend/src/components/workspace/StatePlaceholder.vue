<script setup>
/* 通用界面状态占位（FR-13 / UX-01）：loading / empty / error / stale / forbidden。 */
import { computed } from 'vue'
import MdIcon from '@/components/md/MdIcon.vue'
import MdButton from '@/components/md/MdButton.vue'
const props = defineProps({
  state: { type: String, default: 'empty' },
  title: { type: String, default: '' },
  message: { type: String, default: '' },
  retry: { type: Boolean, default: false },
  compact: { type: Boolean, default: false },
})
const emit = defineEmits(['retry'])
const META = {
  loading: { icon: 'progress', spin: true, title: '加载中…', color: 'var(--md-primary)' },
  empty: { icon: 'inbox', title: '暂无数据', color: 'var(--md-on-surface-variant)' },
  error: { icon: 'error', title: '加载失败', color: 'var(--md-error)' },
  stale: { icon: 'schedule', title: '数据可能已过期', color: 'var(--st-warning)' },
  forbidden: { icon: 'lock', title: '无访问权限', color: 'var(--md-on-surface-variant)' },
}
const m = computed(() => META[props.state] || META.empty)
</script>

<template>
  <div :class="['state-ph', { 'state-ph--compact': compact }]">
    <template v-if="state === 'loading' && !compact">
      <div class="state-ph__skeletons">
        <div class="skeleton" style="height:56px" />
        <div class="skeleton" style="height:56px" />
        <div class="skeleton" style="height:56px" />
      </div>
    </template>
    <div class="state-ph__icon" :style="{ color: m.color }">
      <MdIcon :name="m.icon" :size="compact ? 28 : 44" :spin="m.spin" />
    </div>
    <p class="state-ph__title type-title">{{ title || m.title }}</p>
    <p v-if="message" class="state-ph__msg type-body">{{ message }}</p>
    <MdButton v-if="retry && (state === 'error' || state === 'stale')" variant="tonal" small icon="refresh"
              @click="emit('retry')">重新加载</MdButton>
  </div>
</template>

<style scoped>
.state-ph { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 40px 24px; text-align: center; color: var(--md-on-surface-variant); height: 100%; }
.state-ph--compact { padding: 20px 16px; gap: 6px; }
.state-ph__icon { opacity: .8; }
.state-ph__title { margin: 0; color: var(--md-on-surface); }
.state-ph__msg { margin: 0; max-width: 280px; }
.state-ph__skeletons { width: 100%; display: flex; flex-direction: column; gap: 10px; margin-bottom: 8px; }
</style>