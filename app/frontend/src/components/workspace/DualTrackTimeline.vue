<script setup>
/* 双轨时间轴（FR-12.4，stage/sequential）：上轨计划灰线 / 下轨实际；锚点上轨粗体下划线、下轨红虚线框。
   巡场仅 status/actual_date/remark；管理员计划日期/增删。纠错重开须 reason（FLOW-05）。 */
import { ref, computed, watch } from 'vue'
import { api } from '@/api/client'
import { useResourceScope } from '@/composables/useResourceScope'
import { useEditLease } from '@/composables/useEditLease'
import LeaseNotice from './LeaseNotice.vue'
import { useAuthStore } from '@/stores/auth'
import { useMapStore } from '@/stores/map'
import { useCollaborationStore } from '@/stores/collaboration'
import { useUiStore } from '@/stores/ui'
import { NODE_STATUS } from '@/utils/states'
import { fmtDate } from '@/utils/format'
import MdIcon from '@/components/md/MdIcon.vue'
import MdIconButton from '@/components/md/MdIconButton.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdDialog from '@/components/md/MdDialog.vue'
import MdTextField from '@/components/md/MdTextField.vue'
import MdSelect from '@/components/md/MdSelect.vue'
import StatePlaceholder from './StatePlaceholder.vue'

const props = defineProps({ uid: String, layer: String, item: Object })
const auth = useAuthStore()
const map = useMapStore()
const collaboration = useCollaborationStore()
const ui = useUiStore()
const scope = useResourceScope(() => JSON.stringify([props.uid, props.layer]))
const lease = useEditLease(() => JSON.stringify([props.uid, props.layer]))
let editContext = null
let addContext = null

const nodes = ref([])
const status = ref('loading')
const error = ref(null)
const canEdit = computed(() => auth.canWriteLayer(props.layer))
const isPatrol = computed(() => auth.isPatrol)
const anchorKey = computed(() => props.item?.anchor?.node_key)

async function load() {
  const current = scope.request()
  status.value = 'loading'; error.value = null; nodes.value = []
  try {
    const res = await api.nodes(props.uid, props.layer)
    if (!current()) return
    nodes.value = res.nodes.filter((n) => n.is_applicable !== false)
    status.value = 'ready'
  } catch (e) { if (current()) { error.value = e; status.value = 'error' } }
}
watch(() => [props.uid, props.layer, collaboration.stamp([props.uid])], load, { immediate: true })

/* ---- 编辑对话框 ---- */
const editOpen = ref(false)
const editing = ref(null)
const form = ref({})
const reason = ref('')
const saving = ref(false)
const formError = ref('')
const conflict = ref(null)

async function openEdit(n) {
  if (!canEdit.value || saving.value || (isPatrol.value && n.version == null)) return
  const ctx = scope.capture({ uid: props.uid, layer: props.layer, key: n.node_key })
  n = await lease.open(ctx, async () => (await api.nodes(ctx.uid, ctx.layer)).nodes.find(row => row.node_key === ctx.key && row.is_applicable !== false))
  if (!n || !ctx.current()) return
  if (isPatrol.value && n.version == null) { await lease.cancel(); return }
  editContext = ctx
  editing.value = { ...n }
  form.value = { status: n.status, planned_date: n.planned_date || '', actual_date: n.actual_date || '', owner: n.owner || '', remark: n.remark || '' }
  reason.value = ''
  formError.value = ''
  conflict.value = null
  editOpen.value = true
}
const needReason = computed(() => lease.latest.value?.status === 'completed' && form.value.status !== 'completed')

async function save() {
  const ctx = editContext
  if (!editOpen.value || !ctx?.current() || !canEdit.value || saving.value || !lease.canSubmit.value) return
  formError.value = ''
  if (needReason.value && !reason.value.trim()) { formError.value = '重开节点必须填写原因'; return }
  saving.value = true
  const version = lease.latest.value.version
  const body = version == null ? {} : { version }
  if (isPatrol.value) {
    body.status = form.value.status
    body.actual_date = form.value.actual_date || null
    body.remark = form.value.remark
  } else {
    Object.assign(body, {
      status: form.value.status, planned_date: form.value.planned_date || null,
      actual_date: form.value.actual_date || null, owner: form.value.owner, remark: form.value.remark,
    })
  }
  if (needReason.value) body.reason = reason.value
  try {
    await lease.save(ctx, proof => version == null
      ? api.createNode(ctx.uid, { layer_id: ctx.layer, node_key: ctx.key, ...body }, proof)
      : api.patchNode(ctx.uid, ctx.key, body, proof))
    if (ctx !== editContext || !ctx.current()) return
    ui.success('节点已更新')
    editOpen.value = false
    await load()
    await map.refresh()
  } catch (e) {
    if (ctx !== editContext || !ctx.current()) return
    if (e.code === 'VERSION_CONFLICT') { conflict.value = e.details; formError.value = '数据已被他人更新，请核对最新值后重试' }
    else formError.value = e.message
  } finally { if (ctx === editContext && ctx.current()) saving.value = false }
}

