<script setup>
/* 图例与色彩条（FR-12.3）：5 业务态 + 2 数据态 + 检查点说明；深红 ⚠ 单独说明；色弱友好（色+图标+文字）。 */
import { useUiStore } from '@/stores/ui'
import { STATE_META, BUSINESS_STATES } from '@/utils/states'
import MdIcon from '@/components/md/MdIcon.vue'
const ui = useUiStore()
</script>

<template>
  <div :class="['legend', { 'is-collapsed': !ui.legendOpen }]">
    <button type="button" class="legend__toggle state-layer" @click="ui.legendOpen = !ui.legendOpen">
      <MdIcon name="palette" :size="18" />
      <span v-if="ui.legendOpen" class="type-label-lg">图例</span>
      <MdIcon :name="ui.legendOpen ? 'chevron_up' : 'chevron_down'" :size="18" />
    </button>
    <div v-if="ui.legendOpen" class="legend__body">
      <div v-for="st in BUSINESS_STATES" :key="st" class="legend__row">
        <span :class="['legend__swatch', STATE_META[st].css]"><MdIcon :name="STATE_META[st].icon" :size="13" /></span>
        <span class="type-label-sm">{{ STATE_META[st].label }}</span>
      </div>
      <div class="legend__row">
        <span class="legend__swatch st-unconfigured"><MdIcon name="help" :size="13" /></span>
        <span class="type-label-sm">未配置（数据态）</span>
      </div>
      <div class="legend__row">
        <span class="legend__swatch st-na"><MdIcon name="block" :size="13" /></span>
        <span class="type-label-sm">不适用（数据态）</span>
      </div>
      <div class="legend__note type-label-sm">
        <MdIcon name="warning" :size="14" style="color:var(--st-critical);" />
        深红 ⚠：计划日期晚于开业日（事实口径）
      </div>
      <div class="legend__note type-label-sm">
        <MdIcon name="flag" :size="14" />
        检查点：招商 T-90/T-45 · TC 隐蔽/闭水/门头
      </div>
    </div>
  </div>
</template>

<style scoped>
.legend { position: absolute; top: 16px; right: 16px; width: 230px; background: var(--md-surface-container); border-radius: var(--shape-md); box-shadow: var(--elev-2); overflow: hidden; }
.legend.is-collapsed { width: auto; }
.legend__toggle { display: flex; align-items: center; gap: 8px; width: 100%; padding: 10px 12px; border: none; background: transparent; color: var(--md-on-surface); }
.legend__toggle .type-label-lg { flex: 1; text-align: left; }
.legend__body { padding: 4px 12px 12px; display: flex; flex-direction: column; gap: 7px; }
.legend__row { display: flex; align-items: center; gap: 9px; }
.legend__swatch { display: inline-flex; align-items: center; justify-content: center; width: 22px; height: 22px; border-radius: var(--shape-xs); color: #fff; flex-shrink: 0; }
.legend__swatch.st-critical { background: var(--st-critical); color: var(--st-critical-on); }
.legend__swatch.st-delayed { background: var(--st-delayed); color: var(--st-delayed-on); }
.legend__swatch.st-warning { background: var(--st-warning); color: var(--st-warning-on); }
.legend__swatch.st-progress { background: var(--st-progress); color: var(--st-progress-on); }
.legend__swatch.st-completed { background: var(--st-completed); color: var(--st-completed-on); }
.legend__swatch.st-unconfigured { background: var(--st-unconfigured); }
.legend__swatch.st-na { background: var(--st-na); color: var(--md-on-surface); }
.legend__row .type-label-sm { color: var(--md-on-surface-variant); }
.legend__note { display: flex; align-items: flex-start; gap: 6px; padding-top: 6px; border-top: 1px solid var(--md-outline-variant); color: var(--md-on-surface-variant); line-height: 1.4; }
@media (max-width: 700px) { .legend { width: 200px; top: 12px; right: 12px; } }
</style>