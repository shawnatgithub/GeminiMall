<script setup>
/* 中列：SVG 画布（FR-1 / FR-12.3）。
   发布版 SVG 注入 → 背景层 pointer-events:none → CSS 类状态着色（禁内联 style）
   → 质心徽标（24/32px）→ <44px 小铺位点位图标兜底（热区≥44px）→ 滚轮/双指缩放、拖拽平移。 */
import { ref, reactive, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useMapStore } from '@/stores/map'
import { useUiStore } from '@/stores/ui'
import { stateCss, stateMeta, FLOORS } from '@/utils/states'
import { clamp } from '@/utils/format'
import MdIcon from '@/components/md/MdIcon.vue'
import MdIconButton from '@/components/md/MdIconButton.vue'
import Legend from './Legend.vue'

const map = useMapStore()
const ui = useUiStore()
const emit = defineEmits(['select'])

const container = ref(null)
const svgEl = ref(null)
const viewport = ref(null)
const bgLayer = ref(null)   // 注入底图专用容器：不可清空 viewport，否则 Vue 的 marker-layer 会被移除
const geo = reactive({})          // uid -> {cx,cy,w,h}
const geoReady = ref(false)
const vb = reactive({ w: 100, h: 100 })
const view = reactive({ x: 0, y: 0, k: 1 })   // k = 像素/米
const viewByFloor = {}
const size = reactive({ w: 800, h: 600 })
const tooltip = reactive({ show: false, x: 0, y: 0, uid: null })
const isFullscreen = ref(false)
let spaceEls = {}                 // uid -> SVGPathElement
let ro = null

const transform = computed(() => `translate(${view.x} ${view.y}) scale(${view.k})`)
const badgePx = computed(() => (ui.isMobile ? 32 : 24))
const tooltipItem = computed(() => (tooltip.uid ? map.itemByUid(tooltip.uid) : null))

/* 徽标/点位渲染数据（随缩放重算视觉尺寸） */
const markers = computed(() => {
  if (!geoReady.value) return []
  const out = []
  for (const item of map.items) {
    const g = geo[item.space_uid]
    if (!g) continue
    const vw = g.w * view.k, vh = g.h * view.k
    const tiny = vw < 44 || vh < 44
    const area = vw * vh
    out.push({
      uid: item.space_uid, cx: g.cx, cy: g.cy, tiny,
      area, css: stateCss(item),
      text: item.badge?.text || '', done: item.badge?.done,
      critical: item.state === 'CRITICAL',
      r: (badgePx.value / 2) / view.k,
      font: (badgePx.value * 0.4) / view.k,
      dotR: 7 / view.k, hitR: 22 / view.k,
      leader: !tiny && area < 800,
    })
  }
  return out
})

/* ---------- SVG 注入 ---------- */
async function injectSvg(text) {
  geoReady.value = false
  spaceEls = {}
  for (const k of Object.keys(geo)) delete geo[k]
  const doc = new DOMParser().parseFromString(text, 'image/svg+xml')
  const root = doc.documentElement
  const vbr = (root.getAttribute('viewBox') || '0 0 100 100').split(/\s+/).map(Number)
  vb.w = vbr[2] || 100; vb.h = vbr[3] || 100
  const vp = bgLayer.value
  while (vp.firstChild) vp.removeChild(vp.firstChild)
  for (const child of Array.from(root.children)) {
    const node = document.importNode(child, true)
    const id = node.getAttribute?.('id') || ''
    if (id !== 'layer-zones') node.classList?.add('layer-bg')
    vp.appendChild(node)
  }
  await nextTick()
  vp.querySelectorAll('path.space[data-space-uid]').forEach((el) => {
    const uid = el.getAttribute('data-space-uid')
    spaceEls[uid] = el
    try {
      const bb = el.getBBox()
      geo[uid] = { cx: bb.x + bb.width / 2, cy: bb.y + bb.height / 2, w: bb.width, h: bb.height }
    } catch { /* 忽略 */ }
  })
  geoReady.value = true
  restoreView()
  applyClasses()
}

/* ---------- 视图变换 ---------- */
function fitView() {
  const pad = 0.92
  const k = Math.min(size.w / vb.w, size.h / vb.h) * pad
  view.k = k
  view.x = (size.w - vb.w * k) / 2
  view.y = (size.h - vb.h * k) / 2
}
function restoreView() {
  const saved = viewByFloor[map.floor]
  if (saved) Object.assign(view, saved)
  else fitView()
}
function saveView() { viewByFloor[map.floor] = { ...view } }
function resetView() { fitView(); saveView() }

