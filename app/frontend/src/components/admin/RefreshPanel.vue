<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { useRefreshStore } from '@/stores/refresh'
import { useUiStore } from '@/stores/ui'
import { FLOORS } from '@/utils/states'
import { GROUP_LABEL } from '@/utils/codes'
import MdButton from '@/components/md/MdButton.vue'
import MdIcon from '@/components/md/MdIcon.vue'
import MdSelect from '@/components/md/MdSelect.vue'
import CandidateMap from './CandidateMap.vue'
import ZoneWorkbench from './ZoneWorkbench.vue'

const store = useRefreshStore()
const auth = useAuthStore()
const ui = useUiStore()
const workbench = ref(null)
const fileInput = ref(null)
const file = ref(null)
const fileError = ref('')
const dragOver = ref(false)
const actionBusy = ref(false)
const listLoading = ref(false)
const floorChoice = ref(store.floor)
const attemptedRevision = ref(store.revision?.revision_id || '')
const busy = computed(() => actionBusy.value || listLoading.value || store.saving || store.status === 'loading')
const rowEdits = computed(() => !!workbench.value?.hasEdits)
const canSave = computed(() => store.isEditable && store.hasDirty && !rowEdits.value && !busy.value)
const canConfirm = computed(() => store.isEditable && !store.hasDirty && !rowEdits.value && !store.undecidedCount && !store.pendingSpaces.length && !busy.value)
const states = computed(() => Object.fromEntries(Object.entries(store.grouped).flatMap(([group, rows]) => rows.map(it => [it.zone_serial, group]))))
const STATUS = { uploaded: '待裁决', adjudicating: '裁决中', confirmed: '待发布', published: '已发布', superseded: '已替代', abandoned: '已放弃' }
const editable = (status) => ['uploaded', 'adjudicating'].includes(status)
const abandonable = (status) => ['uploaded', 'adjudicating', 'confirmed'].includes(status)
watch(() => store.floor, floor => { floorChoice.value = floor })

async function allowDiscard() {
  if (!store.hasDirty && !rowEdits.value) return true
  return ui.ask({ title: '尚有未保存裁决', message: '切换会丢弃暂存裁决与未暂存的行内输入。继续？', confirmText: '丢弃并继续', danger: true })
}
async function changeFloor(floor) {
  if (busy.value || floor === store.floor) { floorChoice.value = store.floor; return }
  actionBusy.value = true
  try {
    if (await allowDiscard()) {
      attemptedRevision.value = ''; file.value = null; fileError.value = ''
      await store.setFloor(floor)
    }
  } finally { floorChoice.value = store.floor; actionBusy.value = false }
}
async function reloadList() {
  if (busy.value) return
  listLoading.value = true; store.error = null
  try { await store.loadRevisions() } finally { listLoading.value = false }
}
async function openRevision(id) {
  if (busy.value) return false
  actionBusy.value = true
  try {
    if (!(await allowDiscard())) return false
    attemptedRevision.value = id
    await store.open(id)
    return store.status !== 'error'
  } finally { actionBusy.value = false }
}
function setFile(candidate) {
  if (busy.value || !candidate) return
  file.value = null; fileError.value = ''
  if (!candidate.name.toLowerCase().endsWith('.zip')) { fileError.value = '仅支持 .zip 刷新包，不上传源 DXF。'; return }
  if (candidate.size > 16 * 1024 * 1024) { fileError.value = '刷新包超过 16 MB 上限。'; return }
  file.value = candidate
}
function pickFile(event) {
  setFile(event.target.files?.[0])
  event.target.value = ''
}
function onDrop(event) { dragOver.value = false; setFile(event.dataTransfer?.files?.[0]) }
async function upload() {
  if (busy.value || !file.value) return
  actionBusy.value = true
  try {
    if (!(await allowDiscard())) return
    const rev = await store.upload(file.value)
    if (rev) { attemptedRevision.value = rev.revision_id; file.value = null }
  } finally { actionBusy.value = false }
}
async function abandonRevision(id) {
  if (busy.value) return
  if (store.revision?.revision_id !== id && !(await openRevision(id))) return
  actionBusy.value = true
  try { await store.abandon() } finally { actionBusy.value = false }
}
async function save() { if (canSave.value) await store.save() }
async function confirm() { if (canConfirm.value) await store.confirm() }
async function publish() {
  if (busy.value || store.status !== 'confirmed') return
  actionBusy.value = true
  try { await store.publish() } finally { actionBusy.value = false }
}

onMounted(async () => {
  listLoading.value = true
  try {
    if (!store.revision && !store.revisions.length && store.floor === 'L1') {
      const floor = FLOORS.includes(auth.defaultFloor) ? auth.defaultFloor : 'L1'
      if (floor !== store.floor) { await store.setFloor(floor); return }
    }
    await store.loadRevisions()
  } finally { listLoading.value = false }
})
</script>

