<script setup>
/* 空选全局统计（FR-12.5 / §5.7）：总数/状态分布环图/完成率/平均逾期/未配置 + Top5 逾期榜。
   点击榜单 → 单选并定位地图。分母剔除不适用；平均逾期仅红/深红。 */
import { computed } from 'vue'
import { useMapStore } from '@/stores/map'
import { STATE_META, BUSINESS_STATES, LAYER_META } from '@/utils/states'
import { pct, fmtDate } from '@/utils/format'
import MdIcon from '@/components/md/MdIcon.vue'
import MdProgress from '@/components/md/MdProgress.vue'
import StatePlaceholder from './StatePlaceholder.vue'

const map = useMapStore()
const emit = defineEmits(['locate'])
const summary = computed(() => map.summary)
const layerMeta = computed(() => LAYER_META[map.layer])

const dist = computed(() => {
  const bs = summary.value?.by_state || {}
  const total = BUSINESS_STATES.reduce((a, s) => a + (bs[s] || 0), 0)
  return BUSINESS_STATES.map((s) => ({ state: s, count: bs[s] || 0, ratio: total ? (bs[s] || 0) / total : 0, meta: STATE_META[s] }))
})
/* conic-gradient 环图分段 */
const donutStyle = computed(() => {
  const total = dist.value.reduce((a, d) => a + d.count, 0)
  if (!total) return { background: 'var(--md-surface-container-highest)' }
  let acc = 0
  const stops = []
  for (const d of dist.value) {
    if (!d.count) continue
    const start = acc / total * 360
    acc += d.count
    const end = acc / total * 360
    stops.push(`${d.meta.color} ${start}deg ${end}deg`)
  }
  return { background: `conic-gradient(${stops.join(',')})` }
})
const totalSpaces = computed(() => summary.value?.total ?? 0)
const completion = computed(() => summary.value?.completion_rate ?? 0)
const avgOverdue = computed(() => summary.value?.avg_overdue_days ?? 0)
const unconfigured = computed(() => summary.value?.unconfigured ?? 0)
const topOverdue = computed(() => summary.value?.top_overdue || [])
const criticalCount = computed(() => summary.value?.by_state?.CRITICAL || 0)

function pick(uid) { map.select(uid); emit('locate', uid) }
</script>