function zoomAt(factor, px, py) {
  const newK = clamp(view.k * factor, 0.2, 60)
  const wx = (px - view.x) / view.k
  const wy = (py - view.y) / view.k
  view.k = newK
  view.x = px - wx * newK
  view.y = py - wy * newK
  saveView()
}
function onWheel(e) {
  const rect = svgEl.value.getBoundingClientRect()
  zoomAt(e.deltaY < 0 ? 1.12 : 0.89, e.clientX - rect.left, e.clientY - rect.top)
}
function zoomButton(factor) { zoomAt(factor, size.w / 2, size.h / 2) }

function fitSelection(uids) {
  const list = (uids && uids.length ? uids : map.activeUids)
    .map((u) => geo[u]).filter(Boolean)
  if (!list.length) { resetView(); return }
  const minX = Math.min(...list.map((g) => g.cx - g.w / 2))
  const maxX = Math.max(...list.map((g) => g.cx + g.w / 2))
  const minY = Math.min(...list.map((g) => g.cy - g.h / 2))
  const maxY = Math.max(...list.map((g) => g.cy + g.h / 2))
  const bw = Math.max(maxX - minX, 4), bh = Math.max(maxY - minY, 4)
  const k = clamp(Math.min(size.w / bw, size.h / bh) * 0.7, 0.2, 40)
  view.k = k
  view.x = size.w / 2 - ((minX + maxX) / 2) * k
  view.y = size.h / 2 - ((minY + maxY) / 2) * k
  saveView()
}

/* ---------- 指针交互（平移 / 点击 / 双指缩放） ---------- */
const pointers = new Map()
let dragStart = null
let dragMoved = false
let pinchStart = null
let downUid = null        // pointerdown 命中的铺位（capture 会重定向 pointerup target，故提前记录）
let downAdditive = false

function localPoint(e) {
  const rect = svgEl.value.getBoundingClientRect()
  return { x: e.clientX - rect.left, y: e.clientY - rect.top }
}
function onPointerDown(e) {
  svgEl.value.setPointerCapture?.(e.pointerId)
  pointers.set(e.pointerId, localPoint(e))
  if (pointers.size === 1) {
    dragStart = { ...localPoint(e), vx: view.x, vy: view.y }
    dragMoved = false
    downUid = uidFromTarget(e.target)
    downAdditive = e.ctrlKey || e.metaKey
  } else if (pointers.size === 2) {
    const [a, b] = [...pointers.values()]
    pinchStart = { dist: Math.hypot(a.x - b.x, a.y - b.y), k: view.k, mid: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, vx: view.x, vy: view.y }
  }
}
function onPointerMove(e) {
  const p = localPoint(e)
  if (pointers.has(e.pointerId)) pointers.set(e.pointerId, p)
  // tooltip 跟随
  if (tooltip.show) { tooltip.x = p.x; tooltip.y = p.y }
  if (pointers.size === 2 && pinchStart) {
    const [a, b] = [...pointers.values()]
    const dist = Math.hypot(a.x - b.x, a.y - b.y)
    const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
    const newK = clamp(pinchStart.k * (dist / pinchStart.dist), 0.2, 60)
    const wx = (pinchStart.mid.x - pinchStart.vx) / pinchStart.k
    const wy = (pinchStart.mid.y - pinchStart.vy) / pinchStart.k
    view.k = newK
    view.x = mid.x - wx * newK
    view.y = mid.y - wy * newK
    dragMoved = true
    return
  }
  if (pointers.size === 1 && dragStart) {
    const dx = p.x - dragStart.x, dy = p.y - dragStart.y
    if (Math.abs(dx) + Math.abs(dy) > 4) dragMoved = true
    if (dragMoved) { view.x = dragStart.vx + dx; view.y = dragStart.vy + dy }
  }
}
function onPointerUp(e) {
  const wasSingle = pointers.size === 1
  pointers.delete(e.pointerId)
  if (pointers.size < 2) pinchStart = null
  if (wasSingle && !dragMoved) {
    if (downUid) {
      map.select(downUid, { additive: downAdditive })
      if (!downAdditive) emit('select', downUid)
    } else {
      map.clearSelection()
    }
  }
  downUid = null
  if (pointers.size === 0) { dragStart = null; saveView() }
}
function uidFromTarget(t) {
  const el = t?.closest?.('[data-space-uid]')
  return el?.getAttribute?.('data-space-uid') || null
}
function onPointerOver(e) {
  const uid = uidFromTarget(e.target)
  if (uid) { map.setHover(uid); tooltip.uid = uid; tooltip.show = true }
}
function onPointerOut(e) {
  const uid = uidFromTarget(e.target)
  if (uid && !uidFromTarget(e.relatedTarget)) { map.setHover(null); tooltip.show = false; tooltip.uid = null }
}

