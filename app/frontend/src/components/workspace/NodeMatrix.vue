<script setup>
/* 多选节点完成矩阵（FR-12.5）：列=节点(按 seq)/条件，行=铺位；单元格状态色+符号；列脚完成率。
   点击单元格 → 单选详情。招商/TC 用节点模板列；工程条件用条件目录列；查验整改用聚合列。 */
import { ref, computed, watch } from 'vue'
import { api } from '@/api/client'
import { useResourceScope } from '@/composables/useResourceScope'
import { useMapStore } from '@/stores/map'
import { useCollaborationStore } from '@/stores/collaboration'
import { LAYER_META } from '@/utils/states'
import { fmtArea, pct, todayISO } from '@/utils/format'
import MdIcon from '@/components/md/MdIcon.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdProgress from '@/components/md/MdProgress.vue'
import StatePlaceholder from './StatePlaceholder.vue'

const map = useMapStore()
const collaboration = useCollaborationStore()
const layer = computed(() => map.layer)
const mode = computed(() => LAYER_META[layer.value]?.mode)
const uids = computed(() => map.multiUids)
const scope = useResourceScope(() => JSON.stringify([layer.value, ...uids.value]))
const rows = computed(() => uids.value.map((u) => map.itemByUid(u)).filter(Boolean))

const columns = ref([])        // [{key,label,seq,is_checkpoint}]
const cells = ref({})          // uid -> {colKey -> {status,ready,...}}
const status = ref('loading')
const error = ref(null)

async function load() {
  const current = scope.request()
  const requestedUids = [...uids.value]
  const requestedLayer = layer.value
  const requestedMode = mode.value
  const nextCells = {}
  let nextColumns = []
  status.value = 'loading'; error.value = null
  cells.value = {}; columns.value = []
  try {
    if (requestedMode === 'conditions') {
      const cat = await api.conditionCatalog()
      const data = await Promise.all(requestedUids.map((u) => api.conditions(u)))
      const usedKeys = new Set()
      data.forEach((d) => d.conditions.forEach((c) => usedKeys.add(c.condition_key)))
      nextColumns = cat.catalog.filter((c) => usedKeys.has(c.condition_key))
        .map((c) => ({ key: c.condition_key, label: c.condition_name }))
      requestedUids.forEach((u, idx) => {
        const m = {}
        data[idx].conditions.forEach((c) => { m[c.condition_key] = { kind: 'cond', status: c.status, required: c.required, na: c.is_applicable === false } })
        nextCells[u] = m
      })
    } else if (requestedMode === 'punchlist') {
      nextColumns = [
        { key: 'open', label: '未整改' }, { key: 'doing', label: '整改中' },
        { key: 'closed', label: '已销项' }, { key: 'overdue', label: '逾期' },
      ]
      const today = map.asOf || todayISO()
      const data = await Promise.all(requestedUids.map((u) => api.issues(u)))
      requestedUids.forEach((u, idx) => {
        const list = data[idx].issues
        const open = list.filter((i) => i.status === '未整改').length
        const doing = list.filter((i) => i.status === '整改中').length
        const closed = list.filter((i) => i.status === '已销项').length
        const overdue = list.filter((i) => i.status !== '已销项' && i.target_close_date && i.target_close_date < today).length
        nextCells[u] = {
          open: { kind: 'count', n: open, tone: open ? 'delayed' : 'muted' },
          doing: { kind: 'count', n: doing, tone: doing ? 'progress' : 'muted' },
          closed: { kind: 'count', n: closed, tone: closed ? 'completed' : 'muted' },
          overdue: { kind: 'count', n: overdue, tone: overdue ? 'critical' : 'muted' },
        }
      })
    } else {
      const tpl = await api.nodeTemplates(requestedLayer)
      nextColumns = tpl.templates.map((t) => ({ key: t.node_key, label: t.node_name, seq: t.seq, cp: t.is_checkpoint }))
      const data = await Promise.all(requestedUids.map((u) => api.nodes(u, requestedLayer)))
      requestedUids.forEach((u, idx) => {
        const m = {}
        data[idx].nodes.forEach((n) => { m[n.node_key] = { kind: 'node', status: n.status, na: n.is_applicable === false } })
        nextCells[u] = m
      })
    }
    if (!current()) return
    cells.value = nextCells; columns.value = nextColumns
    status.value = 'ready'
  } catch (e) { if (current()) { error.value = e; status.value = 'error' } }
}
watch(() => [uids.value.join(','), layer.value, map.asOf, collaboration.stamp(uids.value)], load, { immediate: true })

