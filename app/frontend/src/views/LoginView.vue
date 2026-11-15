<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import MdTextField from '@/components/md/MdTextField.vue'
import MdButton from '@/components/md/MdButton.vue'
import MdIcon from '@/components/md/MdIcon.vue'

const router = useRouter()
const auth = useAuthStore()
const ui = useUiStore()
const username = ref('')
const password = ref('')
const error = ref('')
const loading = ref(false)
const showPwd = ref(false)

const demos = [
  { u: 'admin', p: 'Admin@2026', role: '系统管理员' },
  { u: 'biz_leasing', p: 'Biz@2026', role: '招商业务管理员' },
  { u: 'patrol', p: 'Patrol@2026', role: '巡场员' },
  { u: 'viewer', p: 'View@2026', role: '只读账号' },
]

async function submit() {
  error.value = ''
  if (!username.value || !password.value) { error.value = '请输入账号与密码'; return }
  loading.value = true
  try {
    await auth.login(username.value.trim(), password.value)
    ui.success(`欢迎，${auth.displayName}`)
    router.replace({ name: 'workspace' })
  } catch (e) {
    error.value = e.message || '登录失败'
  } finally {
    loading.value = false
  }
}
function fill(d) { username.value = d.u; password.value = d.p; error.value = '' }
</script>

<template>
  <div class="login">
    <!-- 品牌面板：蓝图网格 + 主色渐变（ subject-specific 艺术方向） -->
    <aside class="login__brand">
      <div class="login__grid" />
      <div class="login__brand-inner">
        <span class="login__logo"><MdIcon name="domain" :size="40" /></span>
        <h1 class="login__headline">筹开空间数字化平台</h1>
        <p class="login__tagline">购物中心开业筹备期 · 店铺区域 MVP</p>
        <ul class="login__features">
          <li><MdIcon name="map" :size="20" /> L1 / B1 发布版底图 · 97 个编码铺位</li>
          <li><MdIcon name="layers" :size="20" /> 招商 · TC · 工程条件 · 查验整改 四图层</li>
          <li><MdIcon name="schedule" :size="20" /> 今日实时状态 · 事实口径开业风险</li>
          <li><MdIcon name="directions_walk" :size="20" /> 桌面三列工作区 · 移动巡场闭环</li>
        </ul>
      </div>
      <div class="login__brand-foot type-label">川师南商业 · 内网部署 · Material Design 3</div>
    </aside>

    <!-- 登录卡片 -->
    <main class="login__panel">
      <div class="login__card anim-slide-up">
        <div class="login__card-head">
          <h2 class="type-headline" style="margin:0;">登录工作台</h2>
          <p class="type-body" style="margin:4px 0 0; color:var(--md-on-surface-variant);">使用项目账号登录，首次登录须修改初始密码。</p>
        </div>
        <form class="login__form" @submit.prevent="submit">
          <MdTextField v-model="username" label="账号" leading-icon="person" placeholder="如 admin" />
          <MdTextField v-model="password" :type="showPwd ? 'text' : 'password'" label="密码" leading-icon="lock"
                       :trailing-icon="showPwd ? 'visibility_off' : 'visibility'"
                       @trailing-click="showPwd = !showPwd" @enter="submit" />
          <p v-if="error" class="login__error type-body"><MdIcon name="error" :size="18" /> {{ error }}</p>
          <MdButton type="submit" variant="filled" block icon="logout" :loading="loading">登录</MdButton>
        </form>

        <div class="login__demos">
          <p class="type-label" style="margin:0 0 8px; color:var(--md-on-surface-variant);">演示账号（点击快速填充）</p>
          <div class="login__demo-grid">
            <button v-for="d in demos" :key="d.u" type="button" class="login__demo state-layer" @click="fill(d)">
              <span class="type-label-lg">{{ d.u }}</span>
              <span class="type-label-sm" style="color:var(--md-on-surface-variant);">{{ d.role }}</span>
            </button>
          </div>
        </div>
      </div>
    </main>
  </div>
</template>

<style scoped>
.login { display: grid; grid-template-columns: 1.1fr 1fr; height: 100vh; overflow: hidden; }
.login__brand { position: relative; display: flex; flex-direction: column; justify-content: center; padding: 64px; overflow: hidden;
  background: linear-gradient(135deg, #0b57d0 0%, #0842a0 45%, #062e6f 100%); color: #fff; }
.login__grid { position: absolute; inset: 0; opacity: .18;
  background-image: linear-gradient(rgba(255,255,255,.5) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,.5) 1px, transparent 1px);
  background-size: 40px 40px; mask-image: radial-gradient(circle at 30% 40%, #000 0%, transparent 75%); }
.login__brand-inner { position: relative; z-index: 1; max-width: 460px; }
.login__logo { display: inline-flex; align-items: center; justify-content: center; width: 72px; height: 72px; border-radius: var(--shape-lg); background: rgba(255,255,255,.16); backdrop-filter: blur(4px); margin-bottom: 28px; }
.login__headline { font-size: 2.5rem; line-height: 1.2; font-weight: 500; margin: 0 0 12px; }
.login__tagline { font-size: 1.125rem; opacity: .85; margin: 0 0 36px; }
.login__features { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 16px; }
.login__features li { display: flex; align-items: center; gap: 12px; font-size: .9375rem; opacity: .92; }
.login__brand-foot { position: absolute; bottom: 32px; left: 64px; opacity: .6; z-index: 1; }
.login__panel { display: flex; align-items: center; justify-content: center; padding: 32px; background: var(--md-surface); overflow-y: auto; }
.login__card { width: 100%; max-width: 420px; }
.login__card-head { margin-bottom: 28px; }
.login__form { display: flex; flex-direction: column; gap: 18px; }
.login__error { display: flex; align-items: center; gap: 8px; margin: 0; color: var(--md-error); }
.login__demos { margin-top: 32px; padding-top: 24px; border-top: 1px solid var(--md-outline-variant); }
.login__demo-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.login__demo { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; padding: 10px 14px; border: 1px solid var(--md-outline-variant); border-radius: var(--shape-md); background: var(--md-surface-container-low); color: var(--md-on-surface); text-align: left; }
@media (max-width: 900px) {
  .login { grid-template-columns: 1fr; }
  .login__brand { display: none; }
}
</style>