import { defineStore } from 'pinia'

/* 全局 UI：主题、Snackbar 队列、响应式断点、移动 Sheet、确认对话框。 */
export const useUiStore = defineStore('ui', {
  state: () => ({
    theme: localStorage.getItem('choukai_theme') || 'system',
    snackbars: [],
    _snackId: 0,
    windowWidth: window.innerWidth,
    confirm: null,        // { title, message, confirmText, danger, resolve }
    mobileSheet: 'peek',  // peek | half | full
    legendOpen: window.innerWidth >= 992,   // 移动端默认收起图例，避免遮挡地图
  }),
  getters: {
    /* 断点（FR-12.1）：≥1280 三列；992–1279 右列收起；<992 移动 */
    breakpoint: (s) => (s.windowWidth >= 1280 ? 'desktop' : s.windowWidth >= 992 ? 'tablet' : 'mobile'),
    isMobile: (s) => s.windowWidth < 992,
    isTablet: (s) => s.windowWidth >= 992 && s.windowWidth < 1280,
    isDesktop: (s) => s.windowWidth >= 1280,
    resolvedTheme: (s) => {
      if (s.theme !== 'system') return s.theme
      return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
    },
  },
  actions: {
    init() {
      this.applyTheme()
      window.matchMedia?.('(prefers-color-scheme: dark)').addEventListener?.('change', () => {
        if (this.theme === 'system') this.applyTheme()
      })
      window.addEventListener('resize', () => { this.windowWidth = window.innerWidth })
    },
    setTheme(t) {
      this.theme = t
      localStorage.setItem('choukai_theme', t)
      this.applyTheme()
    },
    applyTheme() {
      document.documentElement.setAttribute('data-theme', this.resolvedTheme)
    },
    snack(message, { type = 'info', timeout = 3500, action = null } = {}) {
      const id = ++this._snackId
      this.snackbars.push({ id, message, type, action })
      if (timeout > 0) setTimeout(() => this.dismiss(id), timeout)
      return id
    },
    success(msg, opts) { return this.snack(msg, { ...opts, type: 'success' }) },
    error(msg, opts) { return this.snack(msg, { ...opts, type: 'error', timeout: 5000 }) },
    dismiss(id) { this.snackbars = this.snackbars.filter((s) => s.id !== id) },
    /* Promise 化确认对话框 */
    ask({ title, message, confirmText = '确定', cancelText = '取消', danger = false }) {
      return new Promise((resolve) => {
        this.confirm = { title, message, confirmText, cancelText, danger, resolve }
      })
    },
    resolveConfirm(ok) {
      const c = this.confirm
      this.confirm = null
      c?.resolve(ok)
    },
    setSheet(v) { this.mobileSheet = v },
  },
})