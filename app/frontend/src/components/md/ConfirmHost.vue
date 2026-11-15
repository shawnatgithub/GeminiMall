<script setup>
/* 全局确认对话框宿主（ui.ask 的 Promise 化渲染）。 */
import { computed } from 'vue'
import { useUiStore } from '@/stores/ui'
import MdDialog from './MdDialog.vue'
import MdButton from './MdButton.vue'
const ui = useUiStore()
const open = computed({
  get: () => !!ui.confirm,
  set: (v) => { if (!v) ui.resolveConfirm(false) },
})
const c = computed(() => ui.confirm || {})
</script>

<template>
  <MdDialog v-model="open" :title="c.title" :icon="c.danger ? 'warning' : 'help'" max-width="420px">
    <p class="type-body-lg" style="margin:0; white-space:pre-wrap;">{{ c.message }}</p>
    <template #actions>
      <MdButton variant="text" @click="ui.resolveConfirm(false)">{{ c.cancelText || '取消' }}</MdButton>
      <MdButton :variant="c.danger ? 'filled' : 'filled'" :danger="c.danger" @click="ui.resolveConfirm(true)">
        {{ c.confirmText || '确定' }}
      </MdButton>
    </template>
  </MdDialog>
</template>