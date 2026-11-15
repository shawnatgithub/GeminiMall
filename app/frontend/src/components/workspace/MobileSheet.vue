<script setup>
/* 移动端可拖拽底部目录 Sheet（FR-12.1 <992px）：peek/half/full 三档，拖拽手柄吸附。
   内含 DirectoryPanel；选中铺位后由 WorkspaceView 切换全屏详情。 */
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useUiStore } from '@/stores/ui'
import { useMapStore } from '@/stores/map'
import MdIcon from '@/components/md/MdIcon.vue'
import DirectoryPanel from './DirectoryPanel.vue'

const ui = useUiStore()
const map = useMapStore()
const emit = defineEmits(['locate'])

const vh = ref(window.innerHeight)
const dragging = ref(false)
const dragHeight = ref(null)   // 拖拽中的实时高度（px）

const HEIGHTS = computed(() => ({ peek: 76, half: Math.round(vh.value * 0.5), full: Math.round(vh.value * 0.9) }))
const targetHeight = computed(() => HEIGHTS.value[ui.mobileSheet] ?? HEIGHTS.value.peek)
const sheetHeight = computed(() => (dragging.value && dragHeight.value != null ? dragHeight.value : targetHeight.value))

/* 拖拽手柄 */
let startY = 0
let startH = 0
function onDown(e) {
  dragging.value = true
  startY = e.clientY
  startH = targetHeight.value
  dragHeight.value = startH
  e.target.setPointerCapture?.(e.pointerId)
}
function onMove(e) {
  if (!dragging.value) return
  const dy = startY - e.clientY
  dragHeight.value = Math.max(HEIGHTS.value.peek, Math.min(HEIGHTS.value.full, startH + dy))
}
function onUp() {
  if (!dragging.value) return
  dragging.value = false
  const h = dragHeight.value ?? targetHeight.value
  // 吸附到最近档位
  const entries = Object.entries(HEIGHTS.value)
  let best = 'peek', bestDist = Infinity
  for (const [k, v] of entries) {
    const d = Math.abs(v - h)
    if (d < bestDist) { bestDist = d; best = k }
  }
  ui.setSheet(best)
  dragHeight.value = null
}
function cycle() {
  const order = ['peek', 'half', 'full']
  ui.setSheet(order[(order.indexOf(ui.mobileSheet) + 1) % order.length])
}
function onResize() { vh.value = window.innerHeight }
onMounted(() => window.addEventListener('resize', onResize))
onBeforeUnmount(() => window.removeEventListener('resize', onResize))

const summaryText = computed(() => {
  if (map.selectionMode === 'multi') return `已选 ${map.multiUids.length} 个铺位`
  if (map.selectedItem) return map.selectedItem.space_code
  return `${map.filteredItems.length} 个铺位`
})
</script>

<template>
  <div class="sheet" :style="{ height: sheetHeight + 'px' }" :class="{ 'is-dragging': dragging }">
    <!-- 拖拽手柄 -->
    <div class="sheet__handle" @pointerdown="onDown" @pointermove="onMove" @pointerup="onUp" @pointercancel="onUp"
         @click="cycle" role="button" tabindex="0" :aria-label="`目录面板，当前 ${ui.mobileSheet}`">
      <span class="sheet__grip" />
      <div class="sheet__handle-row">
        <span class="sheet__title type-label-lg">
          <MdIcon name="menu" :size="18" /> 铺位目录
        </span>
        <span class="sheet__summary type-label-sm">{{ summaryText }}</span>
        <MdIcon :name="ui.mobileSheet === 'full' ? 'collapse_down' : 'expand_up'" :size="20" class="sheet__chev" />
      </div>
    </div>
    <!-- 内容 -->
    <div class="sheet__body" :class="{ 'is-hidden': ui.mobileSheet === 'peek' && !dragging }">
      <DirectoryPanel @locate="emit('locate', $event)" />
    </div>
  </div>
</template>

<style scoped>
.sheet {
  position: fixed; left: 0; right: 0; bottom: 0; z-index: 60;
  display: flex; flex-direction: column;
  background: var(--md-surface-container-low);
  border-radius: var(--shape-xl) var(--shape-xl) 0 0;
  box-shadow: var(--elev-3);
  transition: height var(--motion-medium) var(--motion-easing-emphasized);
  overflow: hidden;
}
.sheet.is-dragging { transition: none; }
.sheet__handle { flex-shrink: 0; padding: 8px 16px 10px; cursor: grab; touch-action: none; user-select: none; border-bottom: 1px solid var(--md-outline-variant); }
.sheet__handle:active { cursor: grabbing; }
.sheet__grip { display: block; width: 36px; height: 4px; border-radius: var(--shape-full); background: var(--md-outline-variant); margin: 0 auto 8px; }
.sheet__handle-row { display: flex; align-items: center; gap: 10px; }
.sheet__title { display: inline-flex; align-items: center; gap: 6px; color: var(--md-on-surface); }
.sheet__summary { color: var(--md-on-surface-variant); }
.sheet__chev { margin-left: auto; color: var(--md-on-surface-variant); }
.sheet__body { flex: 1; min-height: 0; overflow: hidden; }
.sheet__body.is-hidden { visibility: hidden; }
</style>