/* ---------- 状态着色（仅 CSS 类） ---------- */
function applyClasses() {
  const matched = map.matchedUids
  const multi = new Set(map.multiUids)
  const dim = map.hasFilter
  for (const [uid, el] of Object.entries(spaceEls)) {
    const item = map.itemByUid(uid)
    let cls = 'space ' + (item ? stateCss(item) : '')
    if (uid === map.selectedUid) cls += ' is-selected'
    if (multi.has(uid)) cls += ' is-multi'
    if (uid === map.hoverUid) cls += ' is-hover'
    if (dim && !matched.has(uid)) cls += ' is-dimmed'
    el.setAttribute('class', cls)
  }
}

/* ---------- 全屏 ---------- */
async function toggleFullscreen() {
  if (!document.fullscreenElement) { await container.value.requestFullscreen?.(); isFullscreen.value = true }
  else { await document.exitFullscreen?.(); isFullscreen.value = false }
}
function onFsChange() { isFullscreen.value = !!document.fullscreenElement }

/* ---------- 尺寸 ---------- */
function measure() {
  if (!container.value) return
  const r = container.value.getBoundingClientRect()
  size.w = r.width; size.h = r.height
}

/* ---------- 生命周期 ---------- */
watch(() => map.svgCache[map.floor], async (text) => {
  if (text) { await injectSvg(text) }
}, { immediate: false })
watch(() => map.floor, () => { tooltip.show = false })
watch([() => map.items, () => map.selectedUid, () => map.multiUids, () => map.hoverUid,
  () => map.filterStates, () => map.filterFormats, () => map.search, geoReady], applyClasses, { deep: true })

onMounted(async () => {
  measure()
  ro = new ResizeObserver(() => { measure(); if (!viewByFloor[map.floor]) fitView() })
  ro.observe(container.value)
  document.addEventListener('fullscreenchange', onFsChange)
  const text = map.svgCache[map.floor] || await map.loadSvg(map.floor).catch(() => null)
  if (text) await injectSvg(text)
})
onBeforeUnmount(() => {
  ro?.disconnect()
  document.removeEventListener('fullscreenchange', onFsChange)
})

defineExpose({ fitSelection, resetView })
</script>

<template>
  <div ref="container" class="map-canvas">
    <svg ref="svgEl" class="map-svg" @wheel.prevent="onWheel"
         @pointerdown="onPointerDown" @pointermove="onPointerMove"
         @pointerup="onPointerUp" @pointercancel="onPointerUp"
         @pointerover="onPointerOver" @pointerout="onPointerOut">
      <g ref="viewport" :transform="transform">
        <!-- 注入的背景层 + 店铺区域（独立容器，避免覆盖 Vue 管理的 overlay） -->
        <g ref="bgLayer" />
        <!-- 徽标 / 点位 overlay -->
        <g class="marker-layer">
          <template v-for="mk in markers" :key="mk.uid">
            <!-- 小铺位：点位图标 + ≥44px 热区 -->
            <g v-if="mk.tiny">
              <circle :cx="mk.cx" :cy="mk.cy" :r="mk.hitR" class="badge-hit" :data-space-uid="mk.uid"
                      @pointerover.stop="map.setHover(mk.uid)" />
              <circle :cx="mk.cx" :cy="mk.cy" :r="mk.dotR" :class="['point-dot', mk.css]" />
              <circle v-if="mk.uid === map.selectedUid || map.multiUids.includes(mk.uid)"
                      :cx="mk.cx" :cy="mk.cy" :r="mk.dotR + 3 / view.k" class="point-ring" />
            </g>
            <!-- 正常铺位：质心徽标（必要时引线） -->
            <g v-else>
              <line v-if="mk.leader" :x1="mk.cx" :y1="mk.cy" :x2="mk.cx" :y2="mk.cy - mk.r - 4 / view.k" class="badge-leader" />
              <g :transform="`translate(${mk.cx} ${mk.cy - (mk.leader ? mk.r + 4 / view.k : 0)})`">
                <circle :r="mk.hitR" class="badge-hit" :data-space-uid="mk.uid" />
                <circle :r="mk.r" :class="['badge-bg', { 'is-done': mk.done, 'is-critical': mk.critical }]" />
                <text class="badge-text" :font-size="mk.font">{{ mk.critical ? '⚠' : mk.text }}</text>
              </g>
            </g>
          </template>
        </g>
      </g>
    </svg>

    <!-- 楼层导航器 -->
    <div class="map-floors">
      <button v-for="f in FLOORS" :key="f" type="button"
              :class="['map-floor', 'state-layer', { 'is-active': map.floor === f }]"
              @click="map.setFloor(f)">{{ f }}</button>
    </div>

    <!-- 图例（右上，可收起） -->
    <Legend />

    <!-- 迷你工具栏（左下） -->
    <div class="map-toolbar">
      <MdIconButton icon="zoom_in" title="放大" @click="zoomButton(1.25)" />
      <MdIconButton icon="zoom_out" title="缩小" @click="zoomButton(0.8)" />
      <MdIconButton icon="center_focus" title="重置视图" @click="resetView" />
      <MdIconButton :icon="isFullscreen ? 'fullscreen_exit' : 'fullscreen'" title="全屏" @click="toggleFullscreen" />
    </div>

    <!-- 加载/待发布/错误态 -->
    <div v-if="map.svgStatus === 'loading'" class="map-overlay">
      <MdIcon name="progress" :size="40" spin />
    </div>
    <div v-else-if="map.svgPending" class="map-overlay">
      <MdIcon name="layers" :size="40" />
      <p class="type-body">该楼层尚无生效底图</p>
      <p class="type-label-sm" style="color:var(--md-on-surface-variant);">上传新版平面图并完成编号确认后即可发布</p>
    </div>
    <div v-else-if="map.svgStatus === 'error'" class="map-overlay map-overlay--error">
      <MdIcon name="error" :size="40" />
      <p class="type-body">底图加载失败</p>
      <button class="map-retry type-label" @click="map.loadSvg(map.floor)">重试</button>
    </div>

    <!-- Tooltip -->
    <Transition name="tip">
      <div v-if="tooltip.show && tooltipItem" class="map-tooltip"
           :style="{ left: tooltip.x + 14 + 'px', top: tooltip.y + 14 + 'px' }">
        <div class="map-tooltip__head">
          <span class="type-label-lg" style="font-family:var(--font-mono);">{{ tooltipItem.space_code }}</span>
          <span :class="['map-tooltip__dot', stateCss(tooltipItem)]" />
        </div>
        <div class="type-body">{{ tooltipItem.name || tooltipItem.leasing_code }}</div>
        <div class="type-label-sm" style="color:var(--md-on-surface-variant);">
          {{ stateMeta(tooltipItem).label }}<template v-if="tooltipItem.anchor"> · {{ tooltipItem.anchor.node_name }}</template>
        </div>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
