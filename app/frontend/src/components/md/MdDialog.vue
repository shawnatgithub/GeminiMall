<script setup>
/* MD3 对话框：scrim + 缩放进入，Esc/点击遮罩关闭（persistent 除外）。 */
import { watch } from 'vue'
import MdIconButton from './MdIconButton.vue'
import MdIcon from './MdIcon.vue'
const props = defineProps({
  modelValue: { type: Boolean, default: false },
  title: { type: String, default: '' },
  icon: { type: String, default: '' },
  maxWidth: { type: String, default: '560px' },
  persistent: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue'])
function close() { if (!props.persistent && !props.loading) emit('update:modelValue', false) }
function onKey(e) { if (e.key === 'Escape') close() }
watch(() => props.modelValue, (v) => {
  if (v) window.addEventListener('keydown', onKey)
  else window.removeEventListener('keydown', onKey)
})
</script>

<template>
  <Teleport to="body">
    <Transition name="dlg">
      <div v-if="modelValue" class="md-dialog-scrim" @click.self="close">
        <div class="md-dialog anim-scale" role="dialog" aria-modal="true" :style="{ maxWidth }">
          <div v-if="title || icon" class="md-dialog__head">
            <MdIcon v-if="icon" :name="icon" :size="24" class="md-dialog__icon" />
            <h2 class="md-dialog__title type-headline">{{ title }}</h2>
            <MdIconButton v-if="!persistent" icon="close" title="关闭" @click="close" />
          </div>
          <div class="md-dialog__body"><slot /></div>
          <div v-if="$slots.actions" class="md-dialog__actions"><slot name="actions" /></div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.md-dialog-scrim { position: fixed; inset: 0; z-index: 1000; background: rgb(0 0 0 / .45); display: flex; align-items: center; justify-content: center; padding: 24px; }
.md-dialog { width: 100%; max-height: calc(100vh - 48px); display: flex; flex-direction: column; background: var(--md-surface-container-high); border-radius: var(--shape-xl); box-shadow: var(--elev-5); overflow: hidden; }
.md-dialog__head { display: flex; align-items: center; gap: 12px; padding: 24px 24px 0; }
.md-dialog__icon { color: var(--md-primary); }
.md-dialog__title { flex: 1; margin: 0; color: var(--md-on-surface); }
.md-dialog__body { padding: 16px 24px; overflow-y: auto; color: var(--md-on-surface-variant); }
.md-dialog__actions { display: flex; justify-content: flex-end; gap: 8px; padding: 16px 24px 24px; }
.dlg-enter-active, .dlg-leave-active { transition: opacity var(--motion-medium) var(--motion-easing); }
.dlg-enter-from, .dlg-leave-to { opacity: 0; }
</style>