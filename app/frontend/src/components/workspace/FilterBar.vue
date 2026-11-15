<script setup>
/* 全局筛选器（FR-5 / FR-12.2）：品牌/编号搜索 + 业态多选 + 状态色多选；实时同步中列高亮。 */
import { useMapStore } from '@/stores/map'
import { BUSINESS_STATES, STATE_META } from '@/utils/states'
import MdTextField from '@/components/md/MdTextField.vue'
import MdChip from '@/components/md/MdChip.vue'
import MdIcon from '@/components/md/MdIcon.vue'
const map = useMapStore()
</script>

<template>
  <div class="filter-bar">
    <MdTextField v-model="map.search" label="搜索编号 / 品牌 / 名称" leading-icon="search" dense
                 :trailing-icon="map.search ? 'close' : ''" @trailing-click="map.search = ''" />

    <div class="filter-bar__group">
      <span class="filter-bar__label type-label-sm">状态色</span>
      <div class="filter-bar__chips">
        <button v-for="st in BUSINESS_STATES" :key="st" type="button"
                :class="['state-chip', 'state-layer', STATE_META[st].css, { 'is-on': map.filterStates.includes(st) }]"
                :title="STATE_META[st].label" @click="map.toggleFilterState(st)">
          <span class="state-chip__dot" />
          <span class="type-label-sm">{{ STATE_META[st].short }}</span>
        </button>
      </div>
    </div>

    <div v-if="map.formats.length" class="filter-bar__group">
      <span class="filter-bar__label type-label-sm">业态</span>
      <div class="filter-bar__chips">
        <MdChip v-for="f in map.formats" :key="f" :label="f" small outlined
                :selected="map.filterFormats.includes(f)" @click="map.toggleFilterFormat(f)" />
      </div>
    </div>

    <button v-if="map.hasFilter" type="button" class="filter-bar__reset type-label" @click="map.resetFilters()">
      <MdIcon name="clear_all" :size="16" /> 清除筛选
    </button>
  </div>
</template>

<style scoped>
.filter-bar { display: flex; flex-direction: column; gap: 12px; padding: 12px; border-bottom: 1px solid var(--md-outline-variant); }
.filter-bar__group { display: flex; flex-direction: column; gap: 6px; }
.filter-bar__label { color: var(--md-on-surface-variant); }
.filter-bar__chips { display: flex; flex-wrap: wrap; gap: 6px; }
.state-chip { display: inline-flex; align-items: center; gap: 5px; height: 26px; padding: 0 9px; border-radius: var(--shape-full); border: 1px solid var(--md-outline-variant); background: transparent; color: var(--md-on-surface-variant); }
.state-chip__dot { width: 9px; height: 9px; border-radius: var(--shape-full); }
.state-chip.st-critical .state-chip__dot { background: var(--st-critical); }
.state-chip.st-delayed .state-chip__dot { background: var(--st-delayed); }
.state-chip.st-warning .state-chip__dot { background: var(--st-warning); }
.state-chip.st-progress .state-chip__dot { background: var(--st-progress); }
.state-chip.st-completed .state-chip__dot { background: var(--st-completed); }
.state-chip.is-on { border-color: currentColor; background: var(--md-surface-container-high); color: var(--md-on-surface); font-weight: 600; }
.filter-bar__reset { display: inline-flex; align-items: center; gap: 6px; align-self: flex-start; border: none; background: transparent; color: var(--md-primary); padding: 4px 0; }
</style>