<template>
  <section class="refresh" aria-label="底图刷新">
    <div class="refresh__toolbar">
      <MdSelect v-model="floorChoice" data-field="floor" label="刷新楼层" :options="FLOORS" :disabled="busy" dense @update:model-value="changeFloor" />
      <MdButton variant="text" icon="refresh" :disabled="busy" @click="reloadList">刷新列表</MdButton>
    </div>
    <div class="refresh__upload">
      <div :class="['dropzone', { 'is-over': dragOver, 'is-disabled': busy }]" role="button" :tabindex="busy ? -1 : 0" :aria-disabled="busy"
           aria-label="选择或拖拽 ZIP 刷新包" @dragover.prevent="dragOver = !busy" @dragleave="dragOver = false" @drop.prevent="onDrop"
           @click="!busy && fileInput?.click()" @keydown.enter.prevent="!busy && fileInput?.click()" @keydown.space.prevent="!busy && fileInput?.click()">
        <MdIcon name="cloud_upload" :size="32" />
        <span class="type-title">{{ file ? file.name : '点击或拖拽上传 .zip 刷新包' }}</span>
        <span class="type-label-sm">本机离线管线产物 · ≤16 MB · 不上传源 DXF</span>
      </div>
      <input ref="fileInput" type="file" accept=".zip" hidden :disabled="busy" @change="pickFile" />
      <p v-if="fileError" class="refresh__error type-label-sm" role="alert">{{ fileError }}</p>
      <MdButton data-act="upload" icon="cloud_upload" :disabled="busy || !file" @click="upload">上传刷新包</MdButton>
    </div>

    <div v-if="store.error" class="refresh__error" role="alert">
      <strong>{{ store.error.code || 'REQUEST_FAILED' }}</strong> · {{ store.error.message }}
      <p v-if="store.error.details?.missing?.length">未裁决：{{ store.error.details.missing.join('、') }}</p>
      <MdButton v-if="store.error.code === 'REFRESH_IN_PROGRESS' && store.error.details?.revision_id" data-act="open-inflight"
                variant="text" :disabled="busy" @click="openRevision(store.error.details.revision_id)">进入在飞包 {{ store.error.details.revision_id }}</MdButton>
    </div>

    <p v-if="listLoading" class="type-label-sm" role="status">正在加载刷新包…</p>
    <div v-else class="refresh__revisions" aria-label="本层刷新包">
      <p v-if="!store.revisions.length" class="refresh__muted type-label-sm">本层暂无刷新包。</p>
      <article v-for="rev in store.revisions" :key="rev.revision_id" :data-rev="rev.revision_id" class="refresh__revision">
        <div class="refresh__revision-info">
          <strong class="type-label">{{ rev.revision_id }}</strong>
          <span class="refresh__status type-label-sm" :data-status="rev.status">{{ STATUS[rev.status] || rev.status }}{{ rev.is_current ? ' · 当前生效版' : '' }}</span>
          <span class="refresh__muted type-label-sm">已判 {{ store.revision?.revision_id === rev.revision_id ? store.adjudicatedOnServer : (rev.decided_count ?? 0) }} / {{ rev.zone_count }}</span>
        </div>
        <div class="refresh__actions">
          <MdButton v-if="editable(rev.status)" data-act="open" variant="tonal" small :disabled="busy" @click="openRevision(rev.revision_id)">进入裁决</MdButton>
          <MdButton v-else-if="rev.status !== 'abandoned'" data-act="inspect" variant="text" small :disabled="busy" @click="openRevision(rev.revision_id)">{{ rev.status === 'confirmed' ? '继续发布' : '查看' }}</MdButton>
          <MdButton v-if="abandonable(rev.status)" data-act="abandon" variant="text" danger small :disabled="busy" @click="abandonRevision(rev.revision_id)">放弃</MdButton>
        </div>
      </article>
    </div>

    <div v-if="store.status === 'error'" class="refresh__load-error" role="status">
      <p>裁决数据加载失败，请重试。</p>
      <MdButton data-act="retry-open" variant="outlined" :disabled="busy || !attemptedRevision" @click="openRevision(attemptedRevision)">重试加载</MdButton>
    </div>
    <p v-else-if="store.status === 'loading'" role="status">正在加载裁决数据…</p>
    <template v-else-if="store.revision">
      <header class="refresh__summary">
        <h3 class="type-title">{{ store.floor }} · {{ store.revision.revision_id }} · {{ STATUS[store.status] || store.status }}</h3>
        <p class="refresh__muted type-label-sm">来源：{{ store.provenance.source_dxf || '—' }} · 编号规则：{{ store.provenance.code_rule || '—' }} · 制包：{{ store.provenance.packaged_by || '—' }}</p>
        <p class="type-label-sm">已保存 {{ store.adjudicatedOnServer }} / {{ store.zoneCount }} · 待裁决 {{ store.undecidedCount }} · 暂存 {{ Object.keys(store.dirty).length }}</p>
      </header>
      <div class="refresh__workbench">
        <div class="refresh__map">
          <CandidateMap :svg="store.svg" :states="states" :picked="store.picked" @pick="store.select" />
          <div class="refresh__legend type-label-sm">
            <span v-for="(label, group) in GROUP_LABEL" :key="group" :data-group="group">{{ label }}</span>
          </div>
        </div>
        <div class="refresh__queue"><ZoneWorkbench ref="workbench" :key="store.revision.revision_id" /></div>
      </div>
      <footer class="refresh__footer">
        <p class="refresh__muted type-label-sm">{{ rowEdits ? '请先暂存或取消行内编辑。' : store.hasDirty ? '请先保存暂存裁决，再确认。' : store.pendingSpaces.length ? '请先处理库中有、图上无的铺位。' : '确认后不可修改裁决；发布后工作台立即换图。' }}</p>
        <div class="refresh__actions">
          <MdButton data-act="save" variant="tonal" icon="save" :disabled="!canSave" @click="save">保存裁决</MdButton>
          <MdButton data-act="confirm" variant="outlined" :disabled="!canConfirm" @click="confirm">确认</MdButton>
          <MdButton data-act="publish" :disabled="busy || store.status !== 'confirmed'" @click="publish">发布</MdButton>
        </div>
      </footer>
    </template>
  </section>
