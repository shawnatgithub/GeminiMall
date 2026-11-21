<script setup>
/* 工程条件清单（FR-11 / §5.8）：标准值/实测值/就绪态/计划日；推荐值未签徽标（value_source=recommended）。
   巡场仅 actual_value/ready_at/remark；管理员追加特定条件（planned_date 必填）+ 标准值/必要性。
   status 由后端算子自动联动（实测 ≥ 标准 / 枚举等级 / 布尔到位）。 */
import { ref, computed, watch } from 'vue'
import { api } from '@/api/client'
import { useResourceScope } from '@/composables/useResourceScope'
import { useEditLease } from '@/composables/useEditLease'
import LeaseNotice from './LeaseNotice.vue'
import { useAuthStore } from '@/stores/auth'
import { useMapStore } from '@/stores/map'
import { useCollaborationStore } from '@/stores/collaboration'
import { useUiStore } from '@/stores/ui'
import { fmtDate, fmtArea } from '@/utils/format'
import MdIcon from '@/components/md/MdIcon.vue'
import MdIconButton from '@/components/md/MdIconButton.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdDialog from '@/components/md/MdDialog.vue'
import MdTextField from '@/components/md/MdTextField.vue'
import MdSelect from '@/components/md/MdSelect.vue'
import MdSwitch from '@/components/md/MdSwitch.vue'
import StatePlaceholder from './StatePlaceholder.vue'

const props = defineProps({ uid: String, item: Object })
const auth = useAuthStore()
const map = useMapStore()
const collaboration = useCollaborationStore()
const ui = useUiStore()
const scope = useResourceScope(() => props.uid)
const lease = useEditLease(() => props.uid)
let editContext = null
let addContext = null

const conds = ref([])
const meta = ref({ business_format: null, area_m2: null })
const status = ref('loading')
const error = ref(null)
const canEdit = computed(() => auth.canWriteLayer('conditions'))
const isPatrol = computed(() => auth.isPatrol)
const canManage = computed(() => canEdit.value && (auth.isAdmin || auth.isBiz))

async function load() {
  const current = scope.request()
  status.value = 'loading'; error.value = null; conds.value = []
  meta.value = { business_format: null, area_m2: null }
  try {
    const res = await api.conditions(props.uid)
    if (!current()) return
    meta.value = { business_format: res.business_format, area_m2: res.area_m2 }
    conds.value = res.conditions
    status.value = 'ready'
  } catch (e) { if (current()) { error.value = e; status.value = 'error' } }
}
watch(() => [props.uid, collaboration.stamp([props.uid])], load, { immediate: true })

const readyCount = computed(() => conds.value.filter((c) => c.status === '就绪').length)
const requiredCount = computed(() => conds.value.filter((c) => c.required).length)
const recommendedCount = computed(() => conds.value.filter((c) => c.value_source === 'recommended').length)

/* ---- 编辑对话框 ---- */
const editOpen = ref(false)
const editing = ref(null)
const form = ref({})
const saving = ref(false)
const formError = ref('')
const conflict = ref(null)

async function openEdit(c) {
  if (!canEdit.value || saving.value) return
  const ctx = scope.capture({ uid: props.uid, key: c.condition_key })
  c = await lease.open(ctx, async () => (await api.conditions(ctx.uid)).conditions.find(row => row.condition_key === ctx.key && row.is_applicable !== false))
  if (!c || !ctx.current()) return
  editContext = ctx
  editing.value = { ...c }
  form.value = {
    actual_value: c.actual_value ?? '', ready_at: c.ready_at || '',
    remark: c.remark || '', planned_date: c.planned_date || '',
    standard_value: c.standard_value ?? '', required: !!c.required,
  }
  formError.value = ''; conflict.value = null; editOpen.value = true
}

/* 实测值输入控件随 value_type 切换 */
const BOOL_OPTIONS = [{ value: 'true', label: '是 / 到位' }, { value: 'false', label: '否 / 未到位' }]
function enumOptions(c) { return (c.options || []).map((o) => ({ value: o, label: o })) }

