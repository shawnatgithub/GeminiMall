<script setup>
/* 工作区编排（FR-12.1 响应式三列）：
   ≥1280 三列（左 300 可收为 60 图标栏 / 中地图 / 右 380 可收起）；
   992–1279 左图标栏 + 右抽屉；<992 全屏地图 + 底部 Sheet + 全屏详情。
   右列三态：空选统计 / 单选详情 / 多选矩阵。目录 locate → 地图 fitSelection。 */
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { useMapStore } from '@/stores/map'
import { useCollaborationStore } from '@/stores/collaboration'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { LAYER_ORDER, LAYER_META } from '@/utils/states'
import AppHeader from '@/components/AppHeader.vue'
import MdIcon from '@/components/md/MdIcon.vue'
import MdIconButton from '@/components/md/MdIconButton.vue'
import DirectoryPanel from '@/components/workspace/DirectoryPanel.vue'
import MapCanvas from '@/components/workspace/MapCanvas.vue'
import RightPanel from '@/components/workspace/RightPanel.vue'
import MobileSheet from '@/components/workspace/MobileSheet.vue'

const map = useMapStore()
const collaboration = useCollaborationStore()
const auth = useAuthStore()
const ui = useUiStore()

const mapCanvas = ref(null)
const leftDrawer = ref(false)     // 平板左抽屉
const rightDrawer = ref(false)    // 平板右抽屉

const layerIcons = computed(() => LAYER_ORDER.map((id) => ({ id, ...LAYER_META[id] })))
const showDesktopRight = computed(() => ui.isDesktop && !map.rightCollapsed)
const showMobileDetail = computed(() => ui.isMobile && map.selectionMode !== 'empty' && !map.selectMode)
/* 首登强制改密完成前不挂载数据层（避免后台 403 / 底图加载失败）。 */
const unlocked = computed(() => auth.isAuthenticated && !auth.mustChangePassword)

function locate(uid) {
  mapCanvas.value?.fitSelection(uid ? [uid] : null)
  if (ui.isMobile) ui.setSheet('peek')
}
function refresh() { map.refresh() }

/* 平板：选中后自动展开右抽屉 */
watch(() => map.selectionMode, (m) => {
  if (ui.isTablet && m !== 'empty') rightDrawer.value = true
})
/* 移动端：选中后收起 Sheet 让位详情 */
watch(() => map.selectionMode, (m) => {
  if (ui.isMobile && m !== 'empty' && !map.selectMode) ui.setSheet('peek')
})

watch(unlocked, (value) => {
  if (!value) { collaboration.stop(); return }
  map.layer = auth.defaultLayer; map.floor = auth.defaultFloor
  map.mapStatus = 'loading'
  map.loadSvg(map.floor).catch(() => {})
  collaboration.start({ revalidate: () => auth.restore() })
}, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => collaboration.stop())
</script>