</template>

<style scoped>
.refresh { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.refresh p, .refresh h3 { margin: 0; }
.refresh__toolbar { display: flex; align-items: center; gap: 12px; }
.refresh__toolbar > :first-child { max-width: 200px; }
.refresh__upload { display: flex; flex-direction: column; align-items: flex-start; gap: 12px; }
.dropzone { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 24px; width: 100%; box-sizing: border-box; border: 2px dashed var(--md-outline); border-radius: var(--shape-md); color: var(--md-on-surface-variant); text-align: center; cursor: pointer; overflow-wrap: anywhere; }
.dropzone:hover, .dropzone.is-over { border-color: var(--md-primary); background: var(--md-primary-container); color: var(--md-on-primary-container); }
.dropzone.is-disabled { opacity: .6; cursor: default; }
.refresh__revisions { display: flex; flex-direction: column; gap: 8px; }
.refresh__revision { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px; border: 1px solid var(--md-outline-variant); border-radius: var(--shape-md); background: var(--md-surface); }
.refresh__revision-info, .refresh__actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.refresh__revision-info { min-width: 0; overflow-wrap: anywhere; }
.refresh__status { padding: 3px 8px; background: var(--md-secondary-container); color: var(--md-on-secondary-container); border-radius: var(--shape-full); }
.refresh__status[data-status="published"] { background: var(--st-completed-fill); color: var(--st-completed); }
.refresh__muted { color: var(--md-on-surface-variant); }
.refresh__error { padding: 12px; border-radius: var(--shape-sm); background: var(--md-error-container); color: var(--md-on-error-container); overflow-wrap: anywhere; }
.refresh__summary { display: flex; flex-direction: column; gap: 6px; }
.refresh__workbench { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 16px; }
.refresh__map { display: flex; flex-direction: column; gap: 10px; min-width: 0; max-height: 70vh; position: sticky; top: 12px; }
.refresh__map > :first-child { flex: 1; }
.refresh__queue { min-width: 0; max-height: 70vh; overflow-y: auto; padding: 2px; }
.refresh__legend { display: flex; flex-wrap: wrap; gap: 8px; color: var(--md-on-surface-variant); }
.refresh__legend span { display: inline-flex; align-items: center; gap: 4px; }
.refresh__legend span::before { content: ''; width: 10px; height: 10px; border: 1px solid var(--md-outline); border-radius: var(--shape-xs); background: var(--st-unconfigured); }
.refresh__legend [data-group="unique"]::before { background: var(--st-completed-fill); }
.refresh__legend [data-group="multi"]::before, .refresh__legend [data-group="outside"]::before { background: var(--st-warning-fill); }
.refresh__footer { display: flex; flex-direction: column; gap: 12px; padding: 16px; background: var(--md-surface-container-low); border-radius: var(--shape-md); }
.refresh__footer .refresh__actions { justify-content: flex-end; }
@media (max-width: 900px) {
  .refresh__workbench { grid-template-columns: 1fr; }
  .refresh__map { position: static; height: 380px; }
  .refresh__queue { max-height: none; }
  .refresh__revision { align-items: flex-start; flex-direction: column; }
}
</style>
