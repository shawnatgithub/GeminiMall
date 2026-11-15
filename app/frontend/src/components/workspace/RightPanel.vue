<script setup>
/* 右列内容切换器（FR-12.5 三态）：空选→全局统计；单选→详情；多选→完成矩阵。 */
import { computed } from 'vue'
import { useMapStore } from '@/stores/map'
import GlobalStats from './GlobalStats.vue'
import DetailPanel from './DetailPanel.vue'
import NodeMatrix from './NodeMatrix.vue'

const map = useMapStore()
const emit = defineEmits(['locate', 'close'])
const mode = computed(() => map.selectionMode)
</script>

<template>
  <div class="right-panel">
    <NodeMatrix v-if="mode === 'multi'" @locate="emit('locate', $event)" />
    <DetailPanel v-else-if="mode === 'single'" @locate="emit('locate', $event)" @close="emit('close')" />
    <GlobalStats v-else @locate="emit('locate', $event)" />
  </div>
</template>

<style scoped>
.right-panel { display: flex; flex-direction: column; height: 100%; min-height: 0; padding: 16px; overflow: hidden; }
</style>
