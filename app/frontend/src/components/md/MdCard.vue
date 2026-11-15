<script setup>
/* MD3 卡片：elevated / filled / outlined。 */
const props = defineProps({
  variant: { type: String, default: 'filled' },
  padded: { type: Boolean, default: true },
  interactive: { type: Boolean, default: false },
})
</script>

<template>
  <div :class="['md-card', `md-card--${variant}`, { 'md-card--pad': padded, 'md-card--interactive state-layer': interactive }]">
    <slot />
  </div>
</template>

<style scoped>
.md-card { border-radius: var(--shape-md); overflow: hidden; }
.md-card--pad { padding: 16px; }
.md-card--elevated { background: var(--md-surface-container-low); box-shadow: var(--elev-1); }
.md-card--filled { background: var(--md-surface-container-highest); }
.md-card--outlined { background: var(--md-surface); border: 1px solid var(--md-outline-variant); }
.md-card--interactive { cursor: pointer; transition: box-shadow var(--motion-short) var(--motion-easing); }
.md-card--interactive:hover { box-shadow: var(--elev-2); }
</style>