/* 列完成率（节点/条件：达标数 / 适用数） */
function colRate(col) {
  let done = 0, total = 0
  for (const u of uids.value) {
    const c = cells.value[u]?.[col.key]
    if (!c || c.na) continue
    if (c.kind === 'count') continue
    total++
    if (c.kind === 'node' && c.status === 'completed') done++
    if (c.kind === 'cond' && c.status === '就绪') done++
  }
  return { done, total, rate: total ? done / total : 0 }
}
const colRates = computed(() => Object.fromEntries(columns.value.map((c) => [c.key, colRate(c)])))

/* 行完成率 */
function rowRate(uid) {
  const m = cells.value[uid] || {}
  let done = 0, total = 0
  for (const col of columns.value) {
    const c = m[col.key]
    if (!c || c.na || c.kind === 'count') continue
    total++
    if (c.kind === 'node' && c.status === 'completed') done++
    if (c.kind === 'cond' && c.status === '就绪') done++
  }
  return total ? done / total : 0
}

function cellSymbol(c) {
  if (!c) return '·'
  if (c.na) return '—'
  if (c.kind === 'count') return c.n
  if (c.kind === 'node') return c.status === 'completed' ? '✓' : c.status === 'in_progress' ? '◐' : '○'
  if (c.kind === 'cond') return c.status === '就绪' ? '✓' : '○'
  return '·'
}
function cellClass(c) {
  if (!c || c.na) return 'is-na'
  if (c.kind === 'count') return `tone-${c.tone}`
  if (c.kind === 'node') return c.status === 'completed' ? 'is-done' : c.status === 'in_progress' ? 'is-progress' : 'is-todo'
  if (c.kind === 'cond') return c.status === '就绪' ? 'is-done' : 'is-todo'
  return ''
}
function selectCell(uid) { map.select(uid) }

const stats = computed(() => map.selectionStats)
</script>

