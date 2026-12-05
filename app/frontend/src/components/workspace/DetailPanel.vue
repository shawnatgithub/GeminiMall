<script setup>
/* 右列详情（FR-12.5）：铺位头部 + 状态概览卡 + 动态内容（按图层模式）+ 历史审计 tab。
   内容：stage/sequential→双轨时间轴；conditions→条件清单；punchlist→整改清单。
   管理员可编辑铺位属性 / 编号变更（DOM-01，须 reason）。历史审计仅 Admin 可见。 */
import { ref, computed, watch } from 'vue'
import { api } from '@/api/client'
import { useResourceScope } from '@/composables/useResourceScope'
import { useEditLease } from '@/composables/useEditLease'
import LeaseNotice from './LeaseNotice.vue'
import { useAuthStore } from '@/stores/auth'
import { useMapStore } from '@/stores/map'
import { useCollaborationStore } from '@/stores/collaboration'
import { useUiStore } from '@/stores/ui'
import { stateMeta, LAYER_META, BUSINESS_FORMATS } from '@/utils/states'
import { fmtArea, fmtDate, fmtDateTime, pct, criticalReasonText } from '@/utils/format'
import MdIcon from '@/components/md/MdIcon.vue'
import MdIconButton from '@/components/md/MdIconButton.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdTabs from '@/components/md/MdTabs.vue'
import MdDialog from '@/components/md/MdDialog.vue'
import MdTextField from '@/components/md/MdTextField.vue'
import MdSelect from '@/components/md/MdSelect.vue'
import StateBadge from './StateBadge.vue'
import StatePlaceholder from './StatePlaceholder.vue'
import DualTrackTimeline from './DualTrackTimeline.vue'
import ConditionsPanel from './ConditionsPanel.vue'
import PunchlistPanel from './PunchlistPanel.vue'

const auth = useAuthStore()
const map = useMapStore()
const collaboration = useCollaborationStore()
const editingOwner = computed(() => collaboration.owner(map.selectedUid))
const ui = useUiStore()
const emit = defineEmits(['locate', 'close'])

const item = computed(() => map.selectedItem)
const uid = computed(() => map.selectedUid)
const layerMeta = computed(() => LAYER_META[map.layer])
const mode = computed(() => layerMeta.value?.mode)
const m = computed(() => stateMeta(item.value))
const canEditSpace = computed(() => auth.isAdmin)
const canWrite = computed(() => auth.canWriteLayer(map.layer))
const scope = useResourceScope(() => JSON.stringify([uid.value, map.layer]))
const lease = useEditLease(() => JSON.stringify([uid.value, map.layer]))
const historyScope = useResourceScope(() => JSON.stringify([uid.value, map.detailTab, map.layer]))
let editContext = null
let codeContext = null

const tabs = computed(() => {
  const t = [{ value: 'content', label: layerMeta.value.unit + '详情', icon: layerMeta.value.icon }]
  if (auth.isAdmin) t.push({ value: 'history', label: '变更历史', icon: 'history' })
  return t
})

/* ---- 历史审计（Admin） ---- */
const history = ref([])
const histStatus = ref('idle')
const histError = ref(null)
async function loadHistory() {
  if (!auth.isAdmin || !uid.value) return
  const current = historyScope.request()
  histStatus.value = 'loading'; histError.value = null; history.value = []
  try {
    const res = await api.auditLogs({ object_id: uid.value, page_size: 100 })
    if (!current()) return
    history.value = res.items
    histStatus.value = 'ready'
  } catch (e) { if (current()) { histError.value = e; histStatus.value = 'error' } }
}
watch(() => [uid.value, map.detailTab, collaboration.stamp([uid.value])], () => {
  if (map.detailTab === 'history') loadHistory()
}, { immediate: true })
watch(uid, () => { map.detailTab = 'content'; history.value = []; histStatus.value = 'idle' }, { flush: 'sync' })

