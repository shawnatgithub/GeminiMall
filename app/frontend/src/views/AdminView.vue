<script setup>
/* 管理（§9 Admin）：用户管理 / 审计检索 / 字段可见性矩阵 / 推荐值转签（DEC-SHOP-05）/ 条件目录与规格矩阵。
   配置经种子+Excel 维护，此处仅治理必需写入：账号、可见性、转签。 */
import { ref, computed, watch, onMounted } from 'vue'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { ROLE_META, LAYER_META, LAYER_ORDER, BUSINESS_FORMATS, FLOORS } from '@/utils/states'
import { fmtDateTime } from '@/utils/format'
import AppHeader from '@/components/AppHeader.vue'
import MdIcon from '@/components/md/MdIcon.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdIconButton from '@/components/md/MdIconButton.vue'
import MdTabs from '@/components/md/MdTabs.vue'
import MdTextField from '@/components/md/MdTextField.vue'
import MdSelect from '@/components/md/MdSelect.vue'
import MdSwitch from '@/components/md/MdSwitch.vue'
import MdCheckbox from '@/components/md/MdCheckbox.vue'
import MdDialog from '@/components/md/MdDialog.vue'
import StatePlaceholder from '@/components/workspace/StatePlaceholder.vue'
import RefreshPanel from '@/components/admin/RefreshPanel.vue'

const auth = useAuthStore()
const ui = useUiStore()
const tab = ref('users')
const tabs = [
  { value: 'users', label: '用户管理', icon: 'group' },
  { value: 'audit', label: '审计日志', icon: 'audit' },
  { value: 'visibility', label: '字段可见性', icon: 'visibility' },
  { value: 'signoff', label: '推荐值转签', icon: 'gavel' },
  { value: 'catalog', label: '条件 / 矩阵', icon: 'database' },
  { value: 'refresh', label: '底图刷新', icon: 'map' },
]
const ROLES = Object.keys(ROLE_META).map((r) => ({ value: r, label: ROLE_META[r].name }))
const LAYER_OPTS = LAYER_ORDER.map((l) => ({ value: l, label: LAYER_META[l].name }))

/* ================= 用户 ================= */
const users = ref([])
const usersLoading = ref(false)
const usersError = ref(null)
async function loadUsers() {
  usersLoading.value = true; usersError.value = null
  try { users.value = (await api.users()).users }
  catch (e) { usersError.value = e } finally { usersLoading.value = false }
}
const userOpen = ref(false)
const editingUser = ref(null)
const uForm = ref({})
const uSaving = ref(false)
const uError = ref('')
function openCreateUser() {
  editingUser.value = null
  uForm.value = { username: '', name: '', role: 'patrol', managed_layers: [], password: '', default_layer: '', default_floor: '', status: 'active', reset_password: '' }
  uError.value = ''; userOpen.value = true
}
function openEditUser(u) {
  editingUser.value = { ...u }
  uForm.value = { username: u.username, name: u.name, role: u.role, managed_layers: [...(u.managed_layers || [])], password: '', default_layer: u.default_layer || '', default_floor: u.default_floor || '', status: u.status, reset_password: '' }
  uError.value = ''; userOpen.value = true
}
function toggleLayer(l) {
  const arr = uForm.value.managed_layers
  const i = arr.indexOf(l)
  if (i >= 0) arr.splice(i, 1); else arr.push(l)
}
async function saveUser() {
  if (uSaving.value) return
  uError.value = ''
  if (!editingUser.value && (!uForm.value.username || !uForm.value.name)) { uError.value = '账号与姓名必填'; return }
  if (!editingUser.value && uForm.value.password.length < 8) { uError.value = '初始密码至少 8 位'; return }
  if (editingUser.value && uForm.value.reset_password && uForm.value.reset_password.length < 8) { uError.value = '重置密码至少 8 位'; return }
  uSaving.value = true
  try {
    if (editingUser.value) {
      const body = { version: editingUser.value.version, name: uForm.value.name, role: uForm.value.role, managed_layers: [...uForm.value.managed_layers], status: uForm.value.status }
      if (uForm.value.reset_password) body.reset_password = uForm.value.reset_password
      await api.patchUser(editingUser.value.id, body)
      ui.success('账号已更新')
    } else {
      await api.createUser({
        username: uForm.value.username, name: uForm.value.name, role: uForm.value.role,
        managed_layers: uForm.value.managed_layers, password: uForm.value.password,
        default_layer: uForm.value.default_layer || null, default_floor: uForm.value.default_floor || null,
      })
      ui.success('账号已创建（首登须改密）')
    }
    userOpen.value = false; await loadUsers()
  } catch (e) { uError.value = e.message } finally { uSaving.value = false }
}
async function toggleStatus(u) {
  const { id, version } = u
  const next = u.status === 'active' ? 'disabled' : 'active'
  const ok = await ui.ask({ title: next === 'disabled' ? '停用账号' : '启用账号', message: `确认${next === 'disabled' ? '停用' : '启用'}「${u.username}」？`, danger: next === 'disabled' })
  if (!ok) return
  try { await api.patchUser(id, { version, status: next }); ui.success('状态已更新'); await loadUsers() }
  catch (e) { ui.error(e.message) }
}