.map-canvas { position: relative; width: 100%; height: 100%; overflow: hidden; background:
  radial-gradient(circle at 50% 40%, var(--md-surface-container-low) 0%, var(--md-surface) 100%); }
.map-floors { position: absolute; top: 16px; left: 16px; z-index: 1; display: flex; gap: 4px; padding: 4px; background: var(--md-surface-container); border-radius: var(--shape-full); box-shadow: var(--elev-2); }
.map-floor { min-width: 48px; height: 36px; padding: 0 16px; border: none; border-radius: var(--shape-full); background: transparent; color: var(--md-on-surface-variant); font-weight: 600; font-size: .875rem; }
.map-floor.is-active { background: var(--md-primary); color: var(--md-on-primary); }
.map-toolbar { position: absolute; bottom: 16px; left: 16px; display: flex; flex-direction: column; gap: 2px; padding: 4px; background: var(--md-surface-container); border-radius: var(--shape-lg); box-shadow: var(--elev-2); }
.map-overlay { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; background: color-mix(in srgb, var(--md-surface) 70%, transparent); color: var(--md-primary); }
.map-overlay--error { color: var(--md-error); }
.map-retry { border: 1px solid currentColor; background: transparent; color: inherit; padding: 8px 16px; border-radius: var(--shape-full); }
.map-tooltip { position: absolute; z-index: 30; pointer-events: none; min-width: 160px; max-width: 240px; padding: 10px 12px; background: var(--md-inverse-surface); color: var(--md-inverse-on-surface); border-radius: var(--shape-sm); box-shadow: var(--elev-3); display: flex; flex-direction: column; gap: 3px; }
.map-tooltip__head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.map-tooltip__dot { width: 10px; height: 10px; border-radius: var(--shape-full); }
.map-tooltip__dot.st-critical { background: var(--st-critical); }
.map-tooltip__dot.st-delayed { background: var(--st-delayed); }
.map-tooltip__dot.st-warning { background: var(--st-warning); }
.map-tooltip__dot.st-progress { background: var(--st-progress); }
.map-tooltip__dot.st-completed { background: var(--st-completed); }
.map-tooltip__dot.st-unconfigured { background: var(--st-unconfigured); }
.tip-enter-active, .tip-leave-active { transition: opacity var(--motion-short) var(--motion-easing); }
.tip-enter-from, .tip-leave-to { opacity: 0; }
</style>