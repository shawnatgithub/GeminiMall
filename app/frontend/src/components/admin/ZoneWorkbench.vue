<script setup>
import { computed, ref, watch } from 'vue'
import { api } from '@/api/client'
import { useRefreshStore } from '@/stores/refresh'
import { useUiStore } from '@/stores/ui'
import { cadTokens, defaultOutcome, GROUP_LABEL, GROUPS, splitPair, validatePair } from '@/utils/codes'
import MdButton from '@/components/md/MdButton.vue'
import MdTextField from '@/components/md/MdTextField.vue'
import MdSelect from '@/components/md/MdSelect.vue'

const OUTCOME_LABEL = { new_space: '新建铺位', adopted_suggestion: '采纳建议', manual_code: '归属在册铺位', not_on_plan: '非租区' }
const store = useRefreshStore()
const root = ref(null)
const editors = ref({})
const roster = ref([])
const rosterError = ref(null)
const rosterRetry = ref(0)
const hasEdits = computed(() => Object.keys(editors.value).length > 0)
defineExpose({ hasEdits })
const disabled = computed(() => !store.isEditable || store.saving)
const sections = computed(() => GROUPS.map(group => ({ group, label: GROUP_LABEL[group], rows: store.grouped[group] })).filter(s => s.rows.length))

// The paginated roster supplies labels for claimed UIDs as well as unclaimed spaces.
watch(() => [store.floor, rosterRetry.value], async ([floor], _, onCleanup) => {
  let active = true
  onCleanup(() => { active = false })
  roster.value = []; rosterError.value = null
  try {
    const rows = []
    for (let page = 1; ; page++) {
      const res = await api.spaces({ floor, page, page_size: 100 })
      if (!active) return
      rows.push(...res.items)
      if (!res.items.length || rows.length >= res.total) break
    }
    roster.value = rows
  } catch (e) { if (active) rosterError.value = e }
}, { immediate: true })

const claimOptions = computed(() => {
  const spaces = new Map()
  for (const it of store.items) {
    if (it.suggested_space_uid) spaces.set(it.suggested_space_uid, it.suggested_space_code)
    const uid = it.adjudication?.space_uid
    if (uid && !spaces.has(uid)) spaces.set(uid, uid)
  }
  for (const sp of [...store.pendingSpaces, ...roster.value]) spaces.set(sp.space_uid, sp.space_code || sp.space_uid)
  return [...spaces].map(([value, label]) => ({ value, label }))
})

function formOf(it) {
  const staged = store.dirty[it.zone_serial]
  if (staged) return { space: '', leasing: '', space_uid: '', ...staged.form, outcome: staged.outcome }
  const a = it.adjudication
  if (a) return { outcome: a.outcome, space: a.proposed_space_code || '', leasing: a.proposed_leasing_code || '', space_uid: a.space_uid || '' }
  return { outcome: defaultOutcome(it), space: it.suggested_space_code || '', leasing: it.final || '', space_uid: it.suggested_space_uid || '' }
}
function edit(it, patch) {
  if (disabled.value) return
  editors.value[it.zone_serial] = { ...(editors.value[it.zone_serial] || formOf(it)), ...patch }
}
function errorOf(form) {
  if (form.outcome === 'new_space') {
    if (!form.space.trim() || !form.leasing.trim()) return '空间编码与招商编号必填'
    return validatePair(store.contract, form.space, form.leasing)
  }
  if (form.outcome === 'manual_code' && !claimOptions.value.some(o => o.value === form.space_uid)) return '请选择本层在册铺位'
  return null
}
function apply(it) {
  if (disabled.value) return
  const f = editors.value[it.zone_serial] || formOf(it)
  if (!f.outcome || errorOf(f)) return
  store.stage(it.zone_serial, f.outcome, { space: f.space, leasing: f.leasing, space_uid: f.space_uid })
  delete editors.value[it.zone_serial]
}
function tokenPair(token) {
  const space = `${store.floor}-SHOP-${token.slice(1)}`
  // No second code grammar or offline rename rule is introduced here.
  if (!store.contract?.space || splitPair(space) !== token || validatePair(store.contract, space, token)) return null
  return { outcome: 'new_space', space, leasing: token }
}
function pickToken(it, token) {
  const pair = tokenPair(token)
  if (pair) edit(it, pair)
}
function batch(group) {
  if (!disabled.value) store.stageAllDefaults(group)
}
function missing(sp) {
  store.error = { code: 'DRAWING_INCOMPLETE', message: `${sp.space_code} 图纸漏画，请中止确认，放弃本次刷新后补图并重新上传。`, details: { space_uid: sp.space_uid } }
}
async function archivePending(uid) {
  if (disabled.value || store.hasDirty || hasEdits.value) return
  const revisionId = store.revision.revision_id
  let lease
  store.saving = true; store.error = null
  try {
    if (!(await useUiStore().ask({ title: '归档未落图铺位', message: '归档会停用该铺位。确认它不是图纸漏画？', confirmText: '归档', danger: true }))) return
    lease = await api.acquireLease(uid, crypto.randomUUID())
    const sp = await api.space(uid)
    await api.patchSpace(uid, { status: 'archived', version: sp.version }, lease)
    roster.value = roster.value.filter(sp => sp.space_uid !== uid)
    await store.open(revisionId)
  } catch (e) { store.error = e }
  finally {
    if (lease) {
      try { await api.releaseLease(uid, lease) }
      catch (e) { if (!store.error) store.error = e }
    }
    store.saving = false
  }
}

