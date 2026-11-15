<script setup>
import { computed, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import SnackbarHost from '@/components/md/SnackbarHost.vue'
import ConfirmHost from '@/components/md/ConfirmHost.vue'
import MdDialog from '@/components/md/MdDialog.vue'
import MdTextField from '@/components/md/MdTextField.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdIcon from '@/components/md/MdIcon.vue'

const auth = useAuthStore()
const ui = useUiStore()

/* 首登强制改密（§10.3）：阻断式对话框，改密成功后放行。 */
const forcePwd = computed(() => auth.isAuthenticated && auth.mustChangePassword)
const oldPwd = ref('')
const newPwd = ref('')
const confirmPwd = ref('')
const pwdError = ref('')
const pwdLoading = ref(false)
watch(forcePwd, (v) => { if (v) { oldPwd.value = ''; newPwd.value = ''; confirmPwd.value = ''; pwdError.value = '' } })

async function submitPwd() {
  pwdError.value = ''
  if (newPwd.value.length < 8) { pwdError.value = '新密码至少 8 位'; return }
  if (newPwd.value !== confirmPwd.value) { pwdError.value = '两次输入的新密码不一致'; return }
  pwdLoading.value = true
  try {
    await auth.changePassword(oldPwd.value, newPwd.value)
    ui.success('密码已修改，欢迎使用')
  } catch (e) {
    pwdError.value = e.message || '修改失败'
  } finally {
    pwdLoading.value = false
  }
}
</script>

<template>
  <router-view v-slot="{ Component }">
    <Transition name="page" mode="out-in">
      <component :is="Component" />
    </Transition>
  </router-view>

  <SnackbarHost />
  <ConfirmHost />

  <MdDialog :model-value="forcePwd" persistent title="首次登录 · 修改初始密码" icon="lock" max-width="440px">
    <p class="type-body" style="margin:0 0 16px;">为保障账号安全，首次登录须修改初始密码（至少 8 位）。修改后即可进入工作台。</p>
    <div style="display:flex; flex-direction:column; gap:16px;">
      <MdTextField v-model="oldPwd" type="password" label="当前密码" leading-icon="key" />
      <MdTextField v-model="newPwd" type="password" label="新密码（至少 8 位）" leading-icon="lock" />
      <MdTextField v-model="confirmPwd" type="password" label="确认新密码" leading-icon="lock"
                   :error="pwdError" @enter="submitPwd" />
    </div>
    <template #actions>
      <MdButton variant="text" @click="auth.logout()">退出登录</MdButton>
      <MdButton icon="check" :loading="pwdLoading" @click="submitPwd">修改并进入</MdButton>
    </template>
  </MdDialog>
</template>

<style>
.page-enter-active, .page-leave-active { transition: opacity var(--motion-short) var(--motion-easing); }
.page-enter-from, .page-leave-to { opacity: 0; }
</style>