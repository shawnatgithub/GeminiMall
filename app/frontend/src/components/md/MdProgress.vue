<script setup>
/* MD3 线性进度条：确定值 / 不确定（indeterminate）。 */
const props = defineProps({
  value: { type: Number, default: null },  // 0..1，null = 不确定
  color: { type: String, default: 'var(--md-primary)' },
  height: { type: Number, default: 4 },
})
</script>

<template>
  <div class="md-progress" :style="{ height: height + 'px' }" role="progressbar"
       :aria-valuenow="value != null ? Math.round(value * 100) : undefined">
    <div class="md-progress__track" />
    <div v-if="value != null" class="md-progress__bar" :style="{ width: (value * 100) + '%', background: color }" />
    <div v-else class="md-progress__indeterminate" :style="{ background: color }" />
  </div>
</template>

<style scoped>
.md-progress { position: relative; width: 100%; overflow: hidden; border-radius: var(--shape-full); }
.md-progress__track { position: absolute; inset: 0; background: var(--md-surface-container-highest); }
.md-progress__bar { position: absolute; left: 0; top: 0; bottom: 0; border-radius: var(--shape-full); transition: width var(--motion-medium) var(--motion-easing); }
.md-progress__indeterminate { position: absolute; top: 0; bottom: 0; width: 40%; border-radius: var(--shape-full); animation: md-indet 1.4s var(--motion-easing) infinite; }
@keyframes md-indet { 0% { left: -40%; } 100% { left: 100%; } }
@media (prefers-reduced-motion: reduce) { .md-progress__indeterminate { animation: none; left: 0; width: 100%; opacity: .5; } }
</style>