<template>
  <div class="workspace">
    <AppHeader />

    <div v-if="unlocked" class="workspace__body">
      <!-- ===== 左列（桌面/平板） ===== -->
      <aside v-if="!ui.isMobile" :class="['left', { 'is-rail': map.leftCollapsed || ui.isTablet }]">
        <!-- 图标栏（收起态 / 平板） -->
        <div v-if="map.leftCollapsed || ui.isTablet" class="rail">
          <MdIconButton :icon="map.leftCollapsed ? 'chevron_right' : 'menu'" title="展开目录"
                        @click="ui.isTablet ? (leftDrawer = true) : (map.leftCollapsed = false)" />
          <div class="rail__layers">
            <button v-for="l in layerIcons" :key="l.id" type="button"
                    :class="['rail__layer', 'state-layer', { 'is-active': map.layer === l.id }]"
                    :title="l.name" @click="map.setLayer(l.id)">
              <MdIcon :name="l.icon" :size="22" />
            </button>
          </div>
          <span class="rail__spacer" />
          <MdIconButton icon="insights" title="统计/详情" @click="ui.isTablet ? (rightDrawer = true) : (map.rightCollapsed = false)" />
        </div>
        <!-- 完整目录（桌面展开态） -->
        <div v-else class="left__full">
          <div class="left__collapse">
            <span class="type-label-sm" style="color:var(--md-on-surface-variant);">铺位目录</span>
            <MdIconButton icon="chevron_left" :size="18" title="收起目录" @click="map.leftCollapsed = true" />
          </div>
          <DirectoryPanel @locate="locate" />
        </div>
      </aside>

      <!-- ===== 中列：地图 ===== -->
      <main class="center">
        <MapCanvas ref="mapCanvas" @select="locate" />

        <!-- 顶部工具条 -->
        <div class="center__toolbar">
          <span v-if="collaboration.status !== 'live'" class="stale-chip type-label-sm" role="status">
            {{ collaboration.status === 'connecting' ? 'Synchronizing…' : 'Disconnected — reconnecting…' }}
          </span>
          <button v-if="map.mapStatus === 'stale'" type="button" class="stale-chip type-label-sm" @click="refresh">
            <MdIcon name="schedule" :size="14" /> 数据可能过期 · 点击刷新
          </button>
          <span class="center__spacer" />
          <span v-if="map.selectionMode === 'multi'" class="sel-chip type-label-sm">
            <MdIcon name="select_all" :size="14" /> 已选 {{ map.multiUids.length }}
          </span>
          <MdIconButton icon="refresh" :size="20" title="刷新状态" :disabled="map.mapStatus === 'loading'" @click="refresh" />
          <MdIconButton v-if="ui.isDesktop" :icon="map.rightCollapsed ? 'chevron_left' : 'chevron_right'"
                        :size="20" :title="map.rightCollapsed ? '展开右栏' : '收起右栏'"
                        @click="map.rightCollapsed = !map.rightCollapsed" />
          <MdIconButton v-if="ui.isTablet" icon="insights" :size="20" title="统计/详情" @click="rightDrawer = true" />
        </div>
      </main>

      <!-- ===== 右列（桌面内联） ===== -->
      <aside v-if="showDesktopRight" class="right">
        <RightPanel @locate="locate" @close="map.clearSelection()" />
      </aside>
    </div>

    <!-- ===== 平板左抽屉 ===== -->
    <Transition name="drawer-left">
      <div v-if="ui.isTablet && leftDrawer" class="drawer-scrim" @click.self="leftDrawer = false">
        <aside class="drawer drawer--left">
          <div class="drawer__head">
            <span class="type-title">铺位目录</span>
            <MdIconButton icon="close" title="关闭" @click="leftDrawer = false" />
          </div>
          <DirectoryPanel @locate="(u) => { locate(u); leftDrawer = false }" />
        </aside>
      </div>
    </Transition>

    <!-- ===== 平板右抽屉 ===== -->
    <Transition name="drawer-right">
      <div v-if="ui.isTablet && rightDrawer" class="drawer-scrim" @click.self="rightDrawer = false">
        <aside class="drawer drawer--right">
          <div class="drawer__head">
            <span class="type-title">{{ map.selectionMode === 'multi' ? '完成矩阵' : map.selectionMode === 'single' ? '铺位详情' : '全局统计' }}</span>
            <MdIconButton icon="close" title="关闭" @click="rightDrawer = false" />
          </div>
          <RightPanel @locate="locate" @close="map.clearSelection()" />
        </aside>
      </div>
    </Transition>

    <!-- ===== 移动端 ===== -->
    <template v-if="ui.isMobile && unlocked">
      <MobileSheet v-show="!showMobileDetail" @locate="locate" />
      <Transition name="mobile-detail">
        <div v-if="showMobileDetail" class="mobile-detail">
          <RightPanel @locate="locate" @close="map.clearSelection()" />
        </div>
      </Transition>
    </template>
  </div>
</template>

<style scoped>
.workspace { display: flex; flex-direction: column; height: 100%; overflow: hidden; }
.workspace__body { flex: 1; min-height: 0; display: flex; position: relative; }

