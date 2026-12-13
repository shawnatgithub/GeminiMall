<script setup>
/* 查验整改清单（§4.11 / FLOW-05）：事项/风险/目标销项日/状态；销项·重开（须 reason）。
   target_close_date 早于今日且未销项 → 事实深红依据。巡场仅 status；管理员计划类字段。 */
import { ref, computed, watch } from 'vue'
import { api } from '@/api/client'
import { useResourceScope } from '@/composables/useResourceScope'
import { useEditLease } from '@/composables/useEditLease'
import LeaseNotice from './LeaseNotice.vue'
import { useAuthStore } from '@/stores/auth'
import { useMapStore } from '@/stores/map'
import { useCollaborationStore } from '@/stores/collaboration'
import { useUiStore } from '@/stores/ui'
import { ISSUE_STATUS, RISK_LEVELS, RISK_META } from '@/utils/states'
import { fmtDate, todayISO } from '@/utils/format'
import MdIcon from '@/components/md/MdIcon.vue'
import MdIconButton from '@/components/md/MdIconButton.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdDialog from '@/components/md/MdDialog.vue'
import MdTextField from '@/components/md/MdTextField.vue'
import MdSelect from '@/components/md/MdSelect.vue'
import StatePlaceholder from './StatePlaceholder.vue'

const props = defineProps({ uid: String, item: Object })
const auth = useAuthStore()
const map = useMapStore()
const collaboration = useCollaborationStore()
const ui = useUiStore()
const scope = useResourceScope(() => props.uid)
const lease = useEditLease(() => props.uid)
let editContext = null
let flowContext = null

const issues = ref([])
const status = ref('loading')
const error = ref(null)
const canEdit = computed(() => auth.canWriteLayer('punchlist'))
const isPatrol = computed(() => auth.isPatrol)
const today = computed(() => map.asOf || todayISO())

async function load() {
  const current = scope.request()
  status.value = 'loading'; error.value = null; issues.value = []
  try {
    const res = await api.issues(props.uid)
    if (!current()) return
    issues.value = res.issues
    status.value = 'ready'
  } catch (e) { if (current()) { error.value = e; status.value = 'error' } }
}
watch(() => [props.uid, collaboration.stamp([props.uid])], load, { immediate: true })

const openCount = computed(() => issues.value.filter((i) => i.status !== '已销项').length)
const overdueCount = computed(() => issues.value.filter((i) => i.status !== '已销项' && i.target_close_date && i.target_close_date < today.value).length)

function isOverdue(i) { return i.status !== '已销项' && i.target_close_date && i.target_close_date < today.value }
function riskMeta(i) { return RISK_META[i.risk_level] || RISK_META['中'] }
function statusClass(i) {
  if (i.status === '已销项') return 'is-closed'
  if (isOverdue(i)) return 'is-overdue'
  if (i.status === '整改中') return 'is-progress'
  return 'is-open'
}

/* ---- 状态流转（销项 / 重开 / 整改中） ---- */
const flowOpen = ref(false)
const flowIssue = ref(null)
const flowStatus = ref('')
const flowReason = ref('')
const flowSaving = ref(false)
const flowError = ref('')
const flowConflict = ref(null)
const needReason = computed(() => lease.latest.value?.status === '已销项' && flowStatus.value !== '已销项')

async function openFlow(i, target) {
  if (!canEdit.value || flowSaving.value) return
  const ctx = scope.capture({ uid: props.uid, id: i.id })
  i = await lease.open(ctx, async () => (await api.issues(ctx.uid)).issues.find(row => row.id === ctx.id))
  if (!i || !ctx.current()) return
  flowContext = ctx
  flowIssue.value = { ...i }; flowStatus.value = target
  flowReason.value = ''; flowError.value = ''; flowConflict.value = null
  flowOpen.value = true
}
async function doFlow() {
  const ctx = flowContext
  if (!flowOpen.value || !ctx?.current() || !canEdit.value || flowSaving.value || !lease.canSubmit.value) return
  flowError.value = ''
  if (needReason.value && !flowReason.value.trim()) { flowError.value = '重开必须填写原因'; return }
  flowSaving.value = true
  const body = { version: lease.latest.value.version, status: flowStatus.value }
  if (needReason.value) body.reason = flowReason.value
  try {
    await lease.save(ctx, proof => api.patchIssue(ctx.uid, ctx.id, body, proof))
    if (ctx !== flowContext || !ctx.current()) return
    ui.success(flowStatus.value === '已销项' ? '事项已销项' : '状态已更新')
    flowOpen.value = false
    await load(); await map.refresh()
  } catch (e) {
    if (ctx !== flowContext || !ctx.current()) return
    if (e.code === 'VERSION_CONFLICT') { flowConflict.value = e.details; flowError.value = '数据已被他人更新，请刷新后重试' }
    else flowError.value = e.message
  } finally { if (ctx === flowContext && ctx.current()) flowSaving.value = false }
}

