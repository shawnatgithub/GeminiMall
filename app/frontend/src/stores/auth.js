import { defineStore } from 'pinia'
import { api, setToken, getToken, onUnauthorized } from '@/api/client'
import { stopEditing } from '@/composables/useEditLease'
import { useCollaborationStore } from './collaboration'

export const useAuthStore = defineStore('auth', {
  state: () => ({
    token: getToken(),
    user: null,
    mustChangePassword: false,
    ready: false,
  }),
  getters: {
    isAuthenticated: (s) => !!s.token && !!s.user,
    role: (s) => s.user?.role || 'viewer',
    isAdmin: (s) => s.user?.role === 'admin',
    isBiz: (s) => s.user?.role === 'business_admin',
    isPatrol: (s) => s.user?.role === 'patrol',
    isViewer: (s) => s.user?.role === 'viewer',
    managedLayers: (s) => s.user?.managed_layers || [],
    displayName: (s) => s.user?.name || s.user?.username || '',
    /* UX-05 默认图层优先级：个人偏好 > 负责图层首项 > 全局 TC */
    defaultLayer: (s) => s.user?.default_layer || (s.user?.managed_layers || [])[0] || 'tc',
    defaultFloor: (s) => s.user?.default_floor || 'L1',
    canManage: (s) => s.user?.role === 'admin',
    canImport: (s) => ['admin', 'business_admin'].includes(s.user?.role),
  },
  actions: {
    canWriteLayer(layer) {
      if (this.isAdmin) return true
      if (this.isBiz || this.isPatrol) return this.managedLayers.includes(layer)
      return false
    },
    async login(username, password) {
      const res = await api.login(username, password)
      setToken(res.token)
      this.token = res.token
      this.user = res.user
      this.mustChangePassword = res.must_change_password
      this.ready = true
      return res
    },
    async changePassword(oldPwd, newPwd) {
      const res = await api.changePassword(oldPwd, newPwd)
      if (res.token) { setToken(res.token); this.token = res.token }
      this.mustChangePassword = false
      if (this.user) this.user.must_change_password = false
      return res
    },
    async restore() {
      if (!this.token) { this.ready = true; return }
      try {
        this.user = await api.me()
        this.mustChangePassword = !!this.user.must_change_password
      } catch (e) {
        this.clear()
      } finally {
        this.ready = true
      }
    },
    async logout() {
      useCollaborationStore().stop()
      stopEditing()
      try { await api.logout() } catch { /* 忽略网络错误，本地仍清除 */ }
      this.clear()
    },
    clear() {
      useCollaborationStore().stop()
      stopEditing()
      setToken('')
      this.token = ''
      this.user = null
      this.mustChangePassword = false
    },
    bindUnauthorized(router) {
      onUnauthorized(() => {
        this.clear()
        if (router.currentRoute.value.name !== 'login') router.replace({ name: 'login' })
      })
    },
  },
})