/* ---- 管理员增删节点 ---- */
const addOpen = ref(false)
const templates = ref([])
const addForm = ref({ node_key: '', planned_date: '', owner: '' })
async function openAdd() {
  if (!canEdit.value || isPatrol.value) return
  const ctx = scope.capture({ uid: props.uid, layer: props.layer })
  try {
    const res = await lease.open(ctx, async () => {
      const [catalog, current] = await Promise.all([api.nodeTemplates(ctx.layer), api.nodes(ctx.uid, ctx.layer)])
      const existing = new Set(current.nodes.filter(n => n.version != null).map(n => n.node_key))
      return { templates: catalog.templates.filter(t => !existing.has(t.node_key)) }
    })
    if (!res || !ctx.current()) return
    addContext = ctx
    templates.value = res.templates
    addForm.value = { node_key: '', planned_date: '', owner: '' }
    addOpen.value = true
  } catch (e) { if (ctx === addContext && ctx.current()) ui.error(e.message) }
}
async function doAdd() {
  const ctx = addContext
  if (!addOpen.value || !ctx?.current() || !canEdit.value || isPatrol.value || !addForm.value.node_key || !lease.canSubmit.value) return
  try {
    await lease.save(ctx, proof => api.createNode(ctx.uid, { layer_id: ctx.layer, node_key: addForm.value.node_key, planned_date: addForm.value.planned_date || null, owner: addForm.value.owner || null }, proof))
    if (ctx !== addContext || !ctx.current()) return
    ui.success('节点已新增'); addOpen.value = false; await load(); await map.refresh()
  } catch (e) { if (ctx === addContext && ctx.current()) ui.error(e.message) }
}
async function doDelete(n) {
  if (!canEdit.value || isPatrol.value || n.version == null) return
  const ctx = scope.capture({ uid: props.uid, layer: props.layer, key: n.node_key })
  const current = await lease.open(ctx, async () => (await api.nodes(ctx.uid, ctx.layer)).nodes.find(row => row.node_key === ctx.key && row.version != null))
  if (!current || !ctx.current()) return
  try {
    const ok = await ui.ask({ title: '删除节点', message: `确认删除「${current.node_name}」？此操作写审计。`, danger: true, confirmText: '删除' })
    if (!ok || !ctx.current()) return
    await lease.save(ctx, proof => api.deleteNode(ctx.uid, ctx.key, current.version, ctx.layer, proof))
    if (!ctx.current()) return
    ui.success('节点已删除'); await load(); await map.refresh()
  } catch (e) { if (ctx.current()) ui.error(e.message) }
  finally { if (ctx.current()) await lease.cancel() }
}
watch(() => [props.uid, props.layer], () => {
  editOpen.value = false; addOpen.value = false; saving.value = false
  editContext = null; addContext = null
}, { flush: 'sync' })
watch(() => editOpen.value || addOpen.value, open => { if (!open) lease.cancel() }, { flush: 'sync' })
function symbol(n) { return n.status === 'completed' ? '✓' : n.status === 'in_progress' ? '○→' : '○' }
</script>

