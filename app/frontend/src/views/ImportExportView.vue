<script setup>
/* 导入导出（§8 / API-04~06）：两阶段导入（预检→确认异步→轮询→错误日志）、幂等、批次历史+回滚、导出。
   预检 dry-run 不落库；确认后台执行；同 file_hash+idempotency_key 幂等回放。 */
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { uid as genUid, fmtDateTime } from '@/utils/format'
import AppHeader from '@/components/AppHeader.vue'
import MdIcon from '@/components/md/MdIcon.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdTabs from '@/components/md/MdTabs.vue'
import MdTextField from '@/components/md/MdTextField.vue'
import MdProgress from '@/components/md/MdProgress.vue'
import MdDialog from '@/components/md/MdDialog.vue'
import StatePlaceholder from '@/components/workspace/StatePlaceholder.vue'

const auth = useAuthStore()
const ui = useUiStore()
const tab = ref('import')
const tabs = [
  { value: 'import', label: '导入', icon: 'upload' },
  { value: 'batches', label: '批次历史', icon: 'history' },
  { value: 'export', label: '导出', icon: 'download' },
]

/* ================= 导入 ================= */
const file = ref(null)
const dragOver = ref(false)
const idemKey = ref('')
const fileInput = ref(null)
const prechecking = ref(false)
const batch = ref(null)          // 预检/任务批次
const diffs = ref([])
const confirming = ref(false)
const pollTimer = ref(null)
const importError = ref('')
let importGeneration = 0, pollGeneration = 0
const pending = status => ['queued', 'running'].includes(status)

const step = computed(() => {
  if (!batch.value) return 1
  if (batch.value.status === 'prechecked') return 2
  if (pending(batch.value.status)) return 3
  return 4
})
const STATUS_META = {
  prechecked: { label: '已预检', icon: 'assignment', cls: 'is-info' },
  queued: { label: 'Queued', icon: 'progress', cls: 'is-progress' },
  running: { label: '执行中', icon: 'progress', cls: 'is-progress' },
  interrupted: { label: 'Interrupted', icon: 'error', cls: 'is-failed' },
  done: { label: '已完成', icon: 'check_circle', cls: 'is-done' },
  failed: { label: '失败', icon: 'error', cls: 'is-failed' },
  rolled_back: { label: '已回滚', icon: 'restart', cls: 'is-rolled' },
}
function statusMeta(s) { return STATUS_META[s] || { label: s, icon: 'help', cls: '' } }

function pickFile(e) {
  const f = e.target.files?.[0]
  if (f) setFile(f)
}
function setFile(f) {
  if (!f.name.toLowerCase().endsWith('.xlsx')) { ui.error('仅支持 .xlsx 文件'); return }
  if (f.size > 10 * 1024 * 1024) { ui.error('文件超过 10MB 上限'); return }
  importGeneration++; stopPoll()
  file.value = f
  prechecking.value = false; confirming.value = false
  errors.value = []; errTotal.value = 0; errPage.value = 1
  batch.value = null; diffs.value = []; importError.value = ''
  if (!idemKey.value) idemKey.value = genUid()
}
function onDrop(e) {
  dragOver.value = false
  const f = e.dataTransfer.files?.[0]
  if (f) setFile(f)
}
async function doPrecheck() {
  if (!file.value) return
  const generation = ++importGeneration
  prechecking.value = true; importError.value = ''
  try {
    const res = await api.precheck(file.value, idemKey.value || undefined)
    if (generation !== importGeneration) return
    batch.value = res
    diffs.value = res.diffs || []
    if (res.idempotent_replay) ui.snack('幂等回放：该文件已预检过，直接复用批次', { type: 'info' })
    if (pending(res.status)) startPoll()
    if (res.error_count) await loadErrors()
  } catch (e) { if (generation === importGeneration) importError.value = e.message }
  finally { if (generation === importGeneration) prechecking.value = false }
}
async function doConfirm() {
  if (!batch.value || confirming.value) return
  const generation = importGeneration, id = batch.value.batch_id
  confirming.value = true; importError.value = ''
  try {
    const res = await api.confirmImport(id)
    if (generation !== importGeneration || batch.value?.batch_id !== id) return
    batch.value = { ...batch.value, ...res }
    if (pending(res.status)) startPoll()
    else if (res.error_count) await loadErrors()
  } catch (e) { if (generation === importGeneration) importError.value = e.message }
  finally { if (generation === importGeneration) confirming.value = false }
}
function startPoll() {
  stopPoll()
  const id = batch.value?.batch_id, generation = pollGeneration
  let reading = false
  pollTimer.value = setInterval(async () => {
    if (reading || !id) return
    reading = true
    try {
      const res = await api.importTask(id)
      if (generation !== pollGeneration || batch.value?.batch_id !== id) return
      batch.value = { ...batch.value, ...res }
      if (!pending(res.status)) {
        stopPoll()
        loadErrors()
        if (res.status === 'done') ui.success('导入完成')
        else ui.error('Import stopped. Review the errors and run a new precheck before retrying.')
      }
    } catch { /* 轮询容错 */ }
    finally { reading = false }
  }, 1500)
}
function stopPoll() { pollGeneration++; if (pollTimer.value) { clearInterval(pollTimer.value); pollTimer.value = null } }
function resetImport() {
  importGeneration++; stopPoll()
  file.value = null; batch.value = null; diffs.value = []; importError.value = ''; idemKey.value = ''
  prechecking.value = false; confirming.value = false
  errors.value = []; errTotal.value = 0; errPage.value = 1
}