/* ---- 新增 / 编辑事项 ---- */
const editOpen = ref(false)
const editing = ref(null)
const form = ref({ issue_desc: '', risk_level: '中', target_close_date: '', raised_at: '' })
const saving = ref(false)
const formError = ref('')
const conflict = ref(null)

async function openCreate() {
  if (!canEdit.value || saving.value) return
  const ctx = scope.capture({ uid: props.uid })
  const current = await lease.open(ctx, () => api.issues(ctx.uid))
  if (!current || !ctx.current()) return
  editContext = ctx
  editing.value = null
  form.value = { issue_desc: '', risk_level: '中', target_close_date: '', raised_at: today.value }
  formError.value = ''; conflict.value = null; editOpen.value = true
}
async function openEdit(i) {
  if (!canEdit.value || isPatrol.value || saving.value) return
  const ctx = scope.capture({ uid: props.uid, id: i.id })
  i = await lease.open(ctx, async () => (await api.issues(ctx.uid)).issues.find(row => row.id === ctx.id))
  if (!i || !ctx.current()) return
  editContext = ctx
  editing.value = { ...i }
  form.value = { issue_desc: i.issue_desc, risk_level: i.risk_level, target_close_date: i.target_close_date || '', raised_at: i.raised_at || '' }
  formError.value = ''; conflict.value = null; editOpen.value = true
}
async function doSave() {
  const ctx = editContext
  if (!editOpen.value || !ctx?.current() || !canEdit.value || saving.value || !lease.canSubmit.value) return
  formError.value = ''
  if (!form.value.issue_desc.trim()) { formError.value = '请填写问题描述'; return }
  if (!form.value.target_close_date) { formError.value = '目标销项日期必填（事实深红依据）'; return }
  saving.value = true
  try {
    if (ctx.id) {
      await lease.save(ctx, proof => api.patchIssue(ctx.uid, ctx.id, {
        version: lease.latest.value.version, issue_desc: form.value.issue_desc,
        risk_level: form.value.risk_level, target_close_date: form.value.target_close_date,
      }, proof))
      if (ctx !== editContext || !ctx.current()) return
      ui.success('事项已更新')
    } else {
      await lease.save(ctx, proof => api.createIssue(ctx.uid, {
        issue_desc: form.value.issue_desc, risk_level: form.value.risk_level,
        target_close_date: form.value.target_close_date, raised_at: form.value.raised_at || null,
      }, proof))
      if (ctx !== editContext || !ctx.current()) return
      ui.success('整改事项已新增')
    }
    editOpen.value = false
    await load(); await map.refresh()
  } catch (e) {
    if (ctx !== editContext || !ctx.current()) return
    if (e.code === 'VERSION_CONFLICT') { conflict.value = e.details; formError.value = '数据已被他人更新，请核对后重试' }
    else formError.value = e.message
  } finally { if (ctx === editContext && ctx.current()) saving.value = false }
}
watch(() => props.uid, () => {
  editOpen.value = false; flowOpen.value = false
  saving.value = false; flowSaving.value = false
  editContext = null; flowContext = null
}, { flush: 'sync' })
watch(() => editOpen.value || flowOpen.value, open => { if (!open) lease.cancel() }, { flush: 'sync' })
</script>