async function save() {
  const ctx = editContext
  if (!editOpen.value || !ctx?.current() || !canEdit.value || saving.value || !lease.canSubmit.value) return
  formError.value = ''
  saving.value = true
  const body = { version: lease.latest.value.version }
  if (isPatrol.value) {
    body.actual_value = form.value.actual_value === '' ? null : String(form.value.actual_value)
    body.ready_at = form.value.ready_at || null
    body.remark = form.value.remark
  } else {
    Object.assign(body, {
      actual_value: form.value.actual_value === '' ? null : String(form.value.actual_value),
      ready_at: form.value.ready_at || null, remark: form.value.remark,
      planned_date: form.value.planned_date || null,
      standard_value: form.value.standard_value === '' ? null : String(form.value.standard_value),
      required: form.value.required,
    })
  }
  try {
    await lease.save(ctx, proof => api.patchCondition(ctx.uid, ctx.key, body, proof))
    if (ctx !== editContext || !ctx.current()) return
    ui.success('条件已更新')
    editOpen.value = false
    await load(); await map.refresh()
  } catch (e) {
    if (ctx !== editContext || !ctx.current()) return
    if (e.code === 'VERSION_CONFLICT') { conflict.value = e.details; formError.value = '数据已被他人更新，请核对最新值后重试' }
    else formError.value = e.message
  } finally { if (ctx === editContext && ctx.current()) saving.value = false }
}

/* ---- 追加特定条件（管理员） ---- */
const addOpen = ref(false)
const catalog = ref([])
const addForm = ref({ condition_key: '', planned_date: '', required: true, standard_value: '', remark: '' })
const addError = ref('')
async function openAdd() {
  if (!canManage.value) return
  const ctx = scope.capture({ uid: props.uid })
  try {
    const res = await lease.open(ctx, async () => {
      const [catalog, current] = await Promise.all([api.conditionCatalog(), api.conditions(ctx.uid)])
      const existing = new Set(current.conditions.map(c => c.condition_key))
      return { catalog: catalog.catalog.filter(c => !existing.has(c.condition_key)) }
    })
    if (!res || !ctx.current()) return
    addContext = ctx
    catalog.value = res.catalog
    addForm.value = { condition_key: '', planned_date: '', required: true, standard_value: '', remark: '' }
    addError.value = ''; addOpen.value = true
  } catch (e) { if (ctx === addContext && ctx.current()) ui.error(e.message) }
}
const addCat = computed(() => catalog.value.find((c) => c.condition_key === addForm.value.condition_key))
async function doAdd() {
  const ctx = addContext
  if (!addOpen.value || !ctx?.current() || !canManage.value || !lease.canSubmit.value) return
  addError.value = ''
  if (!addForm.value.condition_key) { addError.value = '请选择条件'; return }
  if (!addForm.value.planned_date) { addError.value = '特定条件计划日期必填'; return }
  try {
    await lease.save(ctx, proof => api.createCondition(ctx.uid, {
      condition_key: addForm.value.condition_key, planned_date: addForm.value.planned_date,
      required: addForm.value.required,
      standard_value: addForm.value.standard_value === '' ? null : addForm.value.standard_value,
      remark: addForm.value.remark || null,
    }, proof))
    if (ctx !== addContext || !ctx.current()) return
    ui.success('特定条件已追加'); addOpen.value = false; await load(); await map.refresh()
  } catch (e) { if (ctx === addContext && ctx.current()) addError.value = e.message }
}
watch(() => props.uid, () => {
  editOpen.value = false; addOpen.value = false; saving.value = false
  editContext = null; addContext = null
}, { flush: 'sync' })

watch(() => editOpen.value || addOpen.value, open => { if (!open) lease.cancel() }, { flush: 'sync' })
function statusIcon(c) { return c.status === '就绪' ? 'check_circle' : 'schedule' }
function fmtVal(c, v) {
  if (v == null || v === '') return '—'
  if (c.value_type === 'bool') return ['true', '1', '是', 'yes', 'y', '到位', '需'].includes(String(v).toLowerCase()) ? '是' : '否'
  return `${v}${c.unit ? ' ' + c.unit : ''}`
}
</script>