const ACTION_LABEL = {
  create: '创建', update: '更新', delete: '删除', code_change: '编号变更',
  reopen: '重开', sign_off: '转签', login: '登录', logout: '登出', change_password: '改密',
}

/* ---- 管理员编辑铺位 ---- */
const editOpen = ref(false)
const form = ref({})
const saving = ref(false)
const formError = ref('')
const conflict = ref(null)
async function openEdit() {
  if (!canEditSpace.value || !item.value || saving.value) return
  const ctx = scope.capture({ uid: uid.value })
  const it = await lease.open(ctx, () => api.space(ctx.uid))
  if (!it || !ctx.current()) return
  editContext = ctx
  form.value = {
    business_format: it.business_format || '', name: it.name || '', brand_name: it.brand_name || '',
    tenant_name: it.tenant_name || '', primary_owner: it.primary_owner || '',
    area_m2: it.area_m2 != null ? String(it.area_m2) : '',
  }
  formError.value = ''; conflict.value = null; editOpen.value = true
}
async function doEdit() {
  const ctx = editContext
  if (!editOpen.value || !ctx?.current() || !canEditSpace.value || saving.value || !lease.canSubmit.value) return
  formError.value = ''; saving.value = true
  const body = { version: lease.latest.value.version }
  for (const k of ['business_format', 'name', 'brand_name', 'tenant_name', 'primary_owner']) {
    body[k] = form.value[k] || null
  }
  body.area_m2 = form.value.area_m2 === '' ? null : Number(form.value.area_m2)
  try {
    await lease.save(ctx, proof => api.patchSpace(ctx.uid, body, proof))
    if (ctx !== editContext || !ctx.current()) return
    ui.success('铺位已更新'); editOpen.value = false; await map.refresh()
  } catch (e) {
    if (ctx !== editContext || !ctx.current()) return
    if (e.code === 'VERSION_CONFLICT') { conflict.value = e.details; formError.value = '数据已被他人更新，请核对后重试' }
    else formError.value = e.message
  } finally { if (ctx === editContext && ctx.current()) saving.value = false }
}

/* ---- 编号变更（DOM-01） ---- */
const codeOpen = ref(false)
const codeForm = ref({ space_code: '', leasing_code: '', reason: '' })
const codeError = ref('')
const codeSaving = ref(false)
async function openCode() {
  if (!canEditSpace.value || !item.value || codeSaving.value) return
  const ctx = scope.capture({ uid: uid.value })
  const it = await lease.open(ctx, () => api.space(ctx.uid))
  if (!it || !ctx.current()) return
  codeContext = ctx
  codeForm.value = { space_code: it.space_code, leasing_code: it.leasing_code, reason: '' }
  codeError.value = ''; codeOpen.value = true
}
async function doCode() {
  const ctx = codeContext
  if (!codeOpen.value || !ctx?.current() || !canEditSpace.value || codeSaving.value || !lease.canSubmit.value) return
  codeError.value = ''
  if (!codeForm.value.reason.trim()) { codeError.value = '编号变更必须填写原因'; return }
  codeSaving.value = true
  try {
    await lease.save(ctx, proof => api.codeChange(ctx.uid, { version: lease.latest.value.version, ...codeForm.value }, proof))
    if (ctx !== codeContext || !ctx.current()) return
    ui.success('编号已变更'); codeOpen.value = false; await map.refresh()
  } catch (e) { if (ctx === codeContext && ctx.current()) codeError.value = e.message }
  finally { if (ctx === codeContext && ctx.current()) codeSaving.value = false }
}
watch(() => [uid.value, map.layer], () => {
  editOpen.value = false; codeOpen.value = false
  saving.value = false; codeSaving.value = false
  editContext = null; codeContext = null
}, { flush: 'sync' })
watch(() => editOpen.value || codeOpen.value, open => { if (!open) lease.cancel() }, { flush: 'sync' })
</script>