/* 错误日志 */
const errors = ref([])
const errTotal = ref(0)
const errPage = ref(1)
const errLoading = ref(false)
async function loadErrors() {
  if (!batch.value) return
  const id = batch.value.batch_id, generation = importGeneration, page = errPage.value
  errLoading.value = true
  try {
    const res = await api.importErrors(id, { page, page_size: 50 })
    if (generation !== importGeneration || batch.value?.batch_id !== id || page !== errPage.value) return
    errors.value = res.items; errTotal.value = res.total
  } catch { /* 忽略 */ } finally { if (generation === importGeneration) errLoading.value = false }
}
const errPages = computed(() => Math.max(1, Math.ceil(errTotal.value / 50)))

/* ================= 批次历史 ================= */
const batches = ref([])
const batchTotal = ref(0)
const batchPage = ref(1)
const batchLoading = ref(false)
const batchError = ref(null)
async function loadBatches() {
  batchLoading.value = true; batchError.value = null
  try {
    const res = await api.importBatches({ page: batchPage.value, page_size: 20 })
    batches.value = res.items; batchTotal.value = res.total
  } catch (e) { batchError.value = e } finally { batchLoading.value = false }
}
const batchPages = computed(() => Math.max(1, Math.ceil(batchTotal.value / 20)))

const rollbackOpen = ref(false)
const rollbackTarget = ref(null)
const rollbackReason = ref('')
const rollbackSaving = ref(false)
function openRollback(b) { rollbackTarget.value = b; rollbackReason.value = ''; rollbackOpen.value = true }
async function doRollback() {
  rollbackSaving.value = true
  try {
    const res = await api.rollbackBatch(rollbackTarget.value.batch_id, rollbackReason.value || undefined)
    ui.success(`已回滚，还原 ${res.restored} 条记录`)
    rollbackOpen.value = false
    await loadBatches()
  } catch (e) { ui.error(e.message) } finally { rollbackSaving.value = false }
}

/* ================= 导出 ================= */
const exporting = ref(false)
async function doExport() {
  exporting.value = true
  try {
    const name = await api.exportExcel()
    ui.success(`已导出：${name}`)
  } catch (e) { ui.error(e.message) } finally { exporting.value = false }
}

watch(tab, (t) => { if (t === 'batches') loadBatches() })
onMounted(() => { loadBatches() })
onBeforeUnmount(() => { importGeneration++; stopPoll() })
</script>