<template>
  <div class="matrix-wrap">
    <!-- 多选汇总头 -->
    <div class="matrix-head">
      <div class="matrix-head__title">
        <MdIcon name="table" :size="20" />
        <span class="type-title">多选完成矩阵</span>
        <span class="matrix-head__count type-label-sm">{{ stats.count }} 个铺位</span>
      </div>
      <MdButton variant="text" small icon="close" @click="map.clearSelection()">清空选择</MdButton>
    </div>
    <div class="matrix-stats">
      <div class="matrix-stat"><span class="matrix-stat__num">{{ fmtArea(stats.area) }}</span><span class="type-label-sm">总面积</span></div>
      <div class="matrix-stat"><span class="matrix-stat__num">{{ pct(stats.completion) }}</span><span class="type-label-sm">综合完成率</span></div>
      <div class="matrix-stat"><span class="matrix-stat__num">{{ stats.avgOverdue.toFixed(1) }}</span><span class="type-label-sm">平均逾期(天)</span></div>
    </div>

    <StatePlaceholder v-if="status === 'loading'" state="loading" />
    <StatePlaceholder v-else-if="status === 'error'" state="error" :message="error?.message" retry @retry="load" />
    <StatePlaceholder v-else-if="!rows.length" state="empty" title="未选择铺位" />

    <div v-else class="matrix-scroll">
      <table class="matrix">
        <thead>
          <tr>
            <th class="matrix__corner">
              <span class="type-label-sm">铺位 ＼ {{ mode === 'conditions' ? '条件' : mode === 'punchlist' ? '事项' : '节点' }}</span>
            </th>
            <th v-for="col in columns" :key="col.key" class="matrix__colhead" :title="col.label">
              <span class="matrix__colabel">{{ col.label }}</span>
              <span v-if="col.cp" class="matrix__cp" title="检查点"><MdIcon name="flag" :size="11" /></span>
            </th>
            <th class="matrix__rowrate-head type-label-sm">行完成</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in rows" :key="item.space_uid">
            <th class="matrix__rowhead" @click="selectCell(item.space_uid)">
              <span class="matrix__code">{{ item.space_code }}</span>
              <span v-if="item.business_format" class="matrix__fmt type-label-sm">{{ item.business_format }}</span>
            </th>
            <td v-for="col in columns" :key="col.key" class="matrix__cell" @click="selectCell(item.space_uid)">
              <span :class="['matrix__chip', cellClass(cells[item.space_uid]?.[col.key])]">
                {{ cellSymbol(cells[item.space_uid]?.[col.key]) }}
              </span>
            </td>
            <td class="matrix__rowrate">
              <div class="matrix__rowrate-bar"><MdProgress :value="rowRate(item.space_uid)" :height="6" color="var(--st-completed)" /></div>
              <span class="type-label-sm">{{ pct(rowRate(item.space_uid)) }}</span>
            </td>
          </tr>
        </tbody>
        <tfoot v-if="mode !== 'punchlist'">
          <tr>
            <th class="matrix__foothead type-label-sm">列完成率</th>
            <td v-for="col in columns" :key="col.key" class="matrix__footcell">
              <span class="matrix__footrate" :class="{ 'is-full': colRates[col.key].rate >= 1 }">
                {{ pct(colRates[col.key].rate) }}
              </span>
              <span class="matrix__footcount type-label-sm">{{ colRates[col.key].done }}/{{ colRates[col.key].total }}</span>
            </td>
            <td />
          </tr>
        </tfoot>
      </table>
    </div>

    <div class="matrix-legend type-label-sm">
      <span><i class="lg is-done">✓</i> 已完成/就绪</span>
      <span><i class="lg is-progress">◐</i> 进行中</span>
      <span><i class="lg is-todo">○</i> 未开始/未就绪</span>
      <span><i class="lg is-na">—</i> 不适用</span>
      <span class="matrix-legend__hint">点击单元格查看铺位详情</span>
    </div>
  </div>
</template>