<template>
  <div class="punch-wrap">
    <LeaseNotice v-if="!editOpen && !flowOpen" :lease="lease" />
    <!-- 概览 -->
    <div class="punch-summary">
      <div class="punch-summary__metric">
        <span class="punch-summary__num">{{ openCount }}</span>
        <span class="type-label-sm">未销项</span>
      </div>
      <div v-if="overdueCount" class="punch-summary__overdue">
        <MdIcon name="warning" :size="18" />
        <span class="type-label-lg">{{ overdueCount }} 项已逾期</span>
      </div>
      <div class="punch-summary__total type-label-sm">共 {{ issues.length }} 项</div>
    </div>

    <div class="punch-head">
      <span class="type-label" style="color:var(--md-on-surface-variant);">整改事项</span>
      <MdButton v-if="canEdit" variant="text" small icon="add" :disabled="!!collaboration.owner(uid)" @click="openCreate">新增事项</MdButton>
    </div>

    <StatePlaceholder v-if="status === 'loading'" state="loading" compact />
    <StatePlaceholder v-else-if="status === 'error'" state="error" compact :message="error?.message" retry @retry="load" />
    <StatePlaceholder v-else-if="!issues.length" state="empty" compact title="暂无整改事项"
                      message="查验发现的问题可在此登记并跟踪销项" />

    <div v-else class="punch-list">
      <div v-for="i in issues" :key="i.id" :class="['punch-item', statusClass(i)]">
        <div class="punch-item__head">
          <span class="punch-risk type-label-sm" :style="{ color: riskMeta(i).color }">
            <MdIcon :name="riskMeta(i).icon" :size="14" /> {{ i.risk_level }}风险
          </span>
          <span :class="['punch-status', 'type-label-sm', statusClass(i)]">
            <MdIcon :name="i.status === '已销项' ? 'check_circle' : isOverdue(i) ? 'warning' : 'schedule'" :size="13" />
            {{ i.status }}{{ isOverdue(i) ? ' · 逾期' : '' }}
          </span>
          <MdIconButton v-if="canEdit && !isPatrol" icon="edit" :size="16" title="编辑" :disabled="!!collaboration.owner(uid)" @click="openEdit(i)" />
        </div>
        <p class="punch-item__desc type-body">{{ i.issue_desc }}</p>
        <div class="punch-item__meta type-label-sm">
          <span><MdIcon name="calendar" :size="12" /> 目标 {{ fmtDate(i.target_close_date) }}</span>
          <span v-if="i.raised_by"><MdIcon name="person" :size="12" /> {{ i.raised_by }}</span>
          <span v-if="i.closed_at" class="punch-closed"><MdIcon name="verified" :size="12" /> {{ fmtDate(i.closed_at) }} 销项</span>
        </div>
        <!-- 操作 -->
        <div v-if="canEdit" class="punch-item__actions">
          <template v-if="i.status !== '已销项'">
            <MdButton v-if="i.status === '未整改'" variant="outlined" small icon="play" :disabled="!!collaboration.owner(uid)" @click="openFlow(i, '整改中')">开始整改</MdButton>
            <MdButton variant="tonal" small icon="check" :disabled="!!collaboration.owner(uid)" @click="openFlow(i, '已销项')">销项</MdButton>
          </template>
          <MdButton v-else variant="outlined" small icon="restart" danger :disabled="!!collaboration.owner(uid)" @click="openFlow(i, '整改中')">重开</MdButton>
        </div>
      </div>
    </div>

    <!-- 状态流转对话框 -->
    <MdDialog v-model="flowOpen" :title="flowStatus === '已销项' ? '确认销项' : needReason ? '重开事项' : '更新状态'"
              :icon="flowStatus === '已销项' ? 'check_circle' : 'restart'" :loading="flowSaving" max-width="440px">
      <div class="edit-form">
        <LeaseNotice :lease="lease" />
        <p class="type-body" style="margin:0;color:var(--md-on-surface);">{{ flowIssue?.issue_desc }}</p>
        <p class="type-label-sm" style="margin:0;color:var(--md-on-surface-variant);">
          {{ flowIssue?.status }} → {{ flowStatus }}
        </p>
        <MdTextField v-if="needReason" v-model="flowReason" label="重开原因（必填）" leading-icon="warning" multiline :rows="2"
                     :error="flowError && !flowReason ? '重开须填原因' : ''" />
        <div v-if="flowConflict" class="conflict-box">
          <p class="type-label" style="margin:0;color:var(--md-error);">版本冲突（v{{ flowConflict.current_version }}），请刷新后重试</p>
        </div>
        <p v-if="flowError" class="type-body" style="color:var(--md-error);margin:0;">{{ flowError }}</p>
      </div>
      <template #actions>
        <MdButton variant="text" @click="flowOpen = false">取消</MdButton>
        <MdButton :icon="flowStatus === '已销项' ? 'check' : 'restart'" :danger="needReason" :loading="flowSaving" :disabled="!lease.canSubmit.value" @click="doFlow">
          {{ flowStatus === '已销项' ? '确认销项' : '确认' }}
        </MdButton>
      </template>
    </MdDialog>

    <!-- 新增 / 编辑对话框 -->
    <MdDialog v-model="editOpen" :title="editing ? '编辑事项' : '新增整改事项'" icon="fact_check" :loading="saving" max-width="480px">
      <div class="edit-form">
        <LeaseNotice :lease="lease" />
        <MdTextField v-model="form.issue_desc" label="问题描述" leading-icon="assignment" multiline :rows="3" />
        <MdSelect v-model="form.risk_level" label="风险等级" :options="RISK_LEVELS" />
        <MdTextField v-model="form.target_close_date" type="date" label="目标销项日期（必填）" leading-icon="calendar"
                     :error="formError && !form.target_close_date ? '目标销项日期必填' : ''" />
        <MdTextField v-if="!editing" v-model="form.raised_at" type="date" label="提出日期" leading-icon="calendar" />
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
        <MdButton icon="save" :loading="saving" :disabled="!lease.canSubmit.value" @click="doSave">{{ editing ? '保存' : '新增' }}</MdButton>
      </template>
    </MdDialog>
  </div>
