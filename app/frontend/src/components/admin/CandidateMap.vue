<script setup>
// Candidate geometry is identified by zone serial, never by a published space UID.
import { onMounted, ref, watch } from 'vue'
import MdIconButton from '@/components/md/MdIconButton.vue'

const props = defineProps({
  svg: { type: String, default: '' },
  states: { type: Object, default: () => ({}) },
  picked: { type: String, default: '' },
})
const emit = defineEmits(['pick'])
const host = ref(null)
const scale = ref(1)
const isZone = (id) => !!id && Object.prototype.hasOwnProperty.call(props.states, id)

function tint() {
  if (!host.value) return
  for (const el of host.value.querySelectorAll('[id]')) {
    if (!isZone(el.id)) {
      el.removeAttribute('data-refresh-state')
      el.removeAttribute('data-picked')
      continue
    }
    el.setAttribute('data-refresh-state', props.states[el.id] || 'pending')
    if (el.id === props.picked) el.setAttribute('data-picked', el.id)
    else el.removeAttribute('data-picked')
  }
}

// One delegated handler survives SVG replacement and repeated tinting.
function onClick(event) {
  for (let el = event.target; el && el !== host.value; el = el.parentElement) {
    if (isZone(el.id)) { emit('pick', el.id); return }
  }
}
onMounted(tint)
watch(() => [props.svg, props.states, props.picked], tint, { deep: true, flush: 'post' })
watch(() => props.svg, () => { scale.value = 1 })
</script>

<template>
  <div class="cand">
    <div class="cand__bar">
      <span class="type-label-sm">候选底图</span>
      <MdIconButton icon="zoom_out" title="缩小" data-act="zoom-out" :disabled="scale <= 0.5" @click="scale = Math.max(0.5, scale - 0.25)" />
      <span class="type-label-sm">{{ Math.round(scale * 100) }}%</span>
      <MdIconButton icon="zoom_in" title="放大" data-act="zoom-in" :disabled="scale >= 4" @click="scale = Math.min(4, scale + 0.25)" />
    </div>
    <div v-if="!svg" class="cand__empty type-label-sm" role="status">候选底图不可得，请改用右侧列表裁决</div>
    <div v-else class="cand__viewport" tabindex="0" aria-label="候选底图，可滚动查看">
      <!-- Preserve the SVG root, namespace, viewBox, and packaged styles. -->
      <div ref="host" class="cand__canvas" :data-zoom="scale" :style="{ width: `${scale * 100}%` }" v-html="svg" @click="onClick" />
    </div>
  </div>
</template>

<style scoped>
.cand { display: flex; flex-direction: column; gap: 8px; min-width: 0; min-height: 0; }
.cand__bar { display: flex; align-items: center; gap: 4px; color: var(--md-on-surface-variant); }
.cand__bar > :first-child { margin-right: auto; }
.cand__empty { padding: 32px; text-align: center; border: 1px dashed var(--md-outline); border-radius: var(--shape-md); color: var(--md-on-surface-variant); }
.cand__viewport { flex: 1; min-height: 240px; overflow: auto; border: 1px solid var(--md-outline-variant); border-radius: var(--shape-md); background: var(--md-surface-container-low); }
.cand__canvas { min-width: 0; }
.cand__canvas :deep(svg) { display: block; width: 100%; height: auto; }
/* Background annotations cannot intercept candidate geometry hits. */
.cand__canvas :deep(svg *) { pointer-events: none !important; }
.cand__canvas :deep([data-refresh-state]),
.cand__canvas :deep([data-refresh-state] *) { pointer-events: auto !important; cursor: pointer; }
.cand__canvas :deep([data-refresh-state="unique"]) { fill: var(--st-completed-fill) !important; }
.cand__canvas :deep([data-refresh-state="multi"]),
.cand__canvas :deep([data-refresh-state="outside"]) { fill: var(--st-warning-fill) !important; }
.cand__canvas :deep([data-refresh-state="none"]) { fill: var(--st-unconfigured) !important; }
.cand__canvas :deep([data-refresh-state="pending"]) { fill: var(--st-na) !important; }
.cand__canvas :deep([data-picked]) { stroke: var(--md-primary) !important; stroke-width: 3 !important; vector-effect: non-scaling-stroke; }
@media (prefers-reduced-motion: reduce) { .cand__canvas { transition: none; } }
</style>