/* ================= 审计 ================= */
const audit = ref([])
const auditTotal = ref(0)
const auditPage = ref(1)
const auditLoading = ref(false)
const auditError = ref(null)
const aFilter = ref({ object_type: '', operator: '', batch_id: '' })
const OBJ_TYPES = ['', 'space', 'node', 'condition', 'issue', 'user', 'import_batch', 'field_visibility', 'format_spec_matrix', 'export']
async function loadAudit() {
  auditLoading.value = true; auditError.value = null
  try {
    const res = await api.auditLogs({ ...aFilter.value, page: auditPage.value, page_size: 50 })
    audit.value = res.items; auditTotal.value = res.total
  } catch (e) { auditError.value = e } finally { auditLoading.value = false }
}
const auditPages = computed(() => Math.max(1, Math.ceil(auditTotal.value / 50)))
const expandedAudit = ref(null)
const ACTION_LABEL = { create: '创建', update: '更新', delete: '删除', code_change: '编号变更', reopen: '重开', sign_off: '转签', login: '登录', logout: '登出', change_password: '改密', precheck: '预检', apply: '执行', rollback: '回滚', export: '导出', import_create: '导入新增', import_update: '导入更新' }

/* ================= 可见性 ================= */
const VIS_FIELDS = [
  { key: 'brand_name', label: '品牌' }, { key: 'tenant_name', label: '租户' },
  { key: 'area_m2', label: '面积' }, { key: 'area_drawn_m2', label: '绘制面积' },
  { key: 'primary_owner', label: '主责人' }, { key: 'name', label: '铺位名称' },
]
const VIS_ROLES = ['admin', 'business_admin', 'patrol', 'viewer']
const visRules = ref({})   // `${field}|${role}` -> bool
const visLoading = ref(false)
const visSaving = ref(false)
const visVersion = ref(null)
let visRequest = 0
async function loadVisibility() {
  const request = ++visRequest
  visVersion.value = null
  visLoading.value = true
  try {
    const res = await api.fieldVisibility()
    if (request !== visRequest) return
    const map = {}
    // 默认值（与后端 DEFAULT_VISIBILITY 一致）
    const defaults = { brand_name: ['admin', 'business_admin', 'patrol'], tenant_name: ['admin', 'business_admin', 'patrol'], area_m2: ['admin', 'business_admin', 'patrol'], area_drawn_m2: ['admin', 'business_admin', 'patrol'], primary_owner: VIS_ROLES, name: VIS_ROLES }
    for (const f of VIS_FIELDS) for (const r of VIS_ROLES) map[`${f.key}|${r}`] = defaults[f.key].includes(r)
    for (const rule of res.rules) map[`${rule.field_name}|${rule.role}`] = rule.visible
    visRules.value = map
    visVersion.value = res.version
  } catch (e) { if (request === visRequest) ui.error(e.message) }
  finally { if (request === visRequest) visLoading.value = false }
}
async function saveVisibility() {
  if (visVersion.value == null || visLoading.value || visSaving.value) return
  const request = ++visRequest
  visSaving.value = true
  try {
    const rules = []
    for (const f of VIS_FIELDS) for (const r of VIS_ROLES) rules.push({ field_name: f.key, role: r, visible: !!visRules.value[`${f.key}|${r}`] })
    const res = await api.putVisibility(rules, visVersion.value)
    if (request === visRequest) visVersion.value = res.version
    ui.success('可见性规则已保存')
  } catch (e) { ui.error(e.message) } finally { visSaving.value = false }
}