<template>
  <div class="detail">
    <LeaseNotice v-if="!editOpen && !codeOpen" :lease="lease" />
    <StatePlaceholder v-if="!item" state="empty" title="未选择铺位" />
    <template v-else>
      <div v-if="editingOwner" class="detail__readonly type-label-sm" role="status">
        {{ editingOwner.name || editingOwner.username }} owns editing across all four layers.
        New editors are read-only until ownership is released.
      </div>
      <!-- 头部 -->
      <div class="detail__header">
        <div class="detail__header-top">
          <MdIconButton v-if="ui.isMobile" icon="arrow_back" title="返回" @click="emit('close')" />
          <span class="detail__code">{{ item.space_code }}</span>
          <StateBadge :item="item" />
          <span class="detail__spacer" />
          <MdIconButton v-if="canEditSpace" icon="edit" :size="18" title="编辑铺位" :disabled="!!editingOwner" @click="openEdit" />
          <MdIconButton v-if="canEditSpace" icon="label" :size="18" title="编号变更" :disabled="!!editingOwner" @click="openCode" />
          <MdIconButton icon="location" :size="18" title="在地图中定位" @click="emit('locate', uid)" />
          <MdIconButton v-if="!ui.isMobile" icon="close" :size="18" title="关闭详情" @click="map.clearSelection()" />
        </div>
        <div class="detail__name type-title">{{ item.brand_name || item.name || item.leasing_code }}</div>
        <div class="detail__meta type-label-sm">
          <span v-if="item.business_format" class="detail__tag"><MdIcon name="category" :size="13" /> {{ item.business_format }}</span>
          <span v-if="item.area_m2 != null" class="detail__tag"><MdIcon name="area" :size="13" /> {{ fmtArea(item.area_m2) }}</span>
          <span class="detail__tag"><MdIcon name="layers" :size="13" /> {{ item.floor }}<template v-if="item.zone"> · {{ item.zone }}</template></span>
          <span v-if="item.primary_owner" class="detail__tag"><MdIcon name="person" :size="13" /> {{ item.primary_owner }}</span>
        </div>
      </div>

      <!-- 状态概览卡 -->
      <div :class="['detail__state', m.css]">
        <div class="detail__state-head">
          <MdIcon :name="m.icon" :size="20" />
          <span class="type-label-lg">{{ m.label }}</span>
          <span v-if="item.badge" class="detail__state-badge">{{ item.badge.text }}</span>
        </div>
        <div class="detail__state-grid type-label-sm">
          <span v-if="item.anchor">锚点 <b>{{ item.anchor.node_name }}</b></span>
          <span v-if="item.anchor">计划 <b>{{ fmtDate(item.anchor.planned_date) }}</b></span>
          <span v-if="item.overdue_days > 0" class="detail__overdue">逾期 <b>{{ item.overdue_days }} 天</b></span>
          <span v-else-if="item.anchor?.remaining_days != null">剩余 <b>{{ item.anchor.remaining_days }} 天</b></span>
          <span v-if="item.progress">进度 <b>{{ item.progress.done }}/{{ item.progress.total }}（{{ pct(item.progress.total ? item.progress.done / item.progress.total : 0) }}）</b></span>
        </div>
        <div v-if="item.critical_reasons?.length" class="detail__reasons">
          <div v-for="(r, i) in item.critical_reasons" :key="i" class="detail__reason type-label-sm">
            <MdIcon name="warning" :size="13" /> {{ criticalReasonText(r) }}
          </div>
        </div>
      </div>

      <!-- 内容 / 历史 tabs -->
      <MdTabs v-model="map.detailTab" :tabs="tabs" />

      <div class="detail__body">
        <!-- 动态内容 -->
        <template v-if="map.detailTab === 'content'">
          <div v-if="!canWrite && !auth.isViewer" class="detail__readonly type-label-sm">
            <MdIcon name="lock" :size="14" /> 您对该图层只读
          </div>
          <DualTrackTimeline v-if="mode === 'stage' || mode === 'sequential'" :uid="uid" :layer="map.layer" :item="item" />
          <ConditionsPanel v-else-if="mode === 'conditions'" :uid="uid" :item="item" />
          <PunchlistPanel v-else-if="mode === 'punchlist'" :uid="uid" :item="item" />
        </template>

        <!-- 历史审计 -->
        <template v-else>
          <StatePlaceholder v-if="histStatus === 'loading'" state="loading" compact />
          <StatePlaceholder v-else-if="histStatus === 'error'" state="error" compact :message="histError?.message" retry @retry="loadHistory" />
          <StatePlaceholder v-else-if="!history.length" state="empty" compact title="暂无变更记录" />
          <div v-else class="history">
            <div v-for="log in history" :key="log.id" class="history__item">
              <span class="history__dot" />
              <div class="history__content">
                <div class="history__head">
                  <span class="history__action type-label">{{ ACTION_LABEL[log.action] || log.action }}</span>
                  <span class="history__op type-label-sm">{{ log.operator }}</span>
                  <span class="history__time type-label-sm">{{ fmtDateTime(log.created_at) }}</span>
                </div>
                <div v-if="log.reason" class="history__reason type-label-sm">原因：{{ log.reason }}</div>
                <div v-if="log.after" class="history__diff type-label-sm">
                  <span v-for="(v, k) in log.after" :key="k" class="history__field">{{ k }}: {{ v ?? '—' }}</span>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>
    </template>

    <!-- 编辑铺位对话框 -->
    <MdDialog v-model="editOpen" title="编辑铺位属性" icon="store" :loading="saving" max-width="480px">
      <div class="edit-form">
        <LeaseNotice :lease="lease" />
        <MdSelect v-model="form.business_format" label="业态" :options="BUSINESS_FORMATS"
                  helper="变更业态/面积将重算标准条件（特定条件保留）" />
        <MdTextField v-model="form.name" label="铺位名称" leading-icon="label" />
        <MdTextField v-model="form.brand_name" label="品牌" leading-icon="store" />
        <MdTextField v-model="form.tenant_name" label="租户" leading-icon="business" />
        <MdTextField v-model="form.primary_owner" label="主责人" leading-icon="person" />
        <MdTextField v-model="form.area_m2" label="面积（㎡）" leading-icon="area" type="number" />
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
        <MdButton icon="save" :loading="saving" :disabled="!lease.canSubmit.value" @click="doEdit">保存</MdButton>
      </template>
    </MdDialog>

    <!-- 编号变更对话框 -->
    <MdDialog v-model="codeOpen" title="编号变更（DOM-01）" icon="label" :loading="codeSaving" max-width="460px">
      <div class="edit-form">
        <LeaseNotice :lease="lease" />
        <p class="type-label-sm" style="margin:0;color:var(--md-on-surface-variant);">
          SVG 元素 ID 永不变更；改号须审批原因并写审计。格式：空间 L1-SHOP-401a / 招商 L401a（拆铺后缀用小写，输成大写会在保存时自动折叠）。
        </p>
        <MdTextField v-model="codeForm.space_code" label="空间编码" leading-icon="label" />
        <MdTextField v-model="codeForm.leasing_code" label="招商编号" leading-icon="label" />
        <MdTextField v-model="codeForm.reason" label="变更原因（必填）" leading-icon="warning" multiline :rows="2"
                     :error="codeError && !codeForm.reason ? '编号变更须填原因' : ''" />
        <p v-if="codeError" class="type-body" style="color:var(--md-error);margin:0;">{{ codeError }}</p>
      </div>
      <template #actions>
        <MdButton variant="text" @click="codeOpen = false">取消</MdButton>
        <MdButton icon="save" :loading="codeSaving" :disabled="!lease.canSubmit.value" @click="doCode">确认变更</MdButton>
      </template>
    </MdDialog>
  </div>
