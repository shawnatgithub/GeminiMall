<script setup>
/* MD3 Snackbar 宿主：渲染 ui.snackbars 队列（inverse-surface）。 */
import { useUiStore } from '@/stores/ui'
import MdIcon from './MdIcon.vue'
const ui = useUiStore()
const ICONS = { success: 'check_circle', error: 'error', info: 'info', warning: 'warning' }
</script>

<template>
  <Teleport to="body">
    <div class="snackbar-host">
      <TransitionGroup name="snack">
        <div v-for="s in ui.snackbars" :key="s.id" :class="['snackbar', `snackbar--${s.type}`]" role="status">
          <MdIcon :name="ICONS[s.type] || 'info'" :size="20" class="snackbar__icon" />
          <span class="snackbar__msg">{{ s.message }}</span>
          <button v-if="s.action" type="button" class="snackbar__action" @click="s.action.onClick?.(); ui.dismiss(s.id)">
            {{ s.action.label }}
          </button>
          <button type="button" class="snackbar__close" aria-label="关闭" @click="ui.dismiss(s.id)">
            <MdIcon name="close" :size="18" />
          </button>
        </div>
      </TransitionGroup>
    </div>
  </Teleport>
</template>

<style scoped>
.snackbar-host { position: fixed; bottom: 24px; left: 50%; transform: translateX(-50%); z-index: 2000; display: flex; flex-direction: column; gap: 8px; align-items: center; width: min(560px, calc(100vw - 32px)); pointer-events: none; }
.snackbar { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 48px; padding: 8px 12px 8px 16px; border-radius: var(--shape-xs); background: var(--md-inverse-surface); color: var(--md-inverse-on-surface); box-shadow: var(--elev-3); pointer-events: auto; }
.snackbar__icon { flex-shrink: 0; }
.snackbar--success .snackbar__icon { color: #a5d6a7; }
.snackbar--error .snackbar__icon { color: #ffb4ab; }
.snackbar--warning .snackbar__icon { color: #ffd54f; }
.snackbar__msg { flex: 1; font-size: .875rem; line-height: 1.3; }
.snackbar__action { border: none; background: transparent; color: var(--md-inverse-primary); font-weight: 600; font-size: .875rem; padding: 8px; border-radius: var(--shape-xs); white-space: nowrap; }
.snackbar__close { display: inline-flex; align-items: center; justify-content: center; width: 32px; height: 32px; border: none; background: transparent; color: var(--md-inverse-on-surface); border-radius: var(--shape-full); opacity: .7; }
.snack-enter-active, .snack-leave-active { transition: all var(--motion-medium) var(--motion-easing-emphasized); }
.snack-enter-from { opacity: 0; transform: translateY(16px); }
.snack-leave-to { opacity: 0; transform: translateY(8px) scale(.96); }
</style>