<template>
  <div class="cond-wrap">
    <LeaseNotice v-if="!editOpen && !addOpen" :lease="lease" />
    <!-- 概览 -->
    <div class="cond-summary">
      <div class="cond-summary__metric">
        <span class="cond-summary__num">{{ readyCount }}<small>/{{ conds.length }}</small></span>
        <span class="type-label-sm">就绪条件</span>
      </div>
      <div class="cond-summary__bar">
        <div class="cond-summary__fill" :style="{ width: (conds.length ? readyCount / conds.length * 100 : 0) + '%' }" />
      </div>
      <div class="cond-summary__tags type-label-sm">
        <span class="cond-tag"><MdIcon name="verified" :size="13" /> 必需 {{ requiredCount }}</span>
        <span v-if="recommendedCount" class="cond-tag cond-tag--rec"><MdIcon name="gavel" :size="13" /> 推荐未签 {{ recommendedCount }}</span>
        <span v-if="meta.business_format" class="cond-tag"><MdIcon name="category" :size="13" /> {{ meta.business_format }}</span>
        <span v-if="meta.area_m2 != null" class="cond-tag"><MdIcon name="area" :size="13" /> {{ fmtArea(meta.area_m2) }}</span>
      </div>
    </div>

    <div class="cond-head">
      <span class="type-label" style="color:var(--md-on-surface-variant);">条件清单（{{ conds.length }}）</span>
      <MdButton v-if="canManage" variant="text" small icon="add" :disabled="!!collaboration.owner(uid)" @click="openAdd">追加特定条件</MdButton>
    </div>

    <StatePlaceholder v-if="status === 'loading'" state="loading" compact />
    <StatePlaceholder v-else-if="status === 'error'" state="error" compact :message="error?.message" retry @retry="load" />
    <StatePlaceholder v-else-if="!conds.length" state="empty" compact title="暂无工程条件"
                      message="绑定业态与面积后自动生成标准条件" />

    <div v-else class="cond-list">
      <div v-for="c in conds" :key="c.condition_key"
           :class="['cond-item', { 'is-ready': c.status === '就绪', 'is-na': c.is_applicable === false }]">
        <span :class="['cond-item__status', c.status === '就绪' ? 'is-ready' : 'is-pending']">
          <MdIcon :name="statusIcon(c)" :size="18" />
        </span>
        <div class="cond-item__body">
          <div class="cond-item__name">
            <span class="type-label-lg">{{ c.condition_name }}</span>
            <span v-if="c.required" class="cond-req type-label-sm">必需</span>
            <span v-if="c.value_source === 'recommended'" class="cond-rec type-label-sm" title="推荐值未签字，签字前不计入必需">
              <MdIcon name="gavel" :size="12" /> 推荐值未签
            </span>
            <span v-if="c.source === 'custom'" class="cond-custom type-label-sm">特定</span>
          </div>
          <div class="cond-item__values type-label-sm">
            <span class="cond-val">标准 <b>{{ fmtVal(c, c.standard_value) }}</b></span>
            <span class="cond-val cond-val--actual">实测 <b>{{ fmtVal(c, c.actual_value) }}</b></span>
            <span class="cond-val">计划 <b>{{ fmtDate(c.planned_date) }}</b></span>
            <span v-if="c.ready_at" class="cond-val">就绪 <b>{{ fmtDate(c.ready_at) }}</b></span>
          </div>
          <div v-if="c.remark" class="cond-item__remark type-label-sm">{{ c.remark }}</div>
        </div>
        <MdIconButton v-if="canEdit && c.is_applicable !== false" icon="edit" :size="18" title="更新实测" :disabled="!!collaboration.owner(uid)" @click="openEdit(c)" />
      </div>
    </div>

    <!-- 编辑对话框 -->
    <MdDialog v-model="editOpen" :title="`更新 · ${editing?.condition_name || ''}`" icon="build" :loading="saving" max-width="480px">
      <div class="edit-form">
        <LeaseNotice :lease="lease" />
        <div class="cond-std type-label-sm">
          标准值：<b>{{ fmtVal(editing, editing?.standard_value) }}</b>
          <span v-if="editing?.operator" class="cond-op">（{{ editing.operator === 'ENUM_OR_BOOL' ? '等级不低于 / 到位' : '实测 ≥ 标准' }}）</span>
        </div>
        <!-- 实测值：按类型切换控件 -->
        <MdSelect v-if="editing?.value_type === 'enum'" v-model="form.actual_value" label="实测值"
                  :options="enumOptions(editing)" />
        <MdSelect v-else-if="editing?.value_type === 'bool'" v-model="form.actual_value" label="是否到位"
                  :options="BOOL_OPTIONS" />
        <MdTextField v-else v-model="form.actual_value" :label="`实测值${editing?.unit ? '（' + editing.unit + '）' : ''}`"
                     leading-icon="tune" :helper="editing?.value_type === 'formula' ? '公式折算标准，填实测数值' : ''" />
        <MdTextField v-model="form.ready_at" type="date" label="就绪日期" leading-icon="calendar" />
        <template v-if="!isPatrol">
          <MdTextField v-model="form.standard_value" label="标准值（管理员）" leading-icon="verified" />
          <MdTextField v-model="form.planned_date" type="date" label="计划日期" leading-icon="calendar" />
          <MdSwitch v-model="form.required" label="必需条件（计入达标判定）" />
        </template>
        <MdTextField v-model="form.remark" label="备注" leading-icon="notebook" multiline :rows="2" />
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

    <!-- 追加特定条件对话框 -->
    <MdDialog v-model="addOpen" title="追加特定条件" icon="add" max-width="460px">
      <div class="edit-form">
        <LeaseNotice :lease="lease" />
        <MdSelect v-model="addForm.condition_key" label="条件（目录内）"
                  :options="catalog.map((c) => ({ value: c.condition_key, label: c.condition_name }))" />
        <div v-if="addCat" class="cond-std type-label-sm">
          类型：{{ addCat.value_type }} · 算子：{{ addCat.operator }}{{ addCat.unit ? ' · 单位 ' + addCat.unit : '' }}
        </div>
        <MdTextField v-model="addForm.planned_date" type="date" label="计划日期（必填）" leading-icon="calendar"
                     :error="addError && !addForm.planned_date ? '特定条件计划日期必填' : ''" />
        <MdTextField v-model="addForm.standard_value" label="标准值" leading-icon="verified" />
        <MdSwitch v-model="addForm.required" label="必需条件" />
        <MdTextField v-model="addForm.remark" label="备注" leading-icon="notebook" multiline :rows="2" />
        <p v-if="addError" class="type-body" style="color:var(--md-error);margin:0;">{{ addError }}</p>
      </div>
      <template #actions>
        <MdButton variant="text" @click="addOpen = false">取消</MdButton>
        <MdButton icon="add" :disabled="!lease.canSubmit.value" @click="doAdd">追加</MdButton>
      </template>
    </MdDialog>
  </div>