</template>

<style scoped>
.detail { display: flex; flex-direction: column; height: 100%; min-height: 0; background: var(--md-surface); }
.detail__header { padding: 14px 16px 12px; border-bottom: 1px solid var(--md-outline-variant); display: flex; flex-direction: column; gap: 8px; }
.detail__header-top { display: flex; align-items: center; gap: 8px; }
.detail__code { font-family: var(--font-mono); font-size: 1.125rem; font-weight: 700; color: var(--md-on-surface); }
.detail__spacer { flex: 1; }
.detail__name { color: var(--md-on-surface); }
.detail__meta { display: flex; flex-wrap: wrap; gap: 6px; }
.detail__tag { display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: var(--shape-full); background: var(--md-surface-container); color: var(--md-on-surface-variant); }
.detail__state { margin: 12px 16px 0; padding: 12px 14px; border-radius: var(--shape-md); display: flex; flex-direction: column; gap: 8px; border: 1px solid var(--md-outline-variant); }
.detail__state.st-critical { background: var(--st-critical-fill); border-color: var(--st-critical); color: var(--st-critical); }
.detail__state.st-delayed { background: var(--st-delayed-fill); border-color: var(--st-delayed); color: var(--st-delayed); }
.detail__state.st-warning { background: var(--st-warning-fill); border-color: var(--st-warning); color: var(--st-warning-on); }
.detail__state.st-progress { background: var(--st-progress-fill); border-color: var(--st-progress); color: var(--st-progress); }
.detail__state.st-completed { background: var(--st-completed-fill); border-color: var(--st-completed); color: var(--st-completed); }
.detail__state.st-unconfigured, .detail__state.st-na { background: var(--md-surface-container); color: var(--md-on-surface-variant); }
.detail__state-head { display: flex; align-items: center; gap: 8px; }
.detail__state-badge { margin-left: auto; padding: 1px 8px; border-radius: var(--shape-full); background: rgb(0 0 0 / .12); font-family: var(--font-mono); font-size: .75rem; }
.detail__state-grid { display: flex; flex-wrap: wrap; gap: 4px 16px; }
.detail__state-grid b { font-weight: 700; }
.detail__overdue b { color: inherit; }
.detail__reasons { display: flex; flex-direction: column; gap: 3px; padding-top: 6px; border-top: 1px solid rgb(0 0 0 / .1); }
.detail__reason { display: flex; align-items: center; gap: 5px; font-weight: 600; }
.detail__body { flex: 1; min-height: 0; overflow-y: auto; padding: 14px 16px 24px; }
.detail__readonly { display: flex; align-items: center; gap: 6px; padding: 6px 10px; margin-bottom: 12px; border-radius: var(--shape-sm); background: var(--md-surface-container); color: var(--md-on-surface-variant); }
.history { display: flex; flex-direction: column; gap: 0; }
.history__item { display: flex; gap: 12px; padding-bottom: 16px; position: relative; }
.history__item::before { content: ''; position: absolute; left: 5px; top: 14px; bottom: 0; width: 2px; background: var(--md-outline-variant); }
.history__item:last-child::before { display: none; }
.history__dot { width: 12px; height: 12px; border-radius: var(--shape-full); background: var(--md-primary); flex-shrink: 0; margin-top: 3px; z-index: 1; }
.history__content { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.history__head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.history__action { padding: 1px 8px; border-radius: var(--shape-xs); background: var(--md-secondary-container); color: var(--md-on-secondary-container); }
.history__op { color: var(--md-on-surface); font-weight: 600; }
.history__time { margin-left: auto; color: var(--md-on-surface-variant); }
.history__reason { color: var(--md-on-surface-variant); font-style: italic; }
.history__diff { display: flex; flex-wrap: wrap; gap: 4px 10px; color: var(--md-on-surface-variant); }
.history__field { padding: 1px 6px; border-radius: var(--shape-xs); background: var(--md-surface-container); }
.edit-form { display: flex; flex-direction: column; gap: 16px; }
.conflict-box { padding: 10px 12px; border-radius: var(--shape-sm); background: var(--md-error-container); color: var(--md-on-error-container); }
</style>