<template>
  <div class="page">
    <AppHeader />
    <div class="page__scroll">
      <div class="page__container">
        <div class="page__head">
          <div>
            <h1 class="type-headline page__title">导入 / 导出</h1>
            <p class="type-body page__sub">Excel 两阶段导入（预检 → 确认）· 批次审计与回滚 · 按角色可见性导出</p>
          </div>
        </div>

        <MdTabs v-model="tab" :tabs="tabs" />

        <!-- ============ 导入 ============ -->
        <div v-if="tab === 'import'" class="section anim-fade">
          <!-- 步骤指示 -->
          <div class="steps">
            <div v-for="(s, i) in ['上传预检', '核对确认', '异步执行', '完成']" :key="i"
                 :class="['step', { 'is-active': step === i + 1, 'is-done': step > i + 1 }]">
              <span class="step__num"><MdIcon v-if="step > i + 1" name="check" :size="16" /><template v-else>{{ i + 1 }}</template></span>
              <span class="step__label type-label">{{ s }}</span>
            </div>
          </div>

          <!-- 上传区 -->
          <div v-if="!batch" class="upload-card">
            <div :class="['dropzone', { 'is-over': dragOver }]"
                 @dragover.prevent="dragOver = true" @dragleave="dragOver = false" @drop.prevent="onDrop"
                 @click="fileInput?.click()">
              <MdIcon name="cloud_upload" :size="48" />
              <p class="type-title">{{ file ? file.name : '点击或拖拽上传 .xlsx 模板' }}</p>
              <p class="type-label-sm" style="color:var(--md-on-surface-variant);">
                {{ file ? `${(file.size / 1024).toFixed(1)} KB · 点击更换` : '支持空间业务属性 / 节点 / 条件 / 整改 / 规格矩阵 · ≤10MB' }}
              </p>
              <input ref="fileInput" type="file" accept=".xlsx" hidden @change="pickFile" />
            </div>
            <MdTextField v-model="idemKey" label="幂等键（可选，防重复导入）" leading-icon="key" dense
                         helper="同一文件 + 同一幂等键重复预检将复用批次" />
            <div class="upload-actions">
              <MdButton icon="assignment" :loading="prechecking" :disabled="!file" @click="doPrecheck">开始预检</MdButton>
            </div>
            <p v-if="importError" class="form-error type-body">{{ importError }}</p>
          </div>

          <!-- 预检/执行结果 -->
          <div v-else class="result-card">
            <div class="result-head">
              <span :class="['status-chip', statusMeta(batch.status).cls]">
                <MdIcon :name="statusMeta(batch.status).icon" :size="16" :spin="pending(batch.status)" />
                {{ statusMeta(batch.status).label }}
              </span>
              <span class="type-label-sm" style="color:var(--md-on-surface-variant);">批次 {{ batch.batch_id.slice(0, 8) }} · {{ batch.operator }}</span>
              <span class="result-head__spacer" />
              <MdButton variant="text" small icon="refresh" @click="resetImport">新导入</MdButton>
            </div>

            <div v-if="batch.idempotent_replay" class="idem-note type-label-sm">
              <MdIcon name="info" :size="15" /> 幂等回放：复用已有批次，未重复解析。
            </div>

            <!-- 统计 -->
            <div class="result-stats">
              <div class="rstat"><span class="rstat__num">{{ batch.stats?.rows ?? 0 }}</span><span class="type-label-sm">数据行</span></div>
              <div class="rstat"><span class="rstat__num">{{ batch.stats?.changes ?? diffs.length }}</span><span class="type-label-sm">变更项</span></div>
              <div class="rstat" :class="{ 'is-error': (batch.error_count ?? 0) > 0 }">
                <span class="rstat__num">{{ batch.error_count ?? batch.stats?.errors ?? 0 }}</span><span class="type-label-sm">错误行</span>
              </div>
            </div>

            <!-- 执行中进度 -->
            <div v-if="pending(batch.status)" class="running-box">
              <MdProgress :value="null" />
              <span class="type-label-sm" style="color:var(--md-on-surface-variant);">后台执行中，自动刷新状态…</span>
            </div>

            <!-- 差异预览 -->
            <div v-if="diffs.length && batch.status === 'prechecked'" class="diff-block">
              <div class="block-head type-label-lg"><MdIcon name="swap" :size="18" /> 变更预览（{{ diffs.length }}）</div>
              <div class="diff-list">
                <div v-for="(d, i) in diffs.slice(0, 30)" :key="i" class="diff-row">
                  <span :class="['diff-action', d.action === 'create' ? 'is-create' : 'is-update']">{{ d.action === 'create' ? '新增' : '更新' }}</span>
                  <span class="diff-key type-label">{{ d.key }}</span>
                  <span class="diff-sheet type-label-sm">{{ d.sheet }} · 行{{ d.row_no }}</span>
                  <span class="diff-changes type-label-sm">
                    <template v-for="(c, j) in d.changes.slice(0, 3)" :key="j">
                      {{ c.field }}: <s>{{ c.old ?? '空' }}</s> → <b>{{ c.new ?? '空' }}</b><template v-if="j < Math.min(d.changes.length, 3) - 1">；</template>
                    </template>
                    <template v-if="d.changes.length > 3"> …</template>
                  </span>
                </div>
                <p v-if="diffs.length > 30" class="type-label-sm" style="color:var(--md-on-surface-variant);margin:4px 0 0;">仅显示前 30 条</p>
              </div>
            </div>

            <!-- 确认按钮 -->
            <div v-if="batch.status === 'prechecked'" class="confirm-bar">
              <p class="type-label-sm" style="color:var(--md-on-surface-variant);margin:0;">
                确认后将异步写入业务库并写审计；错误行将跳过并记录日志。
              </p>
              <MdButton icon="play" :loading="confirming" @click="doConfirm">确认导入</MdButton>
            </div>

            <!-- 错误日志 -->
            <div v-if="(batch.error_count ?? 0) > 0" class="err-block">
              <div class="block-head type-label-lg"><MdIcon name="error" :size="18" /> 错误日志（{{ errTotal }}）</div>
              <StatePlaceholder v-if="errLoading" state="loading" compact />
              <div v-else class="err-table-wrap">
                <table class="data-table">
                  <thead><tr><th>工作表</th><th>行号</th><th>字段</th><th>原因</th></tr></thead>
                  <tbody>
                    <tr v-for="(e, i) in errors" :key="i">
                      <td>{{ e.sheet }}</td><td>{{ e.row_no }}</td><td>{{ e.field || '—' }}</td><td class="err-reason">{{ e.reason }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div v-if="errPages > 1" class="pager">
                <MdButton variant="text" small icon="chevron_left" :disabled="errPage <= 1" @click="errPage--; loadErrors()">上一页</MdButton>
                <span class="type-label-sm">{{ errPage }} / {{ errPages }}</span>
                <MdButton variant="text" small trailing-icon="chevron_right" :disabled="errPage >= errPages" @click="errPage++; loadErrors()">下一页</MdButton>
              </div>
            </div>
            <div v-if="batch.status === 'done' && !(batch.error_count ?? 0)" class="done-note type-body">
              <MdIcon name="check_circle" :size="20" /> 导入成功，无错误行。地图状态已触发重算。
            </div>
            <p v-if="['failed', 'interrupted'].includes(batch.status)" class="form-error type-body">
              No business changes were committed. Start a new import with a new precheck and confirmation; failed work is never replayed automatically.
            </p>
            <p v-if="importError" class="form-error type-body">{{ importError }}</p>
          </div>
        </div>

        <!-- ============ 批次历史 ============ -->
        <div v-else-if="tab === 'batches'" class="section anim-fade">
          <StatePlaceholder v-if="batchLoading && !batches.length" state="loading" />
          <StatePlaceholder v-else-if="batchError" state="error" :message="batchError.message" retry @retry="loadBatches" />
          <StatePlaceholder v-else-if="!batches.length" state="empty" title="暂无导入批次" />
          <div v-else class="table-card">
            <table class="data-table">
              <thead>
                <tr><th>批次</th><th>状态</th><th>发起人</th><th>时间</th><th>行/变更/错误</th><th v-if="auth.isAdmin">操作</th></tr>
              </thead>
              <tbody>
                <tr v-for="b in batches" :key="b.batch_id">
                  <td class="mono">{{ b.batch_id.slice(0, 8) }}</td>
                  <td><span :class="['status-chip', 'status-chip--sm', statusMeta(b.status).cls]"><MdIcon :name="statusMeta(b.status).icon" :size="13" /> {{ statusMeta(b.status).label }}</span></td>
                  <td>{{ b.operator }}</td>
                  <td class="type-label-sm">{{ fmtDateTime(b.created_at) }}</td>
                  <td class="type-label-sm mono">{{ b.stats?.rows ?? 0 }} / {{ b.stats?.changes ?? 0 }} / {{ b.error_count ?? 0 }}</td>
                  <td v-if="auth.isAdmin">
                    <MdButton v-if="b.status === 'done' && b.rollback_available" variant="text" small icon="restart" danger @click="openRollback(b)">回滚</MdButton>
                    <span v-else class="type-label-sm" style="color:var(--md-on-surface-variant);">—</span>
                  </td>
                </tr>
              </tbody>
            </table>
            <div v-if="batchPages > 1" class="pager">
              <MdButton variant="text" small icon="chevron_left" :disabled="batchPage <= 1" @click="batchPage--; loadBatches()">上一页</MdButton>
              <span class="type-label-sm">{{ batchPage }} / {{ batchPages }}</span>
              <MdButton variant="text" small trailing-icon="chevron_right" :disabled="batchPage >= batchPages" @click="batchPage++; loadBatches()">下一页</MdButton>
            </div>
          </div>
        </div>

        <!-- ============ 导出 ============ -->
        <div v-else class="section anim-fade">
          <div class="export-card">
            <span class="export-card__icon"><MdIcon name="excel" :size="40" /></span>
            <div class="export-card__body">
              <h2 class="type-title-lg">导出全量 Excel</h2>
              <p class="type-body" style="color:var(--md-on-surface-variant);margin:6px 0 0;">
                按当前账号角色可见性过滤列（只读账号不含品牌/面积等受限字段），文件名带角色与时间戳，导出写审计。
              </p>
              <div class="export-card__meta type-label-sm">
                <span><MdIcon name="person" :size="14" /> {{ auth.displayName }}</span>
                <span><MdIcon name="shield" :size="14" /> {{ auth.role }}</span>
              </div>
            </div>
            <MdButton icon="download" :loading="exporting" @click="doExport">导出 .xlsx</MdButton>
          </div>
        </div>
      </div>
    </div>

    <!-- 回滚对话框 -->
    <MdDialog v-model="rollbackOpen" title="回滚批次" icon="restart" :loading="rollbackSaving" max-width="440px">
      <div class="edit-form">
        <p class="type-body" style="margin:0;color:var(--md-on-surface);">
          Rollback restores this batch only if every affected shop and record still matches its committed state. Later edits or active ownership reject the entire rollback. Restored records receive new versions and audit entries.
        </p>
        <MdTextField v-model="rollbackReason" label="回滚原因" leading-icon="warning" multiline :rows="2" />
      </div>
      <template #actions>
        <MdButton variant="text" @click="rollbackOpen = false">取消</MdButton>
        <MdButton icon="restart" danger :loading="rollbackSaving" @click="doRollback">确认回滚</MdButton>
      </template>
    </MdDialog>
  </div>
</template>

<style scoped>
.page { display: flex; flex-direction: column; height: 100%; overflow: hidden; }
.page__scroll { flex: 1; min-height: 0; overflow-y: auto; }
.page__container { max-width: 1080px; margin: 0 auto; padding: 24px 24px 64px; display: flex; flex-direction: column; gap: 20px; }
.page__head { display: flex; align-items: flex-start; justify-content: space-between; }
.page__title { margin: 0; color: var(--md-on-surface); }
.page__sub { margin: 4px 0 0; color: var(--md-on-surface-variant); }
.section { display: flex; flex-direction: column; gap: 18px; }

/* 步骤 */
.steps { display: flex; gap: 8px; }
.step { flex: 1; display: flex; align-items: center; gap: 8px; padding: 10px 12px; border-radius: var(--shape-md); background: var(--md-surface-container-low); color: var(--md-on-surface-variant); }
.step__num { display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 26px; border-radius: var(--shape-full); background: var(--md-surface-container-highest); font-size: .8125rem; font-weight: 700; flex-shrink: 0; }
.step.is-active { background: var(--md-primary-container); color: var(--md-on-primary-container); }
.step.is-active .step__num { background: var(--md-primary); color: var(--md-on-primary); }
.step.is-done .step__num { background: var(--st-completed); color: #fff; }

/* 上传 */
.upload-card { display: flex; flex-direction: column; gap: 16px; padding: 20px; border-radius: var(--shape-lg); background: var(--md-surface-container-low); }
.dropzone { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 40px 24px; border: 2px dashed var(--md-outline); border-radius: var(--shape-md); cursor: pointer; color: var(--md-on-surface-variant); text-align: center; transition: all var(--motion-short) var(--motion-easing); }
.dropzone:hover, .dropzone.is-over { border-color: var(--md-primary); background: var(--md-primary-container); color: var(--md-on-primary-container); }
.upload-actions { display: flex; justify-content: flex-end; }
.form-error { color: var(--md-error); margin: 0; }

/* 结果 */
.result-card { display: flex; flex-direction: column; gap: 16px; padding: 20px; border-radius: var(--shape-lg); background: var(--md-surface-container-low); }
.result-head { display: flex; align-items: center; gap: 10px; }
.result-head__spacer { flex: 1; }
.status-chip { display: inline-flex; align-items: center; gap: 6px; padding: 4px 12px; border-radius: var(--shape-full); font-size: .8125rem; font-weight: 600; background: var(--md-surface-container-highest); color: var(--md-on-surface-variant); }
.status-chip--sm { padding: 2px 8px; font-size: .6875rem; }
.status-chip.is-info { background: var(--md-primary-container); color: var(--md-on-primary-container); }
.status-chip.is-progress { background: var(--st-progress-fill); color: var(--st-progress); }
.status-chip.is-done { background: var(--st-completed-fill); color: var(--st-completed); }
.status-chip.is-failed { background: var(--st-delayed-fill); color: var(--st-delayed); }
.status-chip.is-rolled { background: var(--md-tertiary-container); color: var(--md-on-tertiary-container); }
.idem-note { display: flex; align-items: center; gap: 6px; padding: 8px 12px; border-radius: var(--shape-sm); background: var(--md-tertiary-container); color: var(--md-on-tertiary-container); }
.result-stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
.rstat { display: flex; flex-direction: column; gap: 2px; padding: 14px; border-radius: var(--shape-md); background: var(--md-surface); }
.rstat__num { font-size: 1.5rem; font-weight: 700; color: var(--md-on-surface); font-variant-numeric: tabular-nums; }
.rstat .type-label-sm { color: var(--md-on-surface-variant); }
.rstat.is-error .rstat__num { color: var(--st-delayed); }
.running-box { display: flex; flex-direction: column; gap: 8px; }
.block-head { display: flex; align-items: center; gap: 8px; color: var(--md-on-surface); }
.diff-block, .err-block { display: flex; flex-direction: column; gap: 10px; }
.diff-list { display: flex; flex-direction: column; gap: 6px; max-height: 320px; overflow-y: auto; }
.diff-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px 10px; border-radius: var(--shape-sm); background: var(--md-surface); }
.diff-action { padding: 1px 7px; border-radius: var(--shape-xs); font-size: .6875rem; font-weight: 700; }
.diff-action.is-create { background: var(--st-completed-fill); color: var(--st-completed); }
.diff-action.is-update { background: var(--st-progress-fill); color: var(--st-progress); }
.diff-key { font-family: var(--font-mono); color: var(--md-on-surface); }
.diff-sheet { color: var(--md-on-surface-variant); }
.diff-changes { color: var(--md-on-surface-variant); flex-basis: 100%; }
.diff-changes s { opacity: .6; }
.diff-changes b { color: var(--md-on-surface); }
.confirm-bar { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding-top: 8px; border-top: 1px solid var(--md-outline-variant); }
.done-note { display: flex; align-items: center; gap: 8px; color: var(--st-completed); font-weight: 600; }

/* 表格 */
.table-card, .err-table-wrap { border: 1px solid var(--md-outline-variant); border-radius: var(--shape-md); overflow: auto; background: var(--md-surface); }
.data-table { width: 100%; border-collapse: collapse; font-size: .8125rem; }
.data-table th { text-align: left; padding: 10px 12px; background: var(--md-surface-container); color: var(--md-on-surface-variant); font-weight: 600; white-space: nowrap; border-bottom: 1px solid var(--md-outline-variant); }
.data-table td { padding: 10px 12px; border-bottom: 1px solid var(--md-outline-variant); color: var(--md-on-surface); vertical-align: top; }
.data-table tr:last-child td { border-bottom: none; }
.data-table .mono { font-family: var(--font-mono); }
.err-reason { color: var(--st-delayed); }
.pager { display: flex; align-items: center; justify-content: center; gap: 12px; padding: 12px; }

/* 导出 */
.export-card { display: flex; align-items: center; gap: 20px; padding: 24px; border-radius: var(--shape-lg); background: var(--md-surface-container-low); }
.export-card__icon { display: flex; align-items: center; justify-content: center; width: 72px; height: 72px; border-radius: var(--shape-lg); background: var(--st-completed-fill); color: var(--st-completed); flex-shrink: 0; }
.export-card__body { flex: 1; min-width: 0; }
.export-card__body h2 { margin: 0; color: var(--md-on-surface); }
.export-card__meta { display: flex; gap: 16px; margin-top: 10px; color: var(--md-on-surface-variant); }
.export-card__meta span { display: inline-flex; align-items: center; gap: 5px; }
.edit-form { display: flex; flex-direction: column; gap: 16px; }

@media (max-width: 700px) {
  .page__container { padding: 16px 16px 48px; }
  .steps { flex-wrap: wrap; }
  .step { flex: 1 1 40%; }
  .export-card { flex-direction: column; align-items: flex-start; }
  .confirm-bar { flex-direction: column; align-items: stretch; }
}
</style>
