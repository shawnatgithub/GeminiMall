<script setup>
/* MD3 下拉菜单：触发器插槽 + 弹出列表，外部点击/Esc 关闭。 */
import { ref, onMounted, onBeforeUnmount } from 'vue'
import MdIcon from './MdIcon.vue'
const props = defineProps({
  items: { type: Array, default: () => [] },  // [{label,icon,value,danger,disabled,divider}]
  align: { type: String, default: 'right' },
})
const emit = defineEmits(['select'])
const open = ref(false)
const root = ref(null)
function toggle() { open.value = !open.value }
function pick(it) {
  if (it.disabled || it.divider) return
  open.value = false
  emit('select', it.value, it)
}
function onDoc(e) { if (root.value && !root.value.contains(e.target)) open.value = false }
function onKey(e) { if (e.key === 'Escape') open.value = false }
onMounted(() => { document.addEventListener('click', onDoc); document.addEventListener('keydown', onKey) })
onBeforeUnmount(() => { document.removeEventListener('click', onDoc); document.removeEventListener('keydown', onKey) })
</script>

<template>
  <div ref="root" class="md-menu">
    <div @click="toggle"><slot name="trigger" /></div>
    <Transition name="menu">
      <div v-if="open" :class="['md-menu__list', `md-menu__list--${align}`]" role="menu">
        <template v-for="(it, i) in items" :key="i">
          <div v-if="it.divider" class="md-menu__divider" />
          <button v-else type="button" role="menuitem" :disabled="it.disabled"
                  :class="['md-menu__item', 'state-layer', { 'is-danger': it.danger, 'is-disabled': it.disabled }]"
                  @click="pick(it)">
            <MdIcon v-if="it.icon" :name="it.icon" :size="20" />
            <span>{{ it.label }}</span>
          </button>
        </template>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
.md-menu { position: relative; display: inline-flex; }
.md-menu__list { position: absolute; top: calc(100% + 4px); z-index: 200; min-width: 200px; padding: 8px 0; background: var(--md-surface-container); border-radius: var(--shape-xs); box-shadow: var(--elev-2); }
.md-menu__list--right { right: 0; }
.md-menu__list--left { left: 0; }
.md-menu__item { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 44px; padding: 0 16px; border: none; background: transparent; color: var(--md-on-surface); font-size: .875rem; text-align: left; }
.md-menu__item.is-danger { color: var(--md-error); }
.md-menu__item.is-disabled { opacity: .38; pointer-events: none; }
.md-menu__divider { height: 1px; margin: 8px 0; background: var(--md-outline-variant); }
.menu-enter-active, .menu-leave-active { transition: opacity var(--motion-short) var(--motion-easing), transform var(--motion-short) var(--motion-easing); }
.menu-enter-from, .menu-leave-to { opacity: 0; transform: translateY(-6px); }
</style>