<template>
  <div class="timeline-wrap">
    <LeaseNotice v-if="!editOpen && !addOpen" :lease="lease" />
    <!-- 锚点摘要 -->
    <div v-if="item?.anchor" class="anchor-card" :class="item.state === 'CRITICAL' ? 'is-critical' : ''">
      <div class="anchor-card__head">
        <MdIcon name="flag" :size="18" />
        <span class="type-label-lg">当前锚点 · {{ item.anchor.node_name }}</span>
        <span class="anchor-card__seq type-label-sm">{{ item.anchor.seq }}</span>
      </div>
      <div class="anchor-card__grid type-label-sm">
        <span>计划 <b>{{ fmtDate(item.anchor.planned_date) }}</b></span>
        <span>实际 <b>{{ fmtDate(item.anchor.actual_date) }}</b></span>
        <span>责任人 <b>{{ item.anchor.owner || '—' }}</b></span>
        <span v-if="item.anchor.overdue_days > 0" class="anchor-card__overdue">逾期 {{ item.anchor.overdue_days }} 天</span>
        <span v-else-if="item.anchor.remaining_days != null">剩余 {{ item.anchor.remaining_days }} 天</span>
      </div>
    </div>

    <div class="timeline-head">
      <span class="type-label" style="color:var(--md-on-surface-variant);">节点时间轴（{{ nodes.length }}）</span>
      <MdButton v-if="canEdit && !isPatrol" variant="text" small icon="add" :disabled="!!collaboration.owner(uid)" @click="openAdd">新增节点</MdButton>
    </div>

    <StatePlaceholder v-if="status === 'loading'" state="loading" compact />
    <StatePlaceholder v-else-if="status === 'error'" state="error" compact :message="error?.message" retry @retry="load" />
    <StatePlaceholder v-else-if="!nodes.length" state="empty" compact title="暂无节点" />

    <div v-else class="timeline">
      <div v-for="n in nodes" :key="n.node_key"
           :class="['tl-node', { 'is-anchor': n.node_key === anchorKey, 'is-done': n.status === 'completed' }]">
        <div class="tl-rail">
          <span :class="['tl-symbol', `tl-symbol--${n.status}`]">{{ symbol(n) }}</span>
          <span class="tl-line" />
        </div>
        <div class="tl-content">
          <div class="tl-name">
            <span class="type-label-lg">{{ n.seq }}. {{ n.node_name }}</span>
            <span v-if="n.is_checkpoint" class="tl-cp type-label-sm" title="检查点"><MdIcon name="flag" :size="12" /> 检查点</span>
          </div>
          <div class="tl-tracks">
            <div :class="['tl-track', 'tl-track--plan', { 'is-anchor': n.node_key === anchorKey }]">
              <span class="tl-track__label">计划</span><span class="tl-track__date">{{ fmtDate(n.planned_date) }}</span>
            </div>
            <div :class="['tl-track', 'tl-track--actual', { 'is-anchor': n.node_key === anchorKey }]">
              <span class="tl-track__label">实际</span><span class="tl-track__date">{{ fmtDate(n.actual_date) }}</span>
            </div>
          </div>
          <div class="tl-meta type-label-sm">
            <span>{{ NODE_STATUS[n.status]?.label }}</span>
            <span v-if="n.owner">· {{ n.owner }}</span>
            <span v-if="n.remark" class="tl-remark">· {{ n.remark }}</span>
          </div>
        </div>
        <div v-if="canEdit && (!isPatrol || n.version != null)" class="tl-actions">
          <MdIconButton icon="edit" :size="18" title="编辑" :disabled="!!collaboration.owner(uid)" @click="openEdit(n)" />
          <MdIconButton v-if="!isPatrol && n.version != null" icon="delete" :size="18" title="删除" danger :disabled="!!collaboration.owner(uid)" @click="doDelete(n)" />
        </div>
      </div>
    </div>

    <!-- 编辑对话框 -->
    <MdDialog v-model="editOpen" :title="`编辑 · ${editing?.node_name || ''}`" icon="edit" :loading="saving" max-width="480px">
      <div class="edit-form">
        <LeaseNotice :lease="lease" />
        <MdSelect v-model="form.status" label="状态" :options="[{ value: 'not_started', label: '未开始' }, { value: 'in_progress', label: '进行中' }, { value: 'completed', label: '已完成' }]" />
        <MdTextField v-model="form.actual_date" type="date" label="实际日期" leading-icon="calendar" />
        <MdTextField v-if="!isPatrol" v-model="form.planned_date" type="date" label="计划日期" leading-icon="calendar" />
        <MdTextField v-if="!isPatrol" v-model="form.owner" label="责任人" leading-icon="person" />
        <MdTextField v-model="form.remark" label="备注" leading-icon="notebook" multiline :rows="2" />
        <MdTextField v-if="needReason" v-model="reason" label="重开原因（必填）" leading-icon="warning" :error="formError && !reason ? '重开须填原因' : ''" />
        <div v-if="conflict" class="conflict-box">
          <p class="type-label" style="margin:0 0 6px;color:var(--md-error);">版本冲突 · 最新值（v{{ conflict.current_version }}）</p>
          <div class="type-label-sm" style="display:flex;flex-wrap:wrap;gap:8px;">
            <span v-for="(v, k) in conflict.latest" :key="k">{{ k }}: {{ v ?? '—' }}</span>
          </div>
        </div>
        <p v-if="formError" class="type-body" style="color:var(--md-error);margin:0;">{{ formError }}</p>
      </div>
      <template #actions>
        <MdButton variant="text" @click="editOpen = false">取消</MdButton>
        <MdButton icon="save" :loading="saving" :disabled="!lease.canSubmit.value" @click="save">保存</MdButton>
      </template>
    </MdDialog>

    <!-- 新增节点对话框 -->
    <MdDialog v-model="addOpen" title="新增节点" icon="add" max-width="440px">
      <div class="edit-form">
        <LeaseNotice :lease="lease" />
        <MdSelect v-model="addForm.node_key" label="节点" :options="templates.map((t) => ({ value: t.node_key, label: `${t.seq}. ${t.node_name}` }))" />
        <MdTextField v-model="addForm.planned_date" type="date" label="计划日期" leading-icon="calendar" />
        <MdTextField v-model="addForm.owner" label="责任人" leading-icon="person" />
      </div>
      <template #actions>
        <MdButton variant="text" @click="addOpen = false">取消</MdButton>
        <MdButton icon="add" :disabled="!lease.canSubmit.value" @click="doAdd">新增</MdButton>
      </template>
    </MdDialog>
  </div>