/* 左列 */
.left { flex-shrink: 0; width: 300px; border-right: 1px solid var(--md-outline-variant); background: var(--md-surface); display: flex; flex-direction: column; min-height: 0; transition: width var(--motion-medium) var(--motion-easing); }
.left.is-rail { width: 60px; }
.left__full { display: flex; flex-direction: column; height: 100%; min-height: 0; }
.left__collapse { display: flex; align-items: center; justify-content: space-between; padding: 6px 8px 0 16px; }
.rail { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 10px 0; height: 100%; }
.rail__layers { display: flex; flex-direction: column; gap: 6px; margin-top: 6px; }
.rail__layer { display: flex; align-items: center; justify-content: center; width: 44px; height: 44px; border: none; border-radius: var(--shape-md); background: transparent; color: var(--md-on-surface-variant); }
.rail__layer.is-active { background: var(--md-secondary-container); color: var(--md-on-secondary-container); }
.rail__spacer { flex: 1; }

/* 中列 */
.center { flex: 1; min-width: 0; position: relative; }
.center__toolbar { position: absolute; top: 16px; left: 50%; transform: translateX(-50%); display: flex; align-items: center; gap: 6px; padding: 4px 8px; background: var(--md-surface-container); border-radius: var(--shape-full); box-shadow: var(--elev-2); max-width: calc(100% - 200px); }
.center__spacer { flex: 1; min-width: 8px; }
.stale-chip { display: inline-flex; align-items: center; gap: 5px; height: 30px; padding: 0 12px; border: none; border-radius: var(--shape-full); background: var(--st-warning-fill); color: var(--st-warning-on); font-weight: 600; white-space: nowrap; }
.sel-chip { display: inline-flex; align-items: center; gap: 5px; height: 30px; padding: 0 12px; border-radius: var(--shape-full); background: var(--md-secondary-container); color: var(--md-on-secondary-container); white-space: nowrap; }

/* 右列 */
.right { flex-shrink: 0; width: 380px; border-left: 1px solid var(--md-outline-variant); background: var(--md-surface); min-height: 0; }

/* 抽屉（平板） */
.drawer-scrim { position: fixed; inset: 0; z-index: 80; background: rgb(0 0 0 / .4); display: flex; }
.drawer { width: 340px; max-width: 88vw; height: 100%; background: var(--md-surface); display: flex; flex-direction: column; box-shadow: var(--elev-4); }
.drawer--left { margin-right: auto; }
.drawer--right { margin-left: auto; width: 400px; }
.drawer__head { display: flex; align-items: center; justify-content: space-between; padding: 12px 12px 12px 16px; border-bottom: 1px solid var(--md-outline-variant); }
.drawer--left .drawer__head + * { flex: 1; min-height: 0; }
.drawer--right .right-panel { flex: 1; min-height: 0; }

/* 移动全屏详情 */
.mobile-detail { position: fixed; left: 0; right: 0; top: 56px; bottom: 0; z-index: 70; background: var(--md-surface); display: flex; flex-direction: column; }
.mobile-detail .right-panel { flex: 1; min-height: 0; }

/* 过渡 */
.drawer-left-enter-active, .drawer-left-leave-active, .drawer-right-enter-active, .drawer-right-leave-active { transition: opacity var(--motion-medium) var(--motion-easing); }
.drawer-left-enter-active .drawer, .drawer-left-leave-active .drawer { transition: transform var(--motion-medium) var(--motion-easing-emphasized); }
.drawer-right-enter-active .drawer, .drawer-right-leave-active .drawer { transition: transform var(--motion-medium) var(--motion-easing-emphasized); }
.drawer-left-enter-from, .drawer-left-leave-to, .drawer-right-enter-from, .drawer-right-leave-to { opacity: 0; }
.drawer-left-enter-from .drawer, .drawer-left-leave-to .drawer { transform: translateX(-100%); }
.drawer-right-enter-from .drawer, .drawer-right-leave-to .drawer { transform: translateX(100%); }
.mobile-detail-enter-active, .mobile-detail-leave-active { transition: transform var(--motion-medium) var(--motion-easing-emphasized), opacity var(--motion-medium) var(--motion-easing); }
.mobile-detail-enter-from, .mobile-detail-leave-to { transform: translateY(100%); opacity: .5; }

@media (max-width: 991px) {
  .center__toolbar { top: 12px; max-width: calc(100% - 120px); }
}
</style>
