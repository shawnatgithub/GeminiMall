<script setup>
/* MD3 顶部应用栏：品牌 / 导航 / 开业倒计时牌（FR-6）/ 主题切换 / 用户菜单。 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { useMapStore } from '@/stores/map'
import { api } from '@/api/client'
import { ROLE_META } from '@/utils/states'
import MdIcon from '@/components/md/MdIcon.vue'
import MdIconButton from '@/components/md/MdIconButton.vue'
import MdMenu from '@/components/md/MdMenu.vue'
import MdButton from '@/components/md/MdButton.vue'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()
const ui = useUiStore()
const map = useMapStore()
const days = ref(null)
const opening = ref(null)

const nav = computed(() => {
  const items = [{ name: 'workspace', label: '工作台', icon: 'map' }]
  if (auth.canImport) items.push({ name: 'import-export', label: '导入导出', icon: 'swap' })
  if (auth.isAdmin) items.push({ name: 'admin', label: '管理', icon: 'admin_panel_settings' })
  items.push({ name: 'settings', label: '设置', icon: 'settings' })
  return items
})
const roleMeta = computed(() => ROLE_META[auth.role] || ROLE_META.viewer)
const themeIcon = computed(() => ({ light: 'light_mode', dark: 'dark_mode', system: 'brightness_auto' }[ui.theme]))
const themeLabel = computed(() => ({ light: '浅色', dark: '深色', system: '跟随系统' }[ui.theme]))

const userItems = computed(() => [
  { label: '个人设置', icon: 'settings', value: 'settings' },
  { label: `主题：${themeLabel.value}`, icon: themeIcon.value, value: 'theme' },
  { divider: true },
  { label: '退出登录', icon: 'logout', value: 'logout', danger: true },
])

function cycleTheme() {
  const order = ['system', 'light', 'dark']
  ui.setTheme(order[(order.indexOf(ui.theme) + 1) % order.length])
}
async function onUserAction(v) {
  if (v === 'settings') router.push({ name: 'settings' })
  else if (v === 'theme') cycleTheme()
  else if (v === 'logout') { await auth.logout(); router.replace({ name: 'login' }) }
}
async function loadCountdown() {
  if (map.daysToOpening != null) { days.value = map.daysToOpening; opening.value = map.openingDate; return }
  try {
    const cfg = await api.projectConfig()
    opening.value = cfg.opening_date
    if (cfg.opening_date) {
      const today = new Date(new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' }))
      days.value = Math.round((new Date(cfg.opening_date) - today) / 86400000)
    }
  } catch { /* 倒计时非关键 */ }
}
/* 首登改密完成前不请求 project-config（避免 403）。 */
onMounted(() => { if (!auth.mustChangePassword) loadCountdown() })
watch(() => auth.mustChangePassword, (v) => { if (!v) loadCountdown() })
</script>

<template>
  <header class="app-bar">
    <div class="app-bar__brand" @click="router.push({ name: 'workspace' })">
      <span class="app-bar__logo"><MdIcon name="domain" :size="26" /></span>
      <span class="app-bar__titles">
        <span class="app-bar__title type-title">筹开空间数字化平台</span>
        <span class="app-bar__subtitle type-label-sm">店铺区域 MVP · 川师南商业</span>
      </span>
    </div>

    <nav class="app-bar__nav">
      <router-link v-for="n in nav" :key="n.name" :to="{ name: n.name }"
                   :class="['app-bar__link', 'state-layer', { 'is-active': route.name === n.name }]">
        <MdIcon :name="n.icon" :size="20" />
        <span>{{ n.label }}</span>
      </router-link>
    </nav>

    <div class="app-bar__spacer" />

    <div v-if="days != null" class="countdown" :title="`开业日 ${opening}`">
      <MdIcon name="flag" :size="18" />
      <span class="countdown__num">{{ days }}</span>
      <span class="countdown__label">距开业日 · 天</span>
    </div>

    <MdIconButton :icon="themeIcon" :title="`主题：${themeLabel}`" @click="cycleTheme" />

    <MdMenu :items="userItems" @select="onUserAction">
      <template #trigger>
        <button type="button" class="user-chip state-layer">
          <span class="user-chip__avatar"><MdIcon :name="roleMeta.icon" :size="20" /></span>
          <span class="user-chip__meta">
            <span class="user-chip__name type-label-lg">{{ auth.displayName }}</span>
            <span class="user-chip__role type-label-sm">{{ roleMeta.name }}</span>
          </span>
          <MdIcon name="chevron_down" :size="18" />
        </button>
      </template>
    </MdMenu>
  </header>
</template>

<style scoped>
.app-bar { display: flex; align-items: center; gap: 12px; height: 64px; padding: 0 16px; background: var(--md-surface-container); border-bottom: 1px solid var(--md-outline-variant); flex-shrink: 0; z-index: 50; }
.app-bar__brand { display: flex; align-items: center; gap: 12px; cursor: pointer; padding-right: 8px; }
.app-bar__logo { display: flex; align-items: center; justify-content: center; width: 40px; height: 40px; border-radius: var(--shape-md); background: var(--md-primary); color: var(--md-on-primary); }
.app-bar__titles { display: flex; flex-direction: column; line-height: 1.2; }
.app-bar__title { color: var(--md-on-surface); }
.app-bar__subtitle { color: var(--md-on-surface-variant); }
.app-bar__nav { display: flex; align-items: center; gap: 4px; }
.app-bar__link { display: inline-flex; align-items: center; gap: 8px; height: 40px; padding: 0 16px; border-radius: var(--shape-full); color: var(--md-on-surface-variant); text-decoration: none; font-size: .875rem; font-weight: 500; }
.app-bar__link.is-active { background: var(--md-secondary-container); color: var(--md-on-secondary-container); }
.app-bar__spacer { flex: 1; }
.countdown { display: inline-flex; align-items: center; gap: 6px; height: 40px; padding: 0 14px; border-radius: var(--shape-full); background: var(--md-tertiary-container); color: var(--md-on-tertiary-container); }
.countdown__num { font-size: 1.25rem; font-weight: 700; font-variant-numeric: tabular-nums; }
.countdown__label { font-size: .75rem; font-weight: 500; }
.user-chip { display: inline-flex; align-items: center; gap: 10px; height: 48px; padding: 0 10px 0 6px; border: none; background: transparent; border-radius: var(--shape-full); color: var(--md-on-surface); }
.user-chip__avatar { display: flex; align-items: center; justify-content: center; width: 36px; height: 36px; border-radius: var(--shape-full); background: var(--md-primary-container); color: var(--md-on-primary-container); }
.user-chip__meta { display: flex; flex-direction: column; align-items: flex-start; line-height: 1.2; }
.user-chip__name { color: var(--md-on-surface); }
.user-chip__role { color: var(--md-on-surface-variant); }
@media (max-width: 1100px) {
  .app-bar__titles, .app-bar__link span, .countdown__label, .user-chip__meta { display: none; }
  .app-bar__link { padding: 0 12px; }
}
@media (max-width: 700px) {
  .app-bar { height: 56px; padding: 0 8px; gap: 4px; }
  .app-bar__nav { display: none; }
  .countdown { padding: 0 10px; }
}
</style>