/* ================= 转签 ================= */
const matrix = ref([])
const matrixLoading = ref(false)
const signKeys = ref([])
const signedBy = ref('')
const signReason = ref('')
const signSaving = ref(false)
const recommended = computed(() => matrix.value.filter((m) => m.value_source === 'recommended'))
const recKeys = computed(() => [...new Set(recommended.value.map((m) => m.condition_key))])
async function loadMatrix() {
  matrixLoading.value = true
  try { matrix.value = (await api.specMatrix()).matrix }
  catch (e) { ui.error(e.message) } finally { matrixLoading.value = false }
}
function toggleSignKey(k) {
  const i = signKeys.value.indexOf(k)
  if (i >= 0) signKeys.value.splice(i, 1); else signKeys.value.push(k)
}
async function doSignOff(all = false) {
  if (signSaving.value || matrixLoading.value) return
  if (!signedBy.value.trim()) { ui.error('须记录签字责任人'); return }
  const keys = all ? null : (signKeys.value.length ? [...signKeys.value] : null)
  if (!all && !signKeys.value.length) { ui.error('请勾选条件或选择全部转签'); return }
  const body = {
    condition_keys: keys, signed_by: signedBy.value, reason: signReason.value || null,
    versions: Object.fromEntries(recommended.value.filter(row => !keys || keys.includes(row.condition_key)).map(row => [row.id, row.version])),
  }
  signSaving.value = true
  try {
    const ok = await ui.ask({ title: '推荐值转签', message: `转签后 recommended → business，存量实例必要性恢复并触发重算。签字人：${body.signed_by}`, confirmText: '确认转签' })
    if (!ok) return
    const res = await api.signOffMatrix(body)
    ui.success(`转签完成，更新 ${res.instances_updated} 个实例`)
    signKeys.value = []; await loadMatrix()
  } catch (e) { ui.error(e.message) } finally { signSaving.value = false }
}

/* ================= 目录 / 矩阵 ================= */
const catalog = ref([])
const catLoading = ref(false)
const catFormat = ref('')
const catMatrix = computed(() => catFormat.value ? matrix.value.filter((m) => m.business_format === catFormat.value) : matrix.value)
async function loadCatalog() {
  catLoading.value = true
  try { catalog.value = (await api.conditionCatalog()).catalog }
  catch (e) { ui.error(e.message) } finally { catLoading.value = false }
}
function catName(key) { return catalog.value.find((c) => c.condition_key === key)?.condition_name || key }

watch(tab, (t) => {
  if (t === 'users') loadUsers()
  else if (t === 'audit') loadAudit()
  else if (t === 'visibility') loadVisibility()
  else if (t === 'signoff') loadMatrix()
  else if (t === 'catalog') { loadCatalog(); loadMatrix() }
})
onMounted(() => loadUsers())
</script>