</template>

<style scoped>
.timeline-wrap { display: flex; flex-direction: column; gap: 12px; }
.anchor-card { padding: 12px 14px; border-radius: var(--shape-md); background: var(--md-primary-container); color: var(--md-on-primary-container); }
.anchor-card.is-critical { background: var(--st-critical-fill); color: var(--st-critical); }
.anchor-card__head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.anchor-card__seq { margin-left: auto; padding: 1px 8px; border-radius: var(--shape-full); background: rgb(0 0 0 / .12); }
.anchor-card__grid { display: flex; flex-wrap: wrap; gap: 12px; }
.anchor-card__overdue { color: var(--st-delayed); font-weight: 700; }
.timeline-head { display: flex; align-items: center; justify-content: space-between; }
.timeline { display: flex; flex-direction: column; }
.tl-node { display: flex; gap: 12px; padding: 10px 0; }
.tl-rail { display: flex; flex-direction: column; align-items: center; width: 28px; flex-shrink: 0; }
.tl-symbol { display: flex; align-items: center; justify-content: center; width: 26px; height: 26px; border-radius: var(--shape-full); font-size: .8125rem; font-weight: 700; background: var(--md-surface-container-highest); color: var(--md-on-surface-variant); z-index: 1; }
.tl-symbol--completed { background: var(--st-completed); color: var(--st-completed-on); }
.tl-symbol--in_progress { background: var(--st-progress); color: var(--st-progress-on); }
.tl-line { flex: 1; width: 2px; background: var(--md-outline-variant); margin-top: 2px; }
.tl-node:last-child .tl-line { display: none; }
.tl-content { flex: 1; min-width: 0; }
.tl-name { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.tl-cp { display: inline-flex; align-items: center; gap: 3px; padding: 1px 6px; border-radius: var(--shape-xs); background: var(--md-tertiary-container); color: var(--md-on-tertiary-container); }
.tl-tracks { display: flex; flex-direction: column; gap: 4px; }
.tl-track { display: flex; align-items: center; gap: 8px; padding: 4px 10px; border-radius: var(--shape-xs); font-size: .8125rem; }
.tl-track--plan { background: var(--md-surface-container); color: var(--md-on-surface-variant); border-left: 2px solid var(--md-outline); }
.tl-track--actual { background: var(--md-surface-container-low); color: var(--md-on-surface); border-left: 2px solid var(--st-completed); }
.tl-track__label { font-size: .6875rem; opacity: .7; width: 28px; }
.tl-track__date { font-family: var(--font-mono); }
.tl-track--plan.is-anchor { font-weight: 700; text-decoration: underline; color: var(--md-on-surface); border-left-color: var(--md-primary); }
.tl-track--actual.is-anchor { border: 1.5px dashed var(--st-delayed); background: var(--st-delayed-fill); }
.tl-meta { display: flex; gap: 6px; margin-top: 6px; color: var(--md-on-surface-variant); flex-wrap: wrap; }
.tl-remark { opacity: .8; }
.tl-actions { display: flex; flex-direction: column; gap: 2px; }
.tl-node.is-anchor .tl-content { background: color-mix(in srgb, var(--md-primary) 5%, transparent); border-radius: var(--shape-sm); padding: 4px 8px; margin: -4px -8px; }
.edit-form { display: flex; flex-direction: column; gap: 16px; }
.conflict-box { padding: 10px 12px; border-radius: var(--shape-sm); background: var(--md-error-container); color: var(--md-on-error-container); }
</style>