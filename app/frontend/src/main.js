import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import { useAuthStore } from './stores/auth'
import { useUiStore } from './stores/ui'
import './styles/base.css'

const app = createApp(App)
const pinia = createPinia()
app.use(pinia)

const ui = useUiStore(pinia)
ui.init()

const auth = useAuthStore(pinia)
auth.bindUnauthorized(router)
/* 先恢复会话再安装路由：避免硬刷新时初始导航误判未登录而跳登录页。 */
auth.restore().finally(() => {
  app.use(router)
  app.mount('#app')
})