</template>

<style scoped>
.cond-wrap { display: flex; flex-direction: column; gap: 12px; }
.cond-summary { padding: 14px; border-radius: var(--shape-md); background: var(--md-surface-container-low); display: flex; flex-direction: column; gap: 10px; }
.cond-summary__metric { display: flex; align-items: baseline; gap: 8px; }
.cond-summary__num { font-size: 1.75rem; font-weight: 700; color: var(--md-on-surface); font-variant-numeric: tabular-nums; }
.cond-summary__num small { font-size: 1rem; font-weight: 500; color: var(--md-on-surface-variant); }
.cond-summary__metric .type-label-sm { color: var(--md-on-surface-variant); }
.cond-summary__bar { height: 8px; border-radius: var(--shape-full); background: var(--md-surface-container-highest); overflow: hidden; }
.cond-summary__fill { height: 100%; border-radius: var(--shape-full); background: var(--st-completed); transition: width var(--motion-medium) var(--motion-easing); }
.cond-summary__tags { display: flex; flex-wrap: wrap; gap: 6px; }
.cond-tag { display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: var(--shape-full); background: var(--md-surface-container-high); color: var(--md-on-surface-variant); }
.cond-tag--rec { background: var(--md-tertiary-container); color: var(--md-on-tertiary-container); }
.cond-head { display: flex; align-items: center; justify-content: space-between; }
.cond-list { display: flex; flex-direction: column; gap: 8px; }
.cond-item { display: flex; align-items: flex-start; gap: 10px; padding: 12px; border-radius: var(--shape-md); background: var(--md-surface-container-low); border: 1px solid var(--md-outline-variant); }
.cond-item.is-na { opacity: .55; }
.cond-item__status { display: flex; align-items: center; justify-content: center; width: 32px; height: 32px; border-radius: var(--shape-full); flex-shrink: 0; }
.cond-item__status.is-ready { background: var(--st-completed-fill); color: var(--st-completed); }
.cond-item__status.is-pending { background: var(--st-warning-fill); color: var(--st-warning); }
.cond-item__body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 5px; }
.cond-item__name { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.cond-req { padding: 1px 6px; border-radius: var(--shape-xs); background: var(--md-primary-container); color: var(--md-on-primary-container); }
.cond-rec { display: inline-flex; align-items: center; gap: 2px; padding: 1px 6px; border-radius: var(--shape-xs); background: var(--md-tertiary-container); color: var(--md-on-tertiary-container); }
.cond-custom { padding: 1px 6px; border-radius: var(--shape-xs); border: 1px dashed var(--md-outline); color: var(--md-on-surface-variant); }
.cond-item__values { display: flex; flex-wrap: wrap; gap: 4px 14px; color: var(--md-on-surface-variant); }
.cond-val b { color: var(--md-on-surface); font-weight: 600; }
.cond-val--actual b { color: var(--md-primary); }
.cond-item__remark { color: var(--md-on-surface-variant); font-style: italic; }
.edit-form { display: flex; flex-direction: column; gap: 16px; }
.cond-std { padding: 8px 12px; border-radius: var(--shape-sm); background: var(--md-surface-container); color: var(--md-on-surface-variant); }
.cond-std b { color: var(--md-on-surface); }
.cond-op { opacity: .8; }
.conflict-box { padding: 10px 12px; border-radius: var(--shape-sm); background: var(--md-error-container); color: var(--md-on-error-container); }
</style>
