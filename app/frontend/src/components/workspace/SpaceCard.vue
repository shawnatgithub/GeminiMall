<script setup>
/* 目录空间卡片（FR-12.2 卡片字段规范）：编号/业态/面积 → 状态+徽标+逾期 → 锚点日期/责任人。 */
import { computed } from 'vue'
import { stateMeta } from '@/utils/states'
import { fmtArea, fmtDate } from '@/utils/format'
import MdIcon from '@/components/md/MdIcon.vue'
import StateBadge from './StateBadge.vue'

const props = defineProps({
  item: { type: Object, required: true },
  selected: { type: Boolean, default: false },
  multiSelected: { type: Boolean, default: false },
  dimmed: { type: Boolean, default: false },
  selectMode: { type: Boolean, default: false },
})
const emit = defineEmits(['select', 'hover'])
const m = computed(() => stateMeta(props.item))
const isCritical = computed(() => props.item.state === 'CRITICAL')
const notStarted = computed(() => (props.item.flags || []).includes('not_started'))
const overdue = computed(() => props.item.overdue_days || 0)
const remaining = computed(() => props.item.anchor?.remaining_days)
const anchor = computed(() => props.item.anchor)

function onClick(e) { emit('select', props.item.space_uid, e) }
</script>

<template>
  <div :class="['space-card', 'state-layer', m.css, { 'is-selected': selected, 'is-multi': multiSelected, 'is-dimmed': dimmed }]"
       role="button" tabindex="0" @click="onClick" @keydown.enter="onClick"
       @mouseenter="emit('hover', item.space_uid)" @mouseleave="emit('hover', null)">
    <span class="space-card__bar" />
    <div class="space-card__body">
      <!-- 第一行 -->
      <div class="space-card__row1">
        <span class="space-card__code type-label-lg">{{ item.space_code }}</span>
        <span v-if="item.business_format" class="space-card__format type-label-sm">{{ item.business_format }}</span>
        <span v-if="item.area_m2 != null" class="space-card__area type-label-sm">{{ fmtArea(item.area_m2) }}</span>
        <MdIcon v-if="multiSelected" name="check_circle" :size="18" class="space-card__check" />
      </div>
      <!-- 第二行 -->
      <div class="space-card__row2">
        <StateBadge :item="item" size="sm" />
        <span v-if="item.badge" class="space-card__badge type-label-sm">{{ item.badge.text }}</span>
        <span v-if="isCritical" class="space-card__critical type-label-sm"><MdIcon name="warning" :size="13" /> 计划晚于开业日</span>
        <span v-else-if="overdue > 0" class="space-card__overdue type-label-sm">逾期 {{ overdue }} 天</span>
        <span v-else-if="remaining != null && remaining >= 0" class="space-card__remaining type-label-sm">剩余 {{ remaining }} 天</span>
        <span v-if="notStarted" class="space-card__notstart type-label-sm">未启动</span>
      </div>
      <!-- 第三行 -->
      <div v-if="anchor" class="space-card__row3 type-label-sm">
        <span>计划 {{ fmtDate(anchor.planned_date) }}</span>
        <span>实际 {{ fmtDate(anchor.actual_date) }}</span>
        <span class="space-card__owner"><MdIcon name="person" :size="12" /> {{ anchor.owner || '—' }}</span>
      </div>
      <div v-else class="space-card__row3 type-label-sm">
        <span>{{ item.progress?.done ?? 0 }}/{{ item.progress?.total ?? 0 }} 完成</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.space-card { position: relative; display: flex; gap: 0; border-radius: var(--shape-md); background: var(--md-surface-container-low); border: 1px solid var(--md-outline-variant); overflow: hidden; cursor: pointer; transition: all var(--motion-short) var(--motion-easing); }
.space-card__bar { width: 4px; flex-shrink: 0; background: var(--md-outline); }
.space-card.st-critical .space-card__bar { background: var(--st-critical); }
.space-card.st-delayed .space-card__bar { background: var(--st-delayed); }
.space-card.st-warning .space-card__bar { background: var(--st-warning); }
.space-card.st-progress .space-card__bar { background: var(--st-progress); }
.space-card.st-completed .space-card__bar { background: var(--st-completed); }
.space-card.st-unconfigured .space-card__bar { background: var(--st-unconfigured); }
.space-card.st-na .space-card__bar { background: var(--st-na); }
.space-card__body { flex: 1; min-width: 0; padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; }
.space-card.is-selected { border-color: var(--md-primary); box-shadow: 0 0 0 1px var(--md-primary); background: var(--md-surface-container); }
.space-card.is-multi { border-color: var(--md-primary); background: var(--md-secondary-container); }
.space-card.is-dimmed { opacity: .3; }
.space-card__row1 { display: flex; align-items: center; gap: 8px; }
.space-card__code { color: var(--md-on-surface); font-family: var(--font-mono); }
.space-card__format { padding: 1px 6px; border-radius: var(--shape-xs); background: var(--md-surface-container-highest); color: var(--md-on-surface-variant); }
.space-card__area { margin-left: auto; color: var(--md-on-surface-variant); font-variant-numeric: tabular-nums; }
.space-card__check { color: var(--md-primary); }
.space-card__row2 { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.space-card__badge { padding: 1px 6px; border-radius: var(--shape-xs); background: var(--md-surface-container-highest); color: var(--md-on-surface); font-family: var(--font-mono); }
.space-card__critical { display: inline-flex; align-items: center; gap: 2px; color: var(--st-critical); font-weight: 700; }
.space-card__overdue { color: var(--st-delayed); font-weight: 600; }
.space-card__remaining { color: var(--md-on-surface-variant); }
.space-card__notstart { padding: 1px 6px; border-radius: var(--shape-xs); border: 1px dashed var(--st-progress); color: var(--st-progress); }
.space-card__row3 { display: flex; align-items: center; gap: 12px; color: var(--md-on-surface-variant); }
.space-card__owner { display: inline-flex; align-items: center; gap: 3px; margin-left: auto; }
</style>