watch(() => store.revision?.revision_id, () => { editors.value = {} })
watch(() => store.picked, serial => {
  if (!serial) return
  const row = [...(root.value?.querySelectorAll('[data-serial]') || [])].find(el => el.dataset.serial === serial)
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  row?.scrollIntoView?.({ block: 'nearest', behavior: reduce ? 'auto' : 'smooth' })
}, { flush: 'post' })
</script>

<template>
  <div ref="root" class="zw">
    <p v-if="!store.contract?.space" class="zw__note type-label-sm">编号格式契约不可得，格式将由服务端校验。</p>
    <div v-if="rosterError" class="zw__err" role="alert">
      在册铺位加载失败：{{ rosterError.message }}
      <MdButton variant="text" small @click="rosterRetry++">重试</MdButton>
    </div>
    <section v-for="section in sections" :key="section.group" class="zw__group">
      <div class="zw__head">
        <h4 class="type-label-lg">{{ section.label }} · {{ section.rows.length }}</h4>
        <MdButton v-if="section.group === 'unique'" data-act="stage-unique" variant="tonal" small :disabled="disabled" @click="batch('unique')">批量采纳本组</MdButton>
      </div>
      <article v-for="it in section.rows" :key="it.zone_serial" class="zw__row"
               :data-serial="it.zone_serial" :data-outcome="formOf(it).outcome" :data-suggested-outcome="defaultOutcome(it)"
               :data-picked="store.picked === it.zone_serial ? '1' : undefined"
               tabindex="0" :aria-label="`选择分区 ${it.zone_serial}`"
               @click="store.select(it.zone_serial)" @keydown.enter.self.prevent="store.select(it.zone_serial)" @keydown.space.self.prevent="store.select(it.zone_serial)">
        <div class="zw__head">
          <strong class="type-label">{{ it.zone_serial }}</strong>
          <span class="zw__badge type-label-sm">{{ store.dirty[it.zone_serial] ? '已暂存' : it.adjudication ? '已保存' : '待裁决' }}</span>
        </div>
        <p class="zw__meta type-label-sm">CAD：{{ it.cad_text || '无编号文字' }} · 建议：{{ it.suggested_space_code || '无' }}</p>
        <p v-if="it.code_drift" class="zw__drift type-label-sm">改号：{{ it.previous_binding?.space_code }} → {{ it.suggested_space_code }}</p>
        <p v-if="it.check_msgs" class="zw__note type-label-sm">{{ it.check_msgs }}</p>
        <p class="type-label-sm">{{ !store.dirty[it.zone_serial] && !it.adjudication ? '建议结果：' : '裁决：' }}{{ OUTCOME_LABEL[formOf(it).outcome] || '请人工选择' }}</p>
        <div class="zw__controls" @click.stop>
          <div class="zw__actions">
            <MdButton data-act="manual" variant="text" small :disabled="disabled" @click="edit(it, { outcome: 'new_space' })">手填新铺位</MdButton>
            <MdButton v-if="it.state === 'unique' && it.suggested_space_uid" data-act="adopt" variant="text" small :disabled="disabled" @click="edit(it, { outcome: 'adopted_suggestion' })">采纳建议</MdButton>
            <MdButton data-act="claim" variant="text" small :disabled="disabled" @click="edit(it, { outcome: 'manual_code' })">归属在册铺位</MdButton>
            <MdButton data-act="non-rental" variant="text" small :disabled="disabled" @click="edit(it, { outcome: 'not_on_plan' })">非租区</MdButton>
          </div>
          <div v-if="['multi', 'outside'].includes(it.state)" class="zw__actions">
            <MdButton v-for="token in cadTokens(it)" :key="token" data-act="use-cad" variant="outlined" small
                      :disabled="disabled || !tokenPair(token)" :title="tokenPair(token) ? '填入编号' : '原文参照，须手填编号'" @click="pickToken(it, token)">{{ token }}</MdButton>
          </div>
          <div v-if="editors[it.zone_serial]" class="zw__editor">
            <span class="type-label-sm">{{ OUTCOME_LABEL[editors[it.zone_serial].outcome] }} · 待暂存</span>
            <template v-if="editors[it.zone_serial].outcome === 'new_space'">
              <MdTextField data-field="space" label="空间编码" dense :disabled="disabled" :model-value="editors[it.zone_serial].space" @update:model-value="edit(it, { space: $event })" />
              <MdTextField data-field="leasing" label="招商编号" dense :disabled="disabled" :model-value="editors[it.zone_serial].leasing" @update:model-value="edit(it, { leasing: $event })" />
            </template>
            <MdSelect v-if="editors[it.zone_serial].outcome === 'manual_code'" data-field="space-uid" label="本层在册铺位" dense
                      :options="claimOptions" :disabled="disabled" :model-value="editors[it.zone_serial].space_uid" @update:model-value="edit(it, { space_uid: $event })" />
            <p v-if="errorOf(editors[it.zone_serial])" class="zw__err type-label-sm" role="alert">{{ errorOf(editors[it.zone_serial]) }}</p>
            <div class="zw__actions">
              <MdButton data-act="apply" variant="tonal" small :disabled="disabled || !!errorOf(editors[it.zone_serial])" @click="apply(it)">暂存本行</MdButton>
              <MdButton variant="text" small :disabled="disabled" @click="delete editors[it.zone_serial]">取消编辑</MdButton>
            </div>
          </div>
        </div>
      </article>
    </section>
    <section v-if="store.pendingSpaces.length" class="zw__pending">
      <h4 class="type-label-lg">库中有、图上无 · {{ store.pendingSpaces.length }}</h4>
      <p class="zw__note type-label-sm">请先认领并保存。其余铺位须显式归档或补图，未处理前不能确认。</p>
      <div v-for="sp in store.pendingSpaces" :key="sp.space_uid" :data-pending="sp.space_uid" class="zw__row">
        <p class="type-label">{{ sp.space_code }} · {{ sp.leasing_code }}</p>
        <div class="zw__actions">
          <MdButton data-act="archive" variant="outlined" danger small :disabled="disabled || store.hasDirty || hasEdits" @click="archivePending(sp.space_uid)">归档</MdButton>
          <MdButton data-act="missing" variant="text" small :disabled="disabled" @click="missing(sp)">图纸漏画</MdButton>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.zw { display: flex; flex-direction: column; gap: 20px; min-width: 0; }
.zw__group, .zw__pending { display: flex; flex-direction: column; gap: 10px; }
.zw h4, .zw p { margin: 0; }
.zw__head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.zw__row { padding: 14px; display: flex; flex-direction: column; gap: 8px; border: 1px solid var(--md-outline-variant); border-radius: var(--shape-md); background: var(--md-surface); overflow-wrap: anywhere; }
.zw__row[data-serial] { cursor: pointer; }
.zw__row[data-picked], .zw__row:focus-visible { outline: 2px solid var(--md-primary); outline-offset: -2px; }
.zw__meta, .zw__note { color: var(--md-on-surface-variant); }
.zw__badge { padding: 2px 8px; border-radius: var(--shape-full); color: var(--md-on-secondary-container); background: var(--md-secondary-container); }
.zw__drift { padding: 6px 8px; border-radius: var(--shape-xs); color: var(--st-warning); background: var(--st-warning-fill); }
.zw__actions { display: flex; flex-wrap: wrap; gap: 6px; }
.zw__controls, .zw__editor { display: flex; flex-direction: column; gap: 10px; }
.zw__editor { padding-top: 8px; cursor: default; }
.zw__err { color: var(--md-error); }
</style>