</template>

<style scoped>
.punch-wrap { display: flex; flex-direction: column; gap: 12px; }
.punch-summary { display: flex; align-items: center; gap: 16px; padding: 14px; border-radius: var(--shape-md); background: var(--md-surface-container-low); }
.punch-summary__metric { display: flex; align-items: baseline; gap: 6px; }
.punch-summary__num { font-size: 1.75rem; font-weight: 700; color: var(--md-on-surface); font-variant-numeric: tabular-nums; }
.punch-summary__metric .type-label-sm { color: var(--md-on-surface-variant); }
.punch-summary__overdue { display: inline-flex; align-items: center; gap: 6px; padding: 4px 12px; border-radius: var(--shape-full); background: var(--st-critical-fill); color: var(--st-critical); font-weight: 600; }
.punch-summary__total { margin-left: auto; color: var(--md-on-surface-variant); }
.punch-head { display: flex; align-items: center; justify-content: space-between; }
.punch-list { display: flex; flex-direction: column; gap: 10px; }
.punch-item { padding: 12px 14px; border-radius: var(--shape-md); background: var(--md-surface-container-low); border: 1px solid var(--md-outline-variant); border-left: 4px solid var(--md-outline); display: flex; flex-direction: column; gap: 8px; }
.punch-item.is-overdue { border-left-color: var(--st-critical); }
.punch-item.is-open { border-left-color: var(--st-delayed); }
.punch-item.is-progress { border-left-color: var(--st-progress); }
.punch-item.is-closed { border-left-color: var(--st-completed); opacity: .8; }
.punch-item__head { display: flex; align-items: center; gap: 8px; }
.punch-risk { display: inline-flex; align-items: center; gap: 3px; font-weight: 700; }
.punch-status { display: inline-flex; align-items: center; gap: 3px; margin-left: auto; padding: 2px 8px; border-radius: var(--shape-full); }
.punch-status.is-overdue { background: var(--st-critical-fill); color: var(--st-critical); }
.punch-status.is-open { background: var(--st-delayed-fill); color: var(--st-delayed); }
.punch-status.is-progress { background: var(--st-progress-fill); color: var(--st-progress); }
.punch-status.is-closed { background: var(--st-completed-fill); color: var(--st-completed); }
.punch-item__desc { margin: 0; color: var(--md-on-surface); }
.punch-item__meta { display: flex; flex-wrap: wrap; gap: 4px 14px; color: var(--md-on-surface-variant); }
.punch-item__meta span { display: inline-flex; align-items: center; gap: 3px; }
.punch-closed { color: var(--st-completed); }
.punch-item__actions { display: flex; gap: 8px; flex-wrap: wrap; }
.edit-form { display: flex; flex-direction: column; gap: 16px; }
.conflict-box { padding: 10px 12px; border-radius: var(--shape-sm); background: var(--md-error-container); color: var(--md-on-error-container); }
</style>
