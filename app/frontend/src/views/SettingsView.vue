<script setup>
/* 个人设置（§9）：账户与权限 / 外观主题 / 工作区偏好（UX-05）/ 安全改密 / 项目参数 / 关于。
   偏好经 /users/me/preferences 持久化；主题本地存储；改密走 auth.changePassword（重签发 JWT）。 */
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { ROLE_META, LAYER_META, FLOORS } from '@/utils/states'
import { fmtDate, todayISO } from '@/utils/format'
import AppHeader from '@/components/AppHeader.vue'
import MdIcon from '@/components/md/MdIcon.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdTextField from '@/components/md/MdTextField.vue'
import MdSelect from '@/components/md/MdSelect.vue'
import MdChip from '@/components/md/MdChip.vue'
import StatePlaceholder from '@/components/workspace/StatePlaceholder.vue'

const auth = useAuthStore()
const ui = useUiStore()

/* ================= 导航 + 滚动监听 ================= */
const sections = [
  { id: 'account', label: '账户', icon: 'person' },
  { id: 'appearance', label: '外观', icon: 'palette' },
  { id: 'workspace', label: '工作区偏好', icon: 'tune' },
  { id: 'security', label: '安全', icon: 'shield' },
  { id: 'project', label: '项目', icon: 'flag' },
  { id: 'about', label: '关于', icon: 'info' },
]
const activeSection = ref('account')
const scrollEl = ref(null)
const sectionEls = {}
function bindSection(id) { return (el) => { if (el) sectionEls[id] = el } }
function goTo(id) {
  activeSection.value = id
  sectionEls[id]?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
let observer = null

/* ================= 账户 ================= */
const roleMeta = computed(() => ROLE_META[auth.role] || ROLE_META.viewer)
const managedLayerMeta = computed(() =>
  (auth.managedLayers || []).map((l) => ({ id: l, ...LAYER_META[l] })).filter((x) => x.name))
const layerScopeText = computed(() =>
  auth.isAdmin ? '全部图层（系统管理员）' : (managedLayerMeta.value.length ? '' : '无写入管辖（只读账号）'))
const permissions = computed(() => [
  { label: '查看地图与实时状态', ok: true },
  { label: '编辑业务数据（按管辖图层）', ok: auth.isAdmin || auth.isBiz || auth.isPatrol },
  { label: '导入 / 导出 Excel', ok: auth.canImport },
  { label: '系统管理（账号 / 审计 / 可见性）', ok: auth.isAdmin },
  { label: '可见品牌 / 租户 / 面积字段', ok: !auth.isViewer },
])

/* ================= 外观 ================= */
const themes = [
  { value: 'light', label: '浅色', icon: 'light_mode', desc: '明亮界面，适合日间办公' },
  { value: 'dark', label: '深色', icon: 'dark_mode', desc: '低亮度，适合夜间与弱光' },
  { value: 'system', label: '跟随系统', icon: 'brightness_auto', desc: '自动匹配操作系统外观' },
]
function setTheme(t) {
  ui.setTheme(t)
  ui.snack(`已切换为「${themes.find((x) => x.value === t).label}」主题`, { type: 'success', timeout: 1800 })
}

/* ================= 工作区偏好 ================= */
const LAYER_OPTS = Object.keys(LAYER_META).map((l) => ({ value: l, label: LAYER_META[l].name }))
const FLOOR_OPTS = FLOORS.map((f) => ({ value: f, label: f }))
const prefs = ref({ default_layer: '', default_floor: '' })
const prefsLoading = ref(false)
const prefsSaving = ref(false)
const prefsDirty = computed(() =>
  prefs.value.default_layer !== (auth.user?.default_layer || '') ||
  prefs.value.default_floor !== (auth.user?.default_floor || ''))
async function loadPrefs() {
  prefsLoading.value = true
  try {
    const res = await api.getPrefs()
    prefs.value = { default_layer: res.default_layer || '', default_floor: res.default_floor || '' }
  } catch (e) { ui.error(e.message) } finally { prefsLoading.value = false }
}
async function savePrefs() {
  prefsSaving.value = true
  try {
    // 空串表示「自动」（后端将 '' 归一为 None）；不可传 null（null 表示不修改）
    const res = await api.putPrefs({ default_layer: prefs.value.default_layer, default_floor: prefs.value.default_floor })
    if (auth.user) { auth.user.default_layer = res.default_layer; auth.user.default_floor = res.default_floor }
    ui.success('工作区偏好已保存')
  } catch (e) { ui.error(e.message) } finally { prefsSaving.value = false }
}

/* ================= 安全 / 改密 ================= */
const pwd = ref({ old: '', next: '', confirm: '' })
const pwdSaving = ref(false)
const pwdError = ref('')
const showOld = ref(false)
const showNext = ref(false)
const pwdScore = computed(() => {
  const p = pwd.value.next
  if (!p) return 0
  let s = 0
  if (p.length >= 8) s++
  if (p.length >= 12) s++
  if (/[a-z]/.test(p) && /[A-Z]/.test(p)) s++
  if (/\d/.test(p)) s++
  if (/[^A-Za-z0-9]/.test(p)) s++
  return Math.min(4, s)
})
const pwdStrengthLabel = computed(() => ['', '弱', '中', '强', '很强'][pwdScore.value])
const pwdStrengthColor = computed(() => ['', 'var(--st-delayed)', 'var(--st-warning)', 'var(--st-progress)', 'var(--st-completed)'][pwdScore.value])
async function changePassword() {
  pwdError.value = ''
  if (!pwd.value.old) { pwdError.value = '请输入原密码'; return }
  if (pwd.value.next.length < 8) { pwdError.value = '新密码至少 8 位'; return }
  if (pwd.value.next !== pwd.value.confirm) { pwdError.value = '两次输入的新密码不一致'; return }
  if (pwd.value.next === pwd.value.old) { pwdError.value = '新密码不能与原密码相同'; return }
  pwdSaving.value = true
  try {
    await auth.changePassword(pwd.value.old, pwd.value.next)
    ui.success('密码已更新，会话已重新签发')
    pwd.value = { old: '', next: '', confirm: '' }
  } catch (e) { pwdError.value = e.message } finally { pwdSaving.value = false }
}

/* ================= 项目 ================= */
const cfg = ref({})
const cfgLoading = ref(false)
async function loadConfig() {
  cfgLoading.value = true
  try { cfg.value = await api.projectConfig() } catch { /* 项目参数非关键 */ } finally { cfgLoading.value = false }
}
const daysToOpening = computed(() => {
  if (!cfg.value.opening_date) return null
  return Math.round((new Date(cfg.value.opening_date) - new Date(todayISO())) / 86400000)
})
const milestones = computed(() => {
  const m = cfg.value.milestones || {}
  const today = new Date(todayISO())
  return Object.entries(m)
    .map(([name, date]) => ({ name, date, days: Math.round((new Date(date) - today) / 86400000) }))
    .sort((a, b) => (a.date < b.date ? -1 : 1))
})
function milestoneTone(days) {
  if (days < 0) return 'is-past'
  if (days === 0) return 'is-today'
  if (days <= 14) return 'is-soon'
  return 'is-future'
}

/* ================= 关于 ================= */
const stack = ['Vue 3', 'Vite', 'Tailwind CSS', 'Pinia', 'FastAPI', 'SQLAlchemy 2', 'PostgreSQL 15', 'Material Design 3', 'Docker Compose']
const a11y = [
  { icon: 'palette', text: '状态以色彩 + 图标 + 文字三通道表达，不单独依赖颜色' },
  { icon: 'touch', text: '触控目标 ≥ 44px，移动端巡场闭环可单手操作' },
  { icon: 'progress', text: '尊重 prefers-reduced-motion，自动关闭非必要动效' },
  { icon: 'visibility', text: '字段可见性由服务端强制过滤，编号始终全员可见' },
]

onMounted(async () => {
  await Promise.all([loadPrefs(), loadConfig()])
  await nextTick()
  if (window.IntersectionObserver && scrollEl.value) {
    observer = new IntersectionObserver((entries) => {
      const vis = entries.filter((e) => e.isIntersecting)
        .sort((a, b) => b.intersectionRatio - a.intersectionRatio)
      if (vis[0]?.target?.dataset?.section) activeSection.value = vis[0].target.dataset.section
    }, { root: scrollEl.value, rootMargin: '-8% 0px -72% 0px', threshold: [0, 0.2, 0.5] })
    for (const el of Object.values(sectionEls)) observer.observe(el)
  }
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div class="page">
    <AppHeader />
    <div ref="scrollEl" class="page__scroll">
      <div class="settings">
        <!-- 侧边导航 -->
        <nav class="settings__nav">
          <button v-for="s in sections" :key="s.id" type="button"
                  :class="['snav', 'state-layer', { 'is-active': activeSection === s.id }]"
                  @click="goTo(s.id)">
            <MdIcon :name="s.icon" :size="20" />
            <span>{{ s.label }}</span>
          </button>
        </nav>

        <div class="settings__content">
          <!-- ============ 账户 ============ -->
          <section :ref="bindSection('account')" data-section="account" class="scard anim-fade">
            <header class="scard__head">
              <span class="scard__icon"><MdIcon name="person" :size="20" /></span>
              <div>
                <h2 class="scard__title type-title">账户</h2>
                <p class="scard__sub type-label-sm">当前登录身份与权限范围</p>
              </div>
            </header>
            <div class="scard__body">
              <div class="account">
                <span class="account__avatar"><MdIcon :name="roleMeta.icon" :size="30" /></span>
                <div class="account__id">
                  <span class="account__name type-title-lg">{{ auth.displayName }}</span>
                  <span class="account__user type-label mono">@{{ auth.user?.username }}</span>
                  <span class="role-chip"><MdIcon :name="roleMeta.icon" :size="14" /> {{ roleMeta.name }}</span>
                </div>
              </div>

              <div v-if="auth.mustChangePassword" class="pwd-banner">
                <MdIcon name="warning" :size="20" />
                <span class="type-body">首次登录须修改初始密码后方可正常使用全部功能。</span>
                <MdButton small variant="tonal" @click="goTo('security')">立即修改</MdButton>
              </div>

              <div class="field-block">
                <span class="field-block__label type-label">管辖图层</span>
                <div class="chip-row">
                  <MdChip v-for="l in managedLayerMeta" :key="l.id" :icon="l.icon" :label="l.name" small />
                  <span v-if="!managedLayerMeta.length" class="type-body muted">{{ layerScopeText }}</span>
                </div>
              </div>

              <div class="field-block">
                <span class="field-block__label type-label">权限范围</span>
                <ul class="perm-list">
                  <li v-for="p in permissions" :key="p.label">
                    <MdIcon :name="p.ok ? 'check_circle' : 'block'" :size="18"
                            :style="{ color: p.ok ? 'var(--st-completed)' : 'var(--md-outline)' }" />
                    <span :class="{ muted: !p.ok }">{{ p.label }}</span>
                  </li>
                </ul>
              </div>
            </div>
          </section>

          <!-- ============ 外观 ============ -->
          <section :ref="bindSection('appearance')" data-section="appearance" class="scard anim-fade">
            <header class="scard__head">
              <span class="scard__icon"><MdIcon name="palette" :size="20" /></span>
              <div>
                <h2 class="scard__title type-title">外观</h2>
                <p class="scard__sub type-label-sm">主题即时生效，并保存于本机</p>
              </div>
            </header>
            <div class="scard__body">
              <div class="theme-grid">
                <button v-for="t in themes" :key="t.value" type="button"
                        :class="['theme-tile', 'state-layer', { 'is-active': ui.theme === t.value }]"
                        :aria-pressed="ui.theme === t.value" @click="setTheme(t.value)">
                  <span v-if="ui.theme === t.value" class="theme-tile__check"><MdIcon name="check" :size="15" /></span>
                  <span class="tp" :class="`tp--${t.value}`">
                    <span class="tp__bar"><i class="tp__dot" /><i class="tp__dot" /><i class="tp__dot" /></span>
                    <span class="tp__body">
                      <span class="tp__side" />
                      <span class="tp__main">
                        <i class="tp__line tp__line--title" />
                        <i class="tp__line" />
                        <i class="tp__line tp__line--short" />
                        <span class="tp__cards"><i /><i /><i /></span>
                      </span>
                    </span>
                  </span>
                  <span class="theme-tile__meta">
                    <span class="theme-tile__name type-label-lg"><MdIcon :name="t.icon" :size="17" /> {{ t.label }}</span>
                    <span class="theme-tile__desc type-label-sm">{{ t.desc }}</span>
                  </span>
                </button>
              </div>
              <p class="hint type-label-sm"><MdIcon name="info" :size="15" /> 业务状态色（深红 / 红 / 黄 / 蓝 / 绿）在深浅主题下均保持语义一致。</p>
            </div>
          </section>

          <!-- ============ 工作区偏好 ============ -->
          <section :ref="bindSection('workspace')" data-section="workspace" class="scard anim-fade">
            <header class="scard__head">
              <span class="scard__icon"><MdIcon name="tune" :size="20" /></span>
              <div>
                <h2 class="scard__title type-title">工作区偏好</h2>
                <p class="scard__sub type-label-sm">登录后默认进入的图层与楼层</p>
              </div>
            </header>
            <div class="scard__body">
              <StatePlaceholder v-if="prefsLoading" state="loading" compact />
              <template v-else>
                <div class="form-row">
                  <MdSelect v-model="prefs.default_layer" label="默认图层"
                            :options="[{ value: '', label: '自动（按管辖图层）' }, ...LAYER_OPTS]" />
                  <MdSelect v-model="prefs.default_floor" label="默认楼层"
                            :options="[{ value: '', label: 'L1（默认）' }, ...FLOOR_OPTS]" />
                </div>
                <div class="pref-note">
                  <MdIcon name="info" :size="18" />
                  <p class="type-body">默认图层优先级（UX-05）：<b>个人偏好</b> &gt; 负责图层首项 &gt; 全局 TC。设为「自动」即回退到该优先级。</p>
                </div>
                <div class="scard__actions">
                  <span class="type-label-sm muted">{{ prefsDirty ? '有未保存的更改' : '已与服务器同步' }}</span>
                  <MdButton icon="save" :loading="prefsSaving" :disabled="!prefsDirty" @click="savePrefs">保存偏好</MdButton>
                </div>
              </template>
            </div>
          </section>

          <!-- ============ 安全 ============ -->
          <section :ref="bindSection('security')" data-section="security" class="scard anim-fade">
            <header class="scard__head">
              <span class="scard__icon"><MdIcon name="shield" :size="20" /></span>
              <div>
                <h2 class="scard__title type-title">安全</h2>
                <p class="scard__sub type-label-sm">修改登录密码 · 会话有效期 8 小时</p>
              </div>
            </header>
            <div class="scard__body">
              <div class="pwd-form">
                <MdTextField v-model="pwd.old" :type="showOld ? 'text' : 'password'" label="原密码" leading-icon="lock"
                             :trailing-icon="showOld ? 'visibility_off' : 'visibility'" @trailing-click="showOld = !showOld" />
                <MdTextField v-model="pwd.next" :type="showNext ? 'text' : 'password'" label="新密码（≥8 位）" leading-icon="key"
                             :trailing-icon="showNext ? 'visibility_off' : 'visibility'" @trailing-click="showNext = !showNext" />
                <div v-if="pwd.next" class="strength">
                  <div class="strength__bars">
                    <i v-for="n in 4" :key="n" :class="{ 'is-on': pwdScore >= n }" :style="pwdScore >= n ? { background: pwdStrengthColor } : null" />
                  </div>
                  <span class="type-label-sm" :style="{ color: pwdStrengthColor }">强度：{{ pwdStrengthLabel }}</span>
                </div>
                <MdTextField v-model="pwd.confirm" :type="showNext ? 'text' : 'password'" label="确认新密码" leading-icon="check_circle"
                             :error="pwd.confirm && pwd.confirm !== pwd.next ? '两次输入不一致' : ''" />
                <p v-if="pwdError" class="form-error type-body"><MdIcon name="error" :size="17" /> {{ pwdError }}</p>
                <div class="scard__actions">
                  <span class="type-label-sm muted">改密成功后将重新签发会话令牌</span>
                  <MdButton icon="lock" :loading="pwdSaving" @click="changePassword">更新密码</MdButton>
                </div>
              </div>
            </div>
          </section>

          <!-- ============ 项目 ============ -->
          <section :ref="bindSection('project')" data-section="project" class="scard anim-fade">
            <header class="scard__head">
              <span class="scard__icon"><MdIcon name="flag" :size="20" /></span>
              <div>
                <h2 class="scard__title type-title">项目</h2>
                <p class="scard__sub type-label-sm">开业目标与关键里程碑（只读）</p>
              </div>
            </header>
            <div class="scard__body">
              <StatePlaceholder v-if="cfgLoading" state="loading" compact />
              <template v-else>
                <div class="project-hero">
                  <div class="project-hero__name">
                    <span class="type-title-lg">{{ cfg.project_name || '川师南商业项目' }}</span>
                    <span class="type-label-sm muted">店铺区域 MVP · L1 / B1 · 97 个编码铺位</span>
                  </div>
                  <div class="countdown-big" :class="{ 'is-open': daysToOpening != null && daysToOpening < 0 }">
                    <MdIcon name="flag" :size="22" />
                    <template v-if="daysToOpening == null"><span class="countdown-big__num">—</span></template>
                    <template v-else-if="daysToOpening < 0">
                      <span class="countdown-big__num">{{ -daysToOpening }}</span>
                      <span class="countdown-big__label">已开业 · 天</span>
                    </template>
                    <template v-else>
                      <span class="countdown-big__num">{{ daysToOpening }}</span>
                      <span class="countdown-big__label">距开业日 · 天</span>
                    </template>
                  </div>
                </div>
                <div class="opening-row type-label">
                  <MdIcon name="calendar" :size="16" /> 开业目标日：<b class="mono">{{ fmtDate(cfg.opening_date) }}</b>
                </div>
                <div v-if="milestones.length" class="milestones">
                  <span class="field-block__label type-label">关键里程碑</span>
                  <ul class="ms-list">
                    <li v-for="m in milestones" :key="m.name" :class="['ms', milestoneTone(m.days)]">
                      <span class="ms__dot" />
                      <span class="ms__name type-body">{{ m.name }}</span>
                      <span class="ms__date type-label-sm mono">{{ fmtDate(m.date) }}</span>
                      <span class="ms__rel type-label-sm">
                        {{ m.days < 0 ? `已过 ${-m.days} 天` : m.days === 0 ? '今日' : `剩余 ${m.days} 天` }}
                      </span>
                    </li>
                  </ul>
                </div>
              </template>
            </div>
          </section>

          <!-- ============ 关于 ============ -->
          <section :ref="bindSection('about')" data-section="about" class="scard anim-fade">
            <header class="scard__head">
              <span class="scard__icon"><MdIcon name="info" :size="20" /></span>
              <div>
                <h2 class="scard__title type-title">关于</h2>
                <p class="scard__sub type-label-sm">版本 · 技术栈 · 部署与可访问性</p>
              </div>
            </header>
            <div class="scard__body">
              <div class="about-hero">
                <span class="about-hero__logo"><MdIcon name="domain" :size="28" /></span>
                <div>
                  <span class="type-title">筹开空间数字化平台</span>
                  <span class="ver-chip">MVP v1.0</span>
                  <p class="type-body muted" style="margin:6px 0 0;">购物中心开业筹备期 · 店铺区域空间数字化管理。今日实时口径，事实驱动开业风险。</p>
                </div>
              </div>
              <div class="field-block">
                <span class="field-block__label type-label">技术栈</span>
                <div class="chip-row">
                  <MdChip v-for="s in stack" :key="s" :label="s" small outlined />
                </div>
              </div>
              <div class="field-block">
                <span class="field-block__label type-label">部署</span>
                <p class="type-body muted" style="margin:0;">内网 docker-compose 三服务（反向代理 / API / PostgreSQL），运行时无外网依赖。</p>
              </div>
              <div class="field-block">
                <span class="field-block__label type-label">可访问性</span>
                <ul class="a11y-list">
                  <li v-for="a in a11y" :key="a.text"><MdIcon :name="a.icon" :size="18" /><span class="type-body">{{ a.text }}</span></li>
                </ul>
              </div>
            </div>
          </section>

          <footer class="settings__foot type-label-sm">川师南商业 · 筹开空间数字化平台 · Material Design 3</footer>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.page { display: flex; flex-direction: column; height: 100%; overflow: hidden; }
.page__scroll { flex: 1; min-height: 0; overflow-y: auto; }
.settings { display: grid; grid-template-columns: 220px minmax(0, 1fr); gap: 28px; max-width: 1080px; margin: 0 auto; padding: 28px 24px 72px; align-items: start; }

/* 侧边导航 */
.settings__nav { position: sticky; top: 0; display: flex; flex-direction: column; gap: 4px; padding: 8px; border-radius: var(--shape-lg); background: var(--md-surface-container-low); border: 1px solid var(--md-outline-variant); }
.snav { display: flex; align-items: center; gap: 12px; height: 44px; padding: 0 14px; border: none; border-radius: var(--shape-full); background: transparent; color: var(--md-on-surface-variant); font-size: .875rem; font-weight: 500; cursor: pointer; text-align: left; }
.snav.is-active { background: var(--md-secondary-container); color: var(--md-on-secondary-container); }

.settings__content { display: flex; flex-direction: column; gap: 20px; min-width: 0; }
.settings__foot { text-align: center; color: var(--md-on-surface-variant); opacity: .7; padding: 8px 0; }

/* 卡片 */
.scard { border: 1px solid var(--md-outline-variant); border-radius: var(--shape-lg); background: var(--md-surface); overflow: hidden; scroll-margin-top: 12px; }
.scard__head { display: flex; align-items: center; gap: 14px; padding: 18px 20px; border-bottom: 1px solid var(--md-outline-variant); background: var(--md-surface-container-low); }
.scard__icon { display: flex; align-items: center; justify-content: center; width: 40px; height: 40px; border-radius: var(--shape-md); background: var(--md-primary-container); color: var(--md-on-primary-container); flex-shrink: 0; }
.scard__title { margin: 0; color: var(--md-on-surface); }
.scard__sub { margin: 2px 0 0; color: var(--md-on-surface-variant); }
.scard__body { padding: 20px; display: flex; flex-direction: column; gap: 20px; }
.scard__actions { display: flex; align-items: center; justify-content: space-between; gap: 12px; }

.field-block { display: flex; flex-direction: column; gap: 10px; }
.field-block__label { color: var(--md-on-surface-variant); font-weight: 600; }
.chip-row { display: flex; flex-wrap: wrap; gap: 8px; }
.muted { color: var(--md-on-surface-variant); }
.mono { font-family: var(--font-mono); }
.hint { display: flex; align-items: center; gap: 7px; margin: 0; color: var(--md-on-surface-variant); }

/* 账户 */
.account { display: flex; align-items: center; gap: 16px; }
.account__avatar { display: flex; align-items: center; justify-content: center; width: 64px; height: 64px; border-radius: var(--shape-lg); background: linear-gradient(135deg, #0b57d0, #6ea8fe); color: #fff; flex-shrink: 0; box-shadow: var(--elev-1); }
.account__id { display: flex; flex-direction: column; gap: 4px; align-items: flex-start; }
.account__name { color: var(--md-on-surface); }
.account__user { color: var(--md-on-surface-variant); }
.role-chip { display: inline-flex; align-items: center; gap: 5px; padding: 3px 10px; border-radius: var(--shape-full); background: var(--md-secondary-container); color: var(--md-on-secondary-container); font-size: .75rem; font-weight: 600; }
.pwd-banner { display: flex; align-items: center; gap: 12px; padding: 12px 16px; border-radius: var(--shape-md); background: var(--md-error-container); color: var(--md-on-error-container); }
.pwd-banner span { flex: 1; }
.perm-list { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 10px 20px; }
.perm-list li { display: flex; align-items: center; gap: 9px; font-size: .875rem; color: var(--md-on-surface); }

/* 主题预览 */
.theme-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; }
.theme-tile { position: relative; display: flex; flex-direction: column; gap: 12px; padding: 12px; border: 2px solid var(--md-outline-variant); border-radius: var(--shape-md); background: var(--md-surface); cursor: pointer; text-align: left; transition: border-color var(--motion-short) var(--motion-easing), box-shadow var(--motion-short) var(--motion-easing); }
.theme-tile.is-active { border-color: var(--md-primary); box-shadow: var(--elev-1); }
.theme-tile__check { position: absolute; top: 8px; right: 8px; z-index: 2; display: flex; align-items: center; justify-content: center; width: 22px; height: 22px; border-radius: var(--shape-full); background: var(--md-primary); color: var(--md-on-primary); }
.theme-tile__meta { display: flex; flex-direction: column; gap: 3px; }
.theme-tile__name { display: flex; align-items: center; gap: 7px; color: var(--md-on-surface); }
.theme-tile__desc { color: var(--md-on-surface-variant); }
.tp { display: block; border-radius: var(--shape-sm); overflow: hidden; border: 1px solid rgba(128,128,128,.25); }
.tp__bar { display: flex; gap: 4px; padding: 6px 8px; background: var(--tp-bar); }
.tp__dot { width: 6px; height: 6px; border-radius: 50%; background: var(--tp-line); }
.tp__body { display: flex; gap: 6px; padding: 8px; height: 88px; background: var(--tp-bg); }
.tp__side { width: 26%; border-radius: 4px; background: var(--tp-side); }
.tp__main { flex: 1; display: flex; flex-direction: column; gap: 5px; }
.tp__line { height: 6px; border-radius: 3px; background: var(--tp-line); }
.tp__line--title { width: 55%; height: 8px; background: var(--tp-accent); }
.tp__line--short { width: 72%; }
.tp__cards { display: flex; gap: 5px; margin-top: auto; }
.tp__cards i { flex: 1; height: 22px; border-radius: 4px; background: var(--tp-card); }
.tp__cards i:first-child { background: var(--tp-accent); opacity: .85; }
.tp--light { --tp-bg: #f8fafd; --tp-side: #e9eef6; --tp-line: #c4cfe0; --tp-accent: #0b57d0; --tp-card: #eaddff; --tp-bar: #dde3ea; }
.tp--dark { --tp-bg: #1b1b1f; --tp-side: #26262b; --tp-line: #44474e; --tp-accent: #a8c7fa; --tp-card: #4a4458; --tp-bar: #2f2f34; }
.tp--system { --tp-bg: linear-gradient(100deg, #f8fafd 0 48%, #1b1b1f 52% 100%); --tp-side: rgba(128,128,128,.28); --tp-line: rgba(128,128,128,.5); --tp-accent: #7cacf8; --tp-card: rgba(128,128,128,.32); --tp-bar: rgba(128,128,128,.3); }

/* 表单 */
.form-row { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.pref-note { display: flex; gap: 11px; padding: 13px 16px; border-radius: var(--shape-md); background: var(--md-surface-container); color: var(--md-on-surface-variant); }
.pref-note p { margin: 0; }
.pref-note b { color: var(--md-on-surface); }
.pwd-form { display: flex; flex-direction: column; gap: 16px; max-width: 460px; }
.strength { display: flex; align-items: center; gap: 12px; margin-top: -6px; }
.strength__bars { display: flex; gap: 5px; flex: 1; max-width: 200px; }
.strength__bars i { flex: 1; height: 5px; border-radius: 3px; background: var(--md-surface-container-highest); transition: background var(--motion-short) var(--motion-easing); }
.form-error { display: flex; align-items: center; gap: 7px; margin: 0; color: var(--md-error); }

/* 项目 */
.project-hero { display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.project-hero__name { display: flex; flex-direction: column; gap: 4px; }
.countdown-big { display: inline-flex; align-items: baseline; gap: 8px; padding: 12px 20px; border-radius: var(--shape-lg); background: var(--md-tertiary-container); color: var(--md-on-tertiary-container); }
.countdown-big.is-open { background: var(--st-completed-fill); color: var(--st-completed); }
.countdown-big__num { font-size: 2.25rem; font-weight: 700; line-height: 1; font-variant-numeric: tabular-nums; }
.countdown-big__label { font-size: .8125rem; font-weight: 600; }
.opening-row { display: flex; align-items: center; gap: 8px; color: var(--md-on-surface-variant); }
.milestones { display: flex; flex-direction: column; gap: 10px; }
.ms-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.ms { display: grid; grid-template-columns: 16px 1fr auto auto; align-items: center; gap: 12px; padding: 10px 4px; border-bottom: 1px solid var(--md-outline-variant); }
.ms:last-child { border-bottom: none; }
.ms__dot { width: 11px; height: 11px; border-radius: 50%; background: var(--md-outline); justify-self: center; }
.ms.is-past .ms__dot { background: var(--st-completed); }
.ms.is-today .ms__dot { background: var(--st-warning); box-shadow: 0 0 0 4px var(--st-warning-fill); }
.ms.is-soon .ms__dot { background: var(--st-progress); }
.ms__name { color: var(--md-on-surface); }
.ms__date { color: var(--md-on-surface-variant); }
.ms__rel { color: var(--md-on-surface-variant); min-width: 78px; text-align: right; }
.ms.is-past .ms__rel { color: var(--st-completed); }
.ms.is-today .ms__rel { color: var(--st-warning); font-weight: 600; }

/* 关于 */
.about-hero { display: flex; align-items: flex-start; gap: 16px; }
.about-hero__logo { display: flex; align-items: center; justify-content: center; width: 56px; height: 56px; border-radius: var(--shape-md); background: var(--md-primary); color: var(--md-on-primary); flex-shrink: 0; }
.ver-chip { display: inline-block; margin-left: 10px; padding: 2px 9px; border-radius: var(--shape-full); background: var(--md-primary-container); color: var(--md-on-primary-container); font-size: .75rem; font-weight: 600; vertical-align: middle; }
.a11y-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 11px; }
.a11y-list li { display: flex; align-items: center; gap: 11px; color: var(--md-on-surface-variant); }
.a11y-list .md-icon { color: var(--md-primary); }

@media (max-width: 900px) {
  .settings { grid-template-columns: 1fr; gap: 16px; padding: 16px 16px 56px; }
  .settings__nav { position: sticky; top: 0; z-index: 5; flex-direction: row; overflow-x: auto; scrollbar-width: none; border-radius: var(--shape-md); }
  .settings__nav::-webkit-scrollbar { display: none; }
  .snav { flex-shrink: 0; height: 40px; }
  .theme-grid { grid-template-columns: 1fr; }
  .perm-list { grid-template-columns: 1fr; }
}
@media (max-width: 600px) {
  .form-row { grid-template-columns: 1fr; }
  .scard__body { padding: 16px; }
  .ms { grid-template-columns: 14px 1fr auto; }
  .ms__date { display: none; }
  .countdown-big__num { font-size: 1.75rem; }
}
</style>
