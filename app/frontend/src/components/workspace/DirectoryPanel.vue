<script setup>
/* 左列：目录与筛选（FR-12.2）。图层切换 + 筛选 + 空间卡片列表 + 多选批量操作栏。 */
import { computed } from 'vue'
import { useMapStore } from '@/stores/map'
import { useUiStore } from '@/stores/ui'
import { LAYER_ORDER, LAYER_META } from '@/utils/states'
import { fmtArea, pct } from '@/utils/format'
import MdTabs from '@/components/md/MdTabs.vue'
import MdIconButton from '@/components/md/MdIconButton.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdIcon from '@/components/md/MdIcon.vue'
import FilterBar from './FilterBar.vue'
import SpaceCard from './SpaceCard.vue'
import StatePlaceholder from './StatePlaceholder.vue'

const map = useMapStore()
const ui = useUiStore()
const emit = defineEmits(['locate'])

const layerTabs = computed(() => LAYER_ORDER.map((id) => ({ value: id, label: LAYER_META[id].name, icon: LAYER_META[id].icon })))
const list = computed(() => map.filteredItems)
const multiSet = computed(() => new Set(map.multiUids))
const stats = computed(() => map.selectionStats)
const allSelected = computed(() => list.value.length > 0 && list.value.every((i) => multiSet.value.has(i.space_uid)))

function onSelect(uid, e) {
  const additive = map.selectMode || e?.ctrlKey || e?.metaKey
  const range = e?.shiftKey
  map.select(uid, { additive, range })
  if (!map.selectMode && map.selectionMode === 'single') emit('locate', uid)
}
function toggleAll() {
  if (allSelected.value) map.clearSelection()
  else map.setMulti(list.value.map((i) => i.space_uid))
}
</script>

<template>
  <div class="dir">
    <MdTabs :model-value="map.layer" :tabs="layerTabs" stretch @update:model-value="map.setLayer($event)" />

    <FilterBar />

    <div class="dir__listhead">
      <span class="type-label-sm" style="color:var(--md-on-surface-variant);">
        {{ list.length }} / {{ map.items.length }} 个铺位
      </span>
      <div class="dir__listhead-actions">
        <button v-if="ui.isMobile || ui.isTablet" type="button"
                :class="['dir__mode', 'type-label-sm', { 'is-on': map.selectMode }]" @click="map.selectMode = !map.selectMode">
          <MdIcon name="select_all" :size="15" /> 多选
        </button>
        <MdIconButton icon="select_all" :size="18" title="全选/清空" @click="toggleAll" />
      </div>
    </div>

    <div class="dir__list">
      <StatePlaceholder v-if="map.mapStatus === 'loading' && !map.items.length" state="loading" />
      <StatePlaceholder v-else-if="map.mapStatus === 'error'" state="error" :message="map.mapError?.message" retry @retry="map.loadMap()" />
      <StatePlaceholder v-else-if="!list.length" state="empty"
                        :title="map.hasFilter ? '无匹配铺位' : '暂无铺位'"
                        :message="map.hasFilter ? '尝试调整筛选条件' : '当前图层/楼层暂无空间数据'" />
      <template v-else>
        <SpaceCard v-for="item in list" :key="item.space_uid" :item="item"
                   :selected="map.selectedUid === item.space_uid"
                   :multi-selected="multiSet.has(item.space_uid)"
                   :select-mode="map.selectMode"
                   @select="onSelect" @hover="map.setHover($event)" />
      </template>
    </div>

    <!-- 批量操作栏（多选浮出） -->
    <Transition name="batch">
      <div v-if="map.selectionMode === 'multi'" class="dir__batch">
        <div class="dir__batch-stats">
          <div class="dir__batch-item"><span class="dir__batch-num">{{ stats.count }}</span><span class="type-label-sm">已选</span></div>
          <div class="dir__batch-item"><span class="dir__batch-num">{{ fmtArea(stats.area) }}</span><span class="type-label-sm">总面积</span></div>
          <div class="dir__batch-item"><span class="dir__batch-num">{{ pct(stats.completion) }}</span><span class="type-label-sm">完成率</span></div>
          <div class="dir__batch-item"><span class="dir__batch-num">{{ stats.avgOverdue.toFixed(1) }}</span><span class="type-label-sm">均逾期</span></div>
        </div>
        <div class="dir__batch-actions">
          <MdButton variant="tonal" small icon="location" @click="emit('locate', null)">在地图中高亮</MdButton>
          <MdButton v-if="ui.isMobile || ui.isTablet" variant="tonal" small icon="insights"
                    @click="map.selectMode = false">查看完成矩阵</MdButton>
          <MdIconButton icon="close" :size="18" title="清空选择" @click="map.clearSelection()" />
        </div>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
.dir { display: flex; flex-direction: column; height: 100%; min-height: 0; background: var(--md-surface); }
.dir__listhead { display: flex; align-items: center; justify-content: space-between; padding: 6px 12px; }
.dir__listhead-actions { display: flex; align-items: center; gap: 2px; }
.dir__mode { display: inline-flex; align-items: center; gap: 4px; height: 30px; padding: 0 10px; border-radius: var(--shape-full); border: 1px solid var(--md-outline-variant); background: transparent; color: var(--md-on-surface-variant); }
.dir__mode.is-on { background: var(--md-secondary-container); color: var(--md-on-secondary-container); border-color: transparent; }
.dir__list { flex: 1; min-height: 0; overflow-y: auto; padding: 4px 12px 16px; display: flex; flex-direction: column; gap: 8px; }
/* 列容器高度受限，子项须禁止压缩，否则卡片被压成细线（应滚动而非 shrink）。 */
.dir__list > * { flex-shrink: 0; }
.dir__batch { border-top: 1px solid var(--md-outline-variant); background: var(--md-surface-container); padding: 12px; display: flex; flex-direction: column; gap: 10px; }
.dir__batch-stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.dir__batch-item { display: flex; flex-direction: column; align-items: center; gap: 2px; }
.dir__batch-num { font-size: .9375rem; font-weight: 700; color: var(--md-on-surface); font-variant-numeric: tabular-nums; }
.dir__batch-item .type-label-sm { color: var(--md-on-surface-variant); }
.dir__batch-actions { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.batch-enter-active, .batch-leave-active { transition: all var(--motion-medium) var(--motion-easing-emphasized); }
.batch-enter-from, .batch-leave-to { opacity: 0; transform: translateY(100%); }
</style>