<template>
  <div class="stats">
    <StatePlaceholder v-if="map.mapStatus === 'loading' && !summary" state="loading" />
    <StatePlaceholder v-else-if="map.mapStatus === 'error'" state="error" :message="map.mapError?.message" retry @retry="map.loadMap()" />
    <StatePlaceholder v-else-if="!totalSpaces" state="empty" title="暂无铺位数据" message="当前图层 / 楼层暂无空间" />

    <template v-else>
      <!-- 标题 -->
      <div class="stats__head">
        <div class="stats__title">
          <span class="stats__icon"><MdIcon :name="layerMeta.icon" :size="22" /></span>
          <div>
            <div class="type-title">{{ layerMeta.name }} · {{ map.floor }}</div>
            <div class="type-label-sm" style="color:var(--md-on-surface-variant);">
              基准日 {{ fmtDate(map.asOf) }}<template v-if="map.openingDate"> · 开业 {{ fmtDate(map.openingDate) }}</template>
            </div>
          </div>
        </div>
        <span v-if="map.daysToOpening != null" class="stats__countdown">
          <b>{{ map.daysToOpening }}</b> 天
        </span>
      </div>

      <!-- KPI -->
      <div class="stats__kpis">
        <div class="kpi">
          <span class="kpi__num">{{ totalSpaces }}</span>
          <span class="kpi__label type-label-sm">铺位总数</span>
        </div>
        <div class="kpi kpi--complete">
          <span class="kpi__num">{{ pct(completion) }}</span>
          <span class="kpi__label type-label-sm">完成率</span>
        </div>
        <div class="kpi" :class="{ 'kpi--danger': avgOverdue > 0 }">
          <span class="kpi__num">{{ avgOverdue.toFixed(1) }}</span>
          <span class="kpi__label type-label-sm">平均逾期(天)</span>
        </div>
        <div class="kpi" :class="{ 'kpi--warn': unconfigured > 0 }">
          <span class="kpi__num">{{ unconfigured }}</span>
          <span class="kpi__label type-label-sm">未配置</span>
        </div>
      </div>

      <!-- 深红警示条 -->
      <div v-if="criticalCount" class="stats__critical">
        <MdIcon name="warning" :size="20" />
        <span class="type-label-lg">{{ criticalCount }} 个铺位计划晚于开业日（深红 · 开业风险）</span>
      </div>

      <!-- 状态分布环图 -->
      <div class="stats__section">
        <div class="stats__section-head">
          <MdIcon name="donut" :size="18" />
          <span class="type-label-lg">状态分布</span>
        </div>
        <div class="donut-row">
          <div class="donut" :style="donutStyle">
            <div class="donut__hole">
              <span class="donut__total">{{ totalSpaces }}</span>
              <span class="donut__cap type-label-sm">铺位</span>
            </div>
          </div>
          <div class="donut-legend">
            <button v-for="d in dist" :key="d.state" type="button" class="donut-legend__row state-layer"
                    @click="map.toggleFilterState(d.state)">
              <span class="donut-legend__swatch" :style="{ background: d.meta.color }">
                <MdIcon :name="d.meta.icon" :size="12" />
              </span>
              <span class="donut-legend__label type-label-sm">{{ d.meta.short }}</span>
              <span class="donut-legend__count">{{ d.count }}</span>
              <span class="donut-legend__pct type-label-sm">{{ pct(d.ratio) }}</span>
            </button>
          </div>
        </div>
      </div>

      <!-- 完成进度 -->
      <div class="stats__section">
        <div class="stats__section-head">
          <MdIcon name="insights" :size="18" />
          <span class="type-label-lg">整体完成进度</span>
          <span class="type-label-sm" style="margin-left:auto;color:var(--md-on-surface-variant);">{{ pct(completion, 1) }}</span>
        </div>
        <MdProgress :value="completion" :height="10" color="var(--st-completed)" />
      </div>

      <!-- Top5 逾期榜 -->
      <div class="stats__section">
        <div class="stats__section-head">
          <MdIcon name="priority_high" :size="18" />
          <span class="type-label-lg">逾期 Top 5</span>
        </div>
        <div v-if="!topOverdue.length" class="stats__nooverdue type-body">
          <MdIcon name="check_circle" :size="18" style="color:var(--st-completed);" /> 当前无逾期铺位
        </div>
        <div v-else class="overdue-list">
          <button v-for="(t, idx) in topOverdue" :key="t.space_uid" type="button"
                  class="overdue-row state-layer" @click="pick(t.space_uid)">
            <span class="overdue-row__rank" :class="{ 'is-top': idx === 0 }">{{ idx + 1 }}</span>
            <span class="overdue-row__code">{{ t.space_code }}</span>
            <span :class="['overdue-row__dot', STATE_META[t.state]?.css]" />
            <span class="overdue-row__days">{{ t.overdue_days }} 天</span>
            <MdIcon name="chevron_right" :size="18" class="overdue-row__arrow" />
          </button>
        </div>
      </div>

      <p class="stats__hint type-label-sm">
        <MdIcon name="touch" :size="14" /> 点击地图铺位或左侧目录查看详情；Ctrl/⌘ 点击多选进入完成矩阵。
      </p>
    </template>
  </div>
</template>

<style scoped>
.stats { display: flex; flex-direction: column; gap: 16px; height: 100%; overflow-y: auto; padding: 4px 2px 16px; }
.stats__head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.stats__title { display: flex; align-items: center; gap: 12px; }
.stats__icon { display: flex; align-items: center; justify-content: center; width: 44px; height: 44px; border-radius: var(--shape-md); background: var(--md-primary-container); color: var(--md-on-primary-container); }
.stats__countdown { display: inline-flex; align-items: baseline; gap: 3px; padding: 6px 14px; border-radius: var(--shape-full); background: var(--md-tertiary-container); color: var(--md-on-tertiary-container); font-size: .75rem; }
.stats__countdown b { font-size: 1.25rem; font-weight: 700; }
.stats__kpis { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; }
.kpi { display: flex; flex-direction: column; gap: 2px; padding: 14px; border-radius: var(--shape-md); background: var(--md-surface-container-low); border: 1px solid var(--md-outline-variant); }
.kpi__num { font-size: 1.625rem; font-weight: 700; color: var(--md-on-surface); font-variant-numeric: tabular-nums; line-height: 1.1; }
.kpi__label { color: var(--md-on-surface-variant); }
.kpi--complete .kpi__num { color: var(--st-completed); }
.kpi--danger .kpi__num { color: var(--st-delayed); }
.kpi--warn .kpi__num { color: var(--st-warning); }
.stats__critical { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border-radius: var(--shape-md); background: var(--st-critical-fill); color: var(--st-critical); font-weight: 600; }
.stats__section { display: flex; flex-direction: column; gap: 10px; padding: 14px; border-radius: var(--shape-md); background: var(--md-surface-container-low); }
.stats__section-head { display: flex; align-items: center; gap: 8px; color: var(--md-on-surface); }
.donut-row { display: flex; align-items: center; gap: 18px; }
.donut { position: relative; width: 120px; height: 120px; border-radius: var(--shape-full); flex-shrink: 0; }
.donut__hole { position: absolute; inset: 22px; border-radius: var(--shape-full); background: var(--md-surface-container-low); display: flex; flex-direction: column; align-items: center; justify-content: center; }
.donut__total { font-size: 1.5rem; font-weight: 700; color: var(--md-on-surface); line-height: 1; }
.donut__cap { color: var(--md-on-surface-variant); }
.donut-legend { flex: 1; display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.donut-legend__row { display: flex; align-items: center; gap: 8px; padding: 5px 8px; border: none; background: transparent; border-radius: var(--shape-sm); color: var(--md-on-surface); text-align: left; }
.donut-legend__swatch { display: inline-flex; align-items: center; justify-content: center; width: 20px; height: 20px; border-radius: var(--shape-xs); color: #fff; flex-shrink: 0; }
.donut-legend__label { flex: 1; color: var(--md-on-surface-variant); }
.donut-legend__count { font-weight: 700; font-variant-numeric: tabular-nums; }
.donut-legend__pct { width: 42px; text-align: right; color: var(--md-on-surface-variant); font-variant-numeric: tabular-nums; }
.stats__nooverdue { display: flex; align-items: center; gap: 8px; color: var(--md-on-surface-variant); }
.overdue-list { display: flex; flex-direction: column; gap: 4px; }
.overdue-row { display: flex; align-items: center; gap: 10px; padding: 8px 10px; border: none; background: var(--md-surface-container); border-radius: var(--shape-sm); color: var(--md-on-surface); text-align: left; }
.overdue-row__rank { display: inline-flex; align-items: center; justify-content: center; width: 22px; height: 22px; border-radius: var(--shape-full); background: var(--md-surface-container-highest); color: var(--md-on-surface-variant); font-size: .75rem; font-weight: 700; }
.overdue-row__rank.is-top { background: var(--st-critical); color: var(--st-critical-on); }
.overdue-row__code { font-family: var(--font-mono); font-weight: 600; font-size: .8125rem; }
.overdue-row__dot { width: 9px; height: 9px; border-radius: var(--shape-full); }
.overdue-row__dot.st-critical { background: var(--st-critical); }
.overdue-row__dot.st-delayed { background: var(--st-delayed); }
.overdue-row__dot.st-warning { background: var(--st-warning); }
.overdue-row__days { margin-left: auto; font-weight: 700; color: var(--st-delayed); font-variant-numeric: tabular-nums; }
.overdue-row__arrow { color: var(--md-on-surface-variant); }
.stats__hint { display: flex; align-items: center; gap: 6px; color: var(--md-on-surface-variant); margin: 0; padding: 0 4px; }
</style>