<style scoped>
.matrix-wrap { display: flex; flex-direction: column; gap: 12px; height: 100%; min-height: 0; }
.matrix-head { display: flex; align-items: center; justify-content: space-between; }
.matrix-head__title { display: flex; align-items: center; gap: 8px; color: var(--md-on-surface); }
.matrix-head__count { padding: 2px 8px; border-radius: var(--shape-full); background: var(--md-secondary-container); color: var(--md-on-secondary-container); }
.matrix-stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.matrix-stat { display: flex; flex-direction: column; gap: 2px; padding: 10px 12px; border-radius: var(--shape-md); background: var(--md-surface-container-low); }
.matrix-stat__num { font-size: 1.125rem; font-weight: 700; color: var(--md-on-surface); font-variant-numeric: tabular-nums; }
.matrix-stat .type-label-sm { color: var(--md-on-surface-variant); }
.matrix-scroll { flex: 1; min-height: 0; overflow: auto; border: 1px solid var(--md-outline-variant); border-radius: var(--shape-md); }
.matrix { border-collapse: separate; border-spacing: 0; width: max-content; min-width: 100%; }
.matrix th, .matrix td { padding: 0; }
.matrix__corner { position: sticky; left: 0; top: 0; z-index: 3; background: var(--md-surface-container-high); padding: 10px 12px; text-align: left; min-width: 130px; border-bottom: 1px solid var(--md-outline-variant); border-right: 1px solid var(--md-outline-variant); }
.matrix__colhead { position: sticky; top: 0; z-index: 2; background: var(--md-surface-container-high); padding: 8px 6px; min-width: 64px; max-width: 90px; border-bottom: 1px solid var(--md-outline-variant); vertical-align: bottom; }
.matrix__colabel { display: block; font-size: .6875rem; font-weight: 600; color: var(--md-on-surface-variant); line-height: 1.2; writing-mode: horizontal-tb; word-break: break-all; }
.matrix__cp { color: var(--md-tertiary); }
.matrix__rowrate-head { position: sticky; top: 0; z-index: 2; background: var(--md-surface-container-high); padding: 8px 10px; min-width: 90px; border-bottom: 1px solid var(--md-outline-variant); color: var(--md-on-surface-variant); }
.matrix__rowhead { position: sticky; left: 0; z-index: 1; background: var(--md-surface-container-low); padding: 8px 12px; text-align: left; cursor: pointer; border-bottom: 1px solid var(--md-outline-variant); border-right: 1px solid var(--md-outline-variant); }
.matrix__rowhead:hover { background: var(--md-surface-container); }
.matrix__code { display: block; font-family: var(--font-mono); font-size: .8125rem; font-weight: 600; color: var(--md-on-surface); }
.matrix__fmt { color: var(--md-on-surface-variant); }
.matrix__cell { text-align: center; padding: 6px; border-bottom: 1px solid var(--md-outline-variant); cursor: pointer; }
.matrix__cell:hover { background: var(--md-surface-container); }
.matrix__chip { display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px; border-radius: var(--shape-sm); font-size: .8125rem; font-weight: 700; }
.matrix__chip.is-done { background: var(--st-completed-fill); color: var(--st-completed); }
.matrix__chip.is-progress { background: var(--st-progress-fill); color: var(--st-progress); }
.matrix__chip.is-todo { background: var(--md-surface-container-high); color: var(--md-on-surface-variant); }
.matrix__chip.is-na { background: transparent; color: var(--md-outline); }
.matrix__chip.tone-critical { background: var(--st-critical-fill); color: var(--st-critical); }
.matrix__chip.tone-delayed { background: var(--st-delayed-fill); color: var(--st-delayed); }
.matrix__chip.tone-progress { background: var(--st-progress-fill); color: var(--st-progress); }
.matrix__chip.tone-completed { background: var(--st-completed-fill); color: var(--st-completed); }
.matrix__chip.tone-muted { background: var(--md-surface-container-high); color: var(--md-outline); }
.matrix__rowrate { padding: 6px 10px; border-bottom: 1px solid var(--md-outline-variant); min-width: 90px; }
.matrix__rowrate-bar { margin-bottom: 3px; }
.matrix__rowrate .type-label-sm { color: var(--md-on-surface-variant); font-variant-numeric: tabular-nums; }
.matrix__foothead { position: sticky; left: 0; z-index: 1; background: var(--md-surface-container-high); padding: 10px 12px; text-align: left; color: var(--md-on-surface-variant); border-right: 1px solid var(--md-outline-variant); }
.matrix__footcell { text-align: center; padding: 8px 6px; background: var(--md-surface-container); }
.matrix__footrate { display: block; font-size: .8125rem; font-weight: 700; color: var(--md-on-surface); font-variant-numeric: tabular-nums; }
.matrix__footrate.is-full { color: var(--st-completed); }
.matrix__footcount { color: var(--md-on-surface-variant); }
.matrix-legend { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; color: var(--md-on-surface-variant); }
.matrix-legend span { display: inline-flex; align-items: center; gap: 5px; }
.matrix-legend .lg { display: inline-flex; align-items: center; justify-content: center; width: 20px; height: 20px; border-radius: var(--shape-xs); font-style: normal; font-weight: 700; font-size: .75rem; }
.lg.is-done { background: var(--st-completed-fill); color: var(--st-completed); }
.lg.is-progress { background: var(--st-progress-fill); color: var(--st-progress); }
.lg.is-todo { background: var(--md-surface-container-high); color: var(--md-on-surface-variant); }
.lg.is-na { background: transparent; color: var(--md-outline); }
.matrix-legend__hint { margin-left: auto; opacity: .8; }
</style>
