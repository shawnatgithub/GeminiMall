import { defineStore } from 'pinia'
import { api, getToken } from '@/api/client'
import { consumeEvents } from '@/api/eventStream'
import { useMapStore } from './map'

// Connections and timers are runtime resources, not persisted Pinia state.
const runs = new WeakMap()
const disconnectEditors = () => window.dispatchEvent(new Event('collaboration-disconnected'))

export const useCollaborationStore = defineStore('collaboration', {
  state: () => ({ status: 'idle', cursor: null, revisions: {}, leases: {}, epoch: 0, clock: Date.now() }),
  getters: {
    stamp: s => uids => JSON.stringify([s.epoch, ...uids.map(uid => s.revisions[uid] || 0)]),
    owner: s => uid => s.leases[uid]?.deadline > s.clock ? s.leases[uid].owner : null,
  },
  actions: {
    start({ revalidate } = {}) {
      if (runs.has(this) || !getToken()) return
      const map = useMapStore()
      const run = { stopped: false, controller: null, retry: null, watchdog: null, refresh: null, failures: 0 }
      runs.set(this, run)
      const current = () => runs.get(this) === run && !run.stopped
      const activity = () => {
        if (!current()) return
        if (run.refreshOnConnect) {
          run.refreshOnConnect = false
          this.epoch++
          refresh()
        }
        this.status = 'live'
        if (Date.now() - run.connectedAt >= 15000) run.failures = 0
        clearTimeout(run.watchdog)
        run.watchdog = setTimeout(() => { disconnectEditors(); run.controller?.abort() }, 35000)
      }
      const refresh = (delay = 50) => {
        if (!current() || run.refresh) return
        run.refresh = setTimeout(async () => {
          run.refresh = null
          if (!current()) return
          await map.refresh()
          if (current() && ['stale', 'error'].includes(map.mapStatus)) refresh(1000)
        }, delay)
      }
      const authorize = async () => {
        if (!current()) return
        this.stop(); this.status = 'auth_required'; disconnectEditors()
        await revalidate?.()
      }
      const connect = async () => {
        if (!current()) return
        clearTimeout(run.retry); run.retry = null
        const controller = new AbortController()
        run.controller = controller
        let reset = false
        try {
          // Also bound initial headers/snapshot waits; a hanging proxy must not
          // leave the UI claiming a healthy connection indefinitely.
          clearTimeout(run.watchdog)
          run.watchdog = setTimeout(() => controller.abort(), 35000)
          if (this.cursor == null) {
            this.status = 'connecting'
            const layer = map.layer, floor = map.floor, seq = map._reqSeq
            const result = await api.collaborationSnapshot(layer, floor, controller.signal)
            if (!current()) return
            controller.signal.throwIfAborted()
            if (!Number.isSafeInteger(result.cursor) || result.cursor < 0) throw new Error('Invalid snapshot cursor')
            this.cursor = result.cursor; this.revisions = result.revisions; this.leases = {}
            for (const [uid, lease] of Object.entries(result.leases)) this.setLease(uid, lease)
            this.epoch++
            if (map.layer === layer && map.floor === floor && map._reqSeq === seq) {
              ++map._reqSeq
              map.applyState(result.map)
            } else refresh()
          }
          run.connectedAt = Date.now()
          await consumeEvents(this.cursor, controller.signal, async frame => {
            if (!current()) return
            if (frame.event === 'auth_required') { await authorize(); return }
            if (frame.event === 'resync') { reset = true; controller.abort(); return }
            if (frame.event !== 'change') return
            const event = frame.data
            if (!Number.isSafeInteger(event.cursor) || String(event.cursor) !== frame.id) {
              reset = true; controller.abort(); return
            }
            if (event.cursor <= this.cursor) return
            if (event.cursor !== this.cursor + 1) { reset = true; controller.abort(); return }
            const uid = event.space_uid
            if (event.kind === 'lease_acquired' || event.kind === 'lease_renewed') this.setLease(uid, event.payload)
            else if (event.kind === 'lease_released') delete this.leases[uid]
            else {
              if (uid) {
                delete this.leases[uid]
                this.revisions[uid] = Math.max(this.revisions[uid] || 0, event.revision || 0)
              } else this.epoch++
              // 楼层发布事件没有 space_uid, 但必须丢掉那个楼层的 svg 缓存, 否则旧几何常驻。
              if (event.kind === 'plan_revision_published') map.onReleasePublished(event.payload?.floor)
              refresh()
              if (event.kind === 'permissions_changed') await revalidate?.()
            }
            if (current()) { this.cursor = event.cursor; run.failures = 0 }
          }, activity)
        } catch (error) {
          if (current() && [401, 403].includes(error.status)) { await authorize(); return }
        } finally {
          clearTimeout(run.watchdog)
        }
        if (!current()) return
        disconnectEditors()
        run.refreshOnConnect = true
        this.status = 'reconnecting'
        if (reset) this.cursor = null
        run.retry = setTimeout(connect, Math.min(1000 * 2 ** run.failures, 10000))
        run.failures = Math.min(run.failures + 1, 4)
      }
      run.tick = setInterval(() => { this.clock = Date.now() }, 1000)
      run.offline = () => { disconnectEditors(); run.controller?.abort() }
      run.online = () => {
        if (run.retry && current()) { clearTimeout(run.retry); run.retry = null; void connect() }
      }
      run.visible = () => {
        if (document.visibilityState === 'visible') {
          // Reconnect from the last cursor after suspension, never replay writes.
          if (run.retry) run.online()
          else run.controller?.abort()
        }
      }
      window.addEventListener('offline', run.offline)
      window.addEventListener('online', run.online)
      window.addEventListener('freeze', run.offline)
      window.addEventListener('resume', run.online)
      document.addEventListener('visibilitychange', run.visible)
      void connect()
    },
    setLease(uid, lease) {
      const remaining = Date.parse(lease.expires_at) - Date.parse(lease.server_time)
      this.clock = Date.now()
      if (lease.busy && remaining > 0) this.leases[uid] = { ...lease, deadline: Date.now() + remaining }
      else delete this.leases[uid]
    },
    stop() {
      const run = runs.get(this)
      if (run) {
        run.stopped = true; runs.delete(this)
        ++useMapStore()._reqSeq
        run.controller?.abort()
        clearTimeout(run.retry); clearTimeout(run.watchdog); clearTimeout(run.refresh); clearInterval(run.tick)
        window.removeEventListener('offline', run.offline)
        window.removeEventListener('online', run.online)
        window.removeEventListener('freeze', run.offline)
        window.removeEventListener('resume', run.online)
        document.removeEventListener('visibilitychange', run.visible)
      }
      this.status = 'idle'; this.cursor = null; this.leases = {}; this.revisions = {}
    },
  },
})