<template>
  <div class="page">
    <AppHeader />
    <div class="page__scroll">
      <div class="page__container">
        <div class="page__head">
          <h1 class="type-headline page__title">系统管理</h1>
          <p class="type-body page__sub">账号与权限 · 不可变审计 · 字段可见性 · 推荐值转签 · 条件配置（只读）</p>
        </div>
        <MdTabs v-model="tab" :tabs="tabs" />

        <!-- ============ 用户 ============ -->
        <div v-if="tab === 'users'" class="section anim-fade">
          <div class="section__bar">
            <span class="type-label" style="color:var(--md-on-surface-variant);">共 {{ users.length }} 个账号</span>
            <MdButton icon="add" small @click="openCreateUser">新建账号</MdButton>
          </div>
          <StatePlaceholder v-if="usersLoading && !users.length" state="loading" />
          <StatePlaceholder v-else-if="usersError" state="error" :message="usersError.message" retry @retry="loadUsers" />
          <div v-else class="table-card">
            <table class="data-table">
              <thead><tr><th>账号</th><th>姓名</th><th>角色</th><th>管辖图层</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="u in users" :key="u.id">
                  <td class="mono">{{ u.username }}<span v-if="u.must_change_password" class="pwd-flag" title="首登须改密"><MdIcon name="key" :size="12" /></span></td>
                  <td>{{ u.name }}</td>
                  <td><span class="role-chip"><MdIcon :name="ROLE_META[u.role]?.icon" :size="14" /> {{ ROLE_META[u.role]?.name }}</span></td>
                  <td class="type-label-sm">{{ (u.managed_layers || []).map((l) => LAYER_META[l]?.name).join('、') || '—' }}</td>
                  <td><span :class="['status-dot', u.status === 'active' ? 'is-active' : 'is-disabled']">{{ u.status === 'active' ? '启用' : '停用' }}</span></td>
                  <td class="row-actions">
                    <MdIconButton icon="edit" :size="17" title="编辑" @click="openEditUser(u)" />
                    <MdIconButton :icon="u.status === 'active' ? 'lock' : 'check_circle'" :size="17" :title="u.status === 'active' ? '停用' : '启用'" @click="toggleStatus(u)" />
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- ============ 审计 ============ -->
        <div v-else-if="tab === 'audit'" class="section anim-fade">
          <div class="filter-row">
            <MdSelect v-model="aFilter.object_type" label="对象类型" :options="OBJ_TYPES.map((t) => ({ value: t, label: t || '全部' }))" dense />
            <MdTextField v-model="aFilter.operator" label="操作人" leading-icon="person" dense />
            <MdTextField v-model="aFilter.batch_id" label="批次 ID" leading-icon="database" dense />
            <MdButton icon="search" variant="tonal" @click="auditPage = 1; loadAudit()">检索</MdButton>
          </div>
          <StatePlaceholder v-if="auditLoading && !audit.length" state="loading" />
          <StatePlaceholder v-else-if="auditError" state="error" :message="auditError.message" retry @retry="loadAudit" />
          <StatePlaceholder v-else-if="!audit.length" state="empty" title="无匹配审计记录" />
          <div v-else class="table-card">
            <table class="data-table">
              <thead><tr><th>时间</th><th>对象</th><th>动作</th><th>操作人</th><th>来源</th><th /></tr></thead>
              <tbody>
                <template v-for="log in audit" :key="log.id">
                  <tr>
                    <td class="type-label-sm mono">{{ fmtDateTime(log.created_at) }}</td>
                    <td class="type-label-sm">{{ log.object_type }}<span class="mono obj-id">{{ String(log.object_id).slice(0, 10) }}</span></td>
                    <td><span class="action-chip">{{ ACTION_LABEL[log.action] || log.action }}</span></td>
                    <td>{{ log.operator }}</td>
                    <td class="type-label-sm">{{ log.source || 'api' }}</td>
                    <td><MdIconButton :icon="expandedAudit === log.id ? 'chevron_up' : 'chevron_down'" :size="16" title="展开差异" @click="expandedAudit = expandedAudit === log.id ? null : log.id" /></td>
                  </tr>
                  <tr v-if="expandedAudit === log.id" class="audit-detail">
                    <td colspan="6">
                      <div v-if="log.reason" class="audit-reason type-label-sm">原因：{{ log.reason }}</div>
                      <div class="audit-diff">
                        <div class="audit-col">
                          <span class="type-label-sm audit-col__head">变更前</span>
                          <div v-if="log.before" class="audit-fields">
                            <span v-for="(v, k) in log.before" :key="k" class="audit-field">{{ k }}: {{ v ?? '—' }}</span>
                          </div>
                          <span v-else class="type-label-sm" style="opacity:.6;">（无）</span>
                        </div>
                        <div class="audit-col">
                          <span class="type-label-sm audit-col__head">变更后</span>
                          <div v-if="log.after" class="audit-fields">
                            <span v-for="(v, k) in log.after" :key="k" class="audit-field">{{ k }}: {{ v ?? '—' }}</span>
                          </div>
                          <span v-else class="type-label-sm" style="opacity:.6;">（无）</span>
                        </div>
                      </div>
                    </td>
                  </tr>
                </template>
              </tbody>
            </table>
            <div v-if="auditPages > 1" class="pager">
              <MdButton variant="text" small icon="chevron_left" :disabled="auditPage <= 1" @click="auditPage--; loadAudit()">上一页</MdButton>
              <span class="type-label-sm">{{ auditPage }} / {{ auditPages }} · 共 {{ auditTotal }}</span>
              <MdButton variant="text" small trailing-icon="chevron_right" :disabled="auditPage >= auditPages" @click="auditPage++; loadAudit()">下一页</MdButton>
            </div>
          </div>
        </div>

        <!-- ============ 可见性 ============ -->
        <div v-else-if="tab === 'visibility'" class="section anim-fade">
          <p class="type-body" style="color:var(--md-on-surface-variant);margin:0;">
            响应层强制过滤：不可见字段直接从 API 移除（非置空）。编号始终全员可见。
          </p>
          <StatePlaceholder v-if="visLoading" state="loading" />
          <div v-else class="table-card">
            <table class="data-table vis-table">
              <thead><tr><th>字段</th><th v-for="r in VIS_ROLES" :key="r">{{ ROLE_META[r].name }}</th></tr></thead>
              <tbody>
                <tr v-for="f in VIS_FIELDS" :key="f.key">
                  <td>{{ f.label }} <span class="mono type-label-sm" style="opacity:.6;">{{ f.key }}</span></td>
                  <td v-for="r in VIS_ROLES" :key="r" class="vis-cell">
                    <MdSwitch v-model="visRules[`${f.key}|${r}`]" :disabled="r === 'admin'" />
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="section__bar">
            <span class="type-label-sm" style="color:var(--md-on-surface-variant);">管理员字段恒可见</span>
            <MdButton variant="text" icon="refresh" :disabled="visSaving" @click="loadVisibility">Reload current rules</MdButton>
            <MdButton icon="save" :loading="visSaving" :disabled="visLoading || visVersion == null" @click="saveVisibility">保存规则</MdButton>
          </div>
        </div>

        <!-- ============ 转签 ============ -->
        <div v-else-if="tab === 'signoff'" class="section anim-fade">
          <MdButton variant="text" icon="refresh" :disabled="signSaving" @click="loadMatrix">Reload current matrix</MdButton>
          <div class="signoff-intro">
            <MdIcon name="gavel" :size="22" />
            <p class="type-body" style="margin:0;">
              推荐值（recommended）签字前不计入必需。转签后转为 business，存量实例按条件目录恢复必要性并触发重算（DEC-SHOP-05）。
            </p>
          </div>
          <StatePlaceholder v-if="matrixLoading" state="loading" />
          <StatePlaceholder v-else-if="!recommended.length" state="empty" title="暂无推荐值" message="所有规格矩阵值均已转签为业务定稿" />
          <template v-else>
            <div class="signoff-controls">
              <MdTextField v-model="signedBy" label="签字责任人（必填）" leading-icon="verified" dense />
              <MdTextField v-model="signReason" label="转签备注" leading-icon="notebook" dense />
            </div>
            <div class="table-card">
              <table class="data-table">
                <thead><tr><th style="width:36px;"></th><th>条件</th><th>业态</th><th>面积段</th><th>推荐标准值</th></tr></thead>
                <tbody>
                  <tr v-for="m in recommended" :key="m.id">
                    <td><MdCheckbox :model-value="signKeys.includes(m.condition_key)" @update:model-value="toggleSignKey(m.condition_key)" /></td>
                    <td>{{ catName(m.condition_key) }}</td>
                    <td class="type-label-sm">{{ m.business_format }}</td>
                    <td class="type-label-sm mono">{{ m.area_min }}~{{ m.area_max ?? '∞' }}</td>
                    <td class="mono">{{ m.standard_value }}{{ m.unit ? ' ' + m.unit : '' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="section__bar">
              <span class="type-label-sm" style="color:var(--md-on-surface-variant);">已选 {{ signKeys.length }} 项条件 · 共 {{ recKeys.length }} 类</span>
              <div style="display:flex;gap:8px;">
                <MdButton variant="outlined" icon="check_all" :loading="signSaving" @click="doSignOff(true)">全部转签</MdButton>
                <MdButton icon="gavel" :loading="signSaving" :disabled="!signKeys.length" @click="doSignOff(false)">转签所选</MdButton>
              </div>
            </div>
          </template>
        </div>

        <!-- ============ 目录 / 矩阵 ============ -->
        <div v-else-if="tab === 'catalog'" class="section anim-fade">
          <div class="catalog-grid">
            <div class="catalog-col">
              <div class="block-head type-label-lg"><MdIcon name="database" :size="18" /> 条件目录（{{ catalog.length }}）</div>
              <StatePlaceholder v-if="catLoading" state="loading" compact />
              <div v-else class="table-card catalog-scroll">
                <table class="data-table">
                  <thead><tr><th>条件</th><th>类型</th><th>算子</th><th>单位</th><th>默认必需</th></tr></thead>
                  <tbody>
                    <tr v-for="c in catalog" :key="c.condition_key">
                      <td>{{ c.condition_name }}</td>
                      <td class="type-label-sm">{{ c.value_type }}</td>
                      <td class="type-label-sm mono">{{ c.operator }}</td>
                      <td class="type-label-sm">{{ c.unit || '—' }}</td>
                      <td><MdIcon :name="c.required_default ? 'check_circle' : 'remove'" :size="16" :style="{ color: c.required_default ? 'var(--st-completed)' : 'var(--md-outline)' }" /></td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
            <div class="catalog-col">
              <div class="block-head type-label-lg">
                <MdIcon name="table" :size="18" /> 规格矩阵
                <MdSelect v-model="catFormat" label="业态" :options="[{ value: '', label: '全部业态' }, ...BUSINESS_FORMATS.map((f) => ({ value: f, label: f }))]" dense style="max-width:180px;margin-left:auto;" />
              </div>
              <div class="table-card catalog-scroll">
                <table class="data-table">
                  <thead><tr><th>业态</th><th>面积段</th><th>条件</th><th>标准值</th><th>来源</th></tr></thead>
                  <tbody>
                    <tr v-for="m in catMatrix.slice(0, 200)" :key="m.id">
                      <td class="type-label-sm">{{ m.business_format }}</td>
                      <td class="type-label-sm mono">{{ m.area_min }}~{{ m.area_max ?? '∞' }}</td>
                      <td class="type-label-sm">{{ catName(m.condition_key) }}</td>
                      <td class="mono type-label-sm">{{ m.standard_value }}</td>
                      <td><span :class="['src-chip', m.value_source === 'recommended' ? 'is-rec' : 'is-biz']">{{ m.value_source === 'recommended' ? '推荐' : '定稿' }}</span></td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
        <!-- Load on first entry and retain unstaged row edits across admin tabs. -->
        <KeepAlive>
          <RefreshPanel v-if="tab === 'refresh'" />
        </KeepAlive>
      </div>
    </div>

    <!-- 用户对话框 -->
    <MdDialog v-model="userOpen" :title="editingUser ? '编辑账号' : '新建账号'" icon="group" :loading="uSaving" max-width="520px">
      <div class="edit-form">
        <MdTextField v-model="uForm.username" label="账号" leading-icon="person" :disabled="!!editingUser" />
        <MdTextField v-model="uForm.name" label="姓名" leading-icon="label" />
        <MdSelect v-model="uForm.role" label="角色" :options="ROLES" />
        <div v-if="uForm.role === 'business_admin' || uForm.role === 'patrol'" class="layer-pick">
          <span class="type-label-sm" style="color:var(--md-on-surface-variant);">管辖图层</span>
          <div class="layer-pick__opts">
            <MdCheckbox v-for="l in LAYER_OPTS" :key="l.value" :model-value="uForm.managed_layers.includes(l.value)" :label="l.label" @update:model-value="toggleLayer(l.value)" />
          </div>
        </div>
        <div class="form-row">
          <MdSelect v-model="uForm.default_layer" label="默认图层" :options="[{ value: '', label: '自动' }, ...LAYER_OPTS]" />
          <MdSelect v-model="uForm.default_floor" label="默认楼层" :options="[{ value: '', label: '自动' }, ...FLOORS.map((f) => ({ value: f, label: f }))]" />
        </div>
        <MdTextField v-if="!editingUser" v-model="uForm.password" label="初始密码（≥8 位，首登须改）" leading-icon="key" type="password" />
        <MdTextField v-else v-model="uForm.reset_password" label="重置密码（留空不改）" leading-icon="key" type="password" />
        <MdSwitch v-if="editingUser" :model-value="uForm.status === 'active'" label="启用账号"
                  @update:model-value="uForm.status = $event ? 'active' : 'disabled'" />
        <p v-if="uError" class="form-error type-body">{{ uError }}</p>
      </div>
      <template #actions>
        <MdButton variant="text" @click="userOpen = false">取消</MdButton>
        <MdButton icon="save" :loading="uSaving" @click="saveUser">{{ editingUser ? '保存' : '创建' }}</MdButton>
      </template>
    </MdDialog>
  </div>
</template>

<style scoped>
.page { display: flex; flex-direction: column; height: 100%; overflow: hidden; }
.page__scroll { flex: 1; min-height: 0; overflow-y: auto; }
.page__container { max-width: 1180px; margin: 0 auto; padding: 24px 24px 64px; display: flex; flex-direction: column; gap: 20px; }
.page__title { margin: 0; color: var(--md-on-surface); }
.page__sub { margin: 4px 0 0; color: var(--md-on-surface-variant); }
.section { display: flex; flex-direction: column; gap: 16px; }
.section__bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.block-head { display: flex; align-items: center; gap: 8px; color: var(--md-on-surface); }

.table-card { border: 1px solid var(--md-outline-variant); border-radius: var(--shape-md); overflow: auto; background: var(--md-surface); }
.data-table { width: 100%; border-collapse: collapse; font-size: .8125rem; }
.data-table th { text-align: left; padding: 10px 12px; background: var(--md-surface-container); color: var(--md-on-surface-variant); font-weight: 600; white-space: nowrap; border-bottom: 1px solid var(--md-outline-variant); }
.data-table td { padding: 9px 12px; border-bottom: 1px solid var(--md-outline-variant); color: var(--md-on-surface); vertical-align: middle; }
.data-table tr:last-child td { border-bottom: none; }
.mono { font-family: var(--font-mono); }
.obj-id { display: block; opacity: .55; font-size: .6875rem; }
.row-actions { display: flex; gap: 2px; }
.role-chip { display: inline-flex; align-items: center; gap: 5px; padding: 2px 9px; border-radius: var(--shape-full); background: var(--md-secondary-container); color: var(--md-on-secondary-container); font-size: .75rem; }
.status-dot { display: inline-flex; align-items: center; gap: 5px; font-size: .75rem; font-weight: 600; }
.status-dot::before { content: ''; width: 8px; height: 8px; border-radius: var(--shape-full); }
.status-dot.is-active { color: var(--st-completed); }
.status-dot.is-active::before { background: var(--st-completed); }
.status-dot.is-disabled { color: var(--md-on-surface-variant); }
.status-dot.is-disabled::before { background: var(--md-outline); }
.pwd-flag { color: var(--st-warning); margin-left: 4px; }
.action-chip { padding: 2px 8px; border-radius: var(--shape-xs); background: var(--md-surface-container-high); color: var(--md-on-surface); font-size: .75rem; }

.filter-row { display: grid; grid-template-columns: 1fr 1fr 1fr auto; gap: 12px; align-items: start; }
.audit-detail td { background: var(--md-surface-container-low); padding: 12px 16px; }
.audit-reason { color: var(--md-on-surface-variant); font-style: italic; margin-bottom: 8px; }
.audit-diff { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.audit-col__head { display: block; color: var(--md-on-surface-variant); margin-bottom: 6px; font-weight: 600; }
.audit-fields { display: flex; flex-wrap: wrap; gap: 5px; }
.audit-field { padding: 2px 7px; border-radius: var(--shape-xs); background: var(--md-surface); font-size: .6875rem; font-family: var(--font-mono); }
.pager { display: flex; align-items: center; justify-content: center; gap: 12px; padding: 12px; }

.vis-table td.vis-cell { text-align: center; }
.signoff-intro { display: flex; gap: 12px; padding: 14px 16px; border-radius: var(--shape-md); background: var(--md-tertiary-container); color: var(--md-on-tertiary-container); }
.signoff-controls { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.src-chip { padding: 1px 7px; border-radius: var(--shape-xs); font-size: .6875rem; font-weight: 600; }
.src-chip.is-rec { background: var(--md-tertiary-container); color: var(--md-on-tertiary-container); }
.src-chip.is-biz { background: var(--st-completed-fill); color: var(--st-completed); }

.catalog-grid { display: grid; grid-template-columns: 1fr 1.3fr; gap: 20px; }
.catalog-col { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.catalog-scroll { max-height: 560px; }

.edit-form { display: flex; flex-direction: column; gap: 16px; }
.form-row { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.form-error { color: var(--md-error); margin: 0; }
.layer-pick { display: flex; flex-direction: column; gap: 8px; }
.layer-pick__opts { display: flex; flex-wrap: wrap; gap: 12px; }

@media (max-width: 900px) {
  .catalog-grid { grid-template-columns: 1fr; }
  .filter-row { grid-template-columns: 1fr 1fr; }
  .signoff-controls { grid-template-columns: 1fr; }
}
@media (max-width: 700px) {
  .page__container { padding: 16px 16px 48px; }
  .filter-row { grid-template-columns: 1fr; }
  .audit-diff { grid-template-columns: 1fr; }
}
</style>
