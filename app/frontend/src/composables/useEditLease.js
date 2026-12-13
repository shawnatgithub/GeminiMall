import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { api, ApiError } from '@/api/client'

// Memory-only tab identity and proofs: cloned tabs must compete normally.
const tabSession = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
const editors = new Set()
export function stopEditing() { for (const cancel of editors) cancel() }

export function useEditLease(identity) {
  const state = ref('idle')
  const message = ref('')
  const latest = shallowRef(null)
  let active = null
  let renewalTimer, expiryTimer
  let disposed = false
  const canSubmit = computed(() => state.value === 'owned')

  function stopTimers() { clearTimeout(renewalTimer); clearTimeout(expiryTimer) }
  function current(a) { return !disposed && active === a && a.ctx.current() }
  function valid(a) {
    return current(a) && !!a.proof && Date.now() < a.deadline && performance.now() < a.monotonicDeadline
  }
  function lost(text = 'Editing ownership was lost. Your draft is preserved; reconnect and review current data before saving.') {
    stopTimers()
    if (active) {
      state.value = state.value === 'opening' ? 'error' : 'lost'
      message.value = text
    }
  }
  async function release(a) {
    if (a?.proof) {
      const proof = a.proof; a.proof = null
      try { await api.releaseLease(a.ctx.uid, proof) } catch { /* Expiry also releases abandoned ownership. */ }
    }
  }
  function cancel() {
    const a = active
    active = null; stopTimers(); state.value = 'idle'; message.value = ''; latest.value = null
    return release(a)
  }
  function schedule(a, response, sentAt) {
    const remaining = Date.parse(response.expires_at) - Date.parse(response.server_time) - (Date.now() - sentAt)
    a.deadline = Date.now() + remaining
    a.monotonicDeadline = performance.now() + remaining
    a.renewAfter = (response.renew_after_seconds || 20) * 1000
    arm(a)
  }
  function arm(a) {
    stopTimers()
    if (!valid(a)) { lost(); return }
    expiryTimer = setTimeout(() => { if (current(a)) lost() }, Math.min(a.deadline - Date.now(), a.monotonicDeadline - performance.now()))
    renewalTimer = setTimeout(() => renew(a), a.renewAfter)
  }
  async function renew(a) {
    if (!valid(a) || !['owned', 'review'].includes(state.value)) return
    const sentAt = Date.now()
    a.renewing = api.renewLease(a.ctx.uid, a.proof)
    try {
      const response = await a.renewing
      if (current(a) && ['owned', 'review'].includes(state.value)) schedule(a, response, sentAt)
    } catch (e) { if (current(a)) lost(e.message) }
    finally { a.renewing = null }
  }
  function describe(error) {
    const owner = error.details?.owner
    return owner ? `Read-only: ${owner.name || owner.username} is editing this shop.` : error.message
  }
  async function acquire(a, reviewing) {
    state.value = reviewing ? 'recovering' : 'opening'; message.value = ''
    const expectedState = state.value
    const sentAt = Date.now()
    let proof
    try {
      const response = await api.acquireLease(a.ctx.uid, tabSession)
      proof = Object.freeze({ edit_session_id: response.edit_session_id, token: response.token, generation: response.generation })
      if (!current(a) || state.value !== expectedState) {
        await release({ ctx: a.ctx, proof }); return null
      }
      a.proof = proof
      schedule(a, response, sentAt)
      const data = await a.load()
      if (!current(a) || state.value !== expectedState || !valid(a)) { await release(a); return null }
      if (data == null) throw new Error('This record is no longer available. Cancel and refresh the shop.')
      latest.value = data
      state.value = reviewing ? 'review' : 'owned'
      arm(a)
      return data
    } catch (e) {
      if (current(a)) {
        stopTimers(); await release(a)
        if (current(a)) { state.value = reviewing ? 'lost' : 'error'; message.value = describe(e) }
      }
      return null
    }
  }
  async function open(ctx, load) {
    if (disposed || !ctx.current() || (active && !['idle', 'error'].includes(state.value))) return null
    const a = { ctx, load, proof: null }
    active = a
    return acquire(a, false)
  }
  async function recover() {
    const a = active
    if (!a || !current(a) || state.value !== 'lost') return
    state.value = 'recovering'
    await release(a)
    if (current(a)) await acquire(a, true)
  }
  function accept() {
    if (state.value !== 'review') return
    if (!valid(active)) { lost(); return }
    state.value = 'owned'; message.value = ''
  }
  async function save(ctx, write) {
    const a = active
    if (!a || a.ctx !== ctx || state.value !== 'owned' || !valid(a)) {
      if (a && state.value === 'owned') lost()
      throw new ApiError(409, { code: 'LEASE_LOST', message: 'Reacquire ownership and reconcile the draft before saving.' })
    }
    if (a.renewing) await a.renewing.catch(() => {})
    if (state.value !== 'owned' || !valid(a)) throw new ApiError(409, { code: 'LEASE_LOST', message: 'Editing ownership expired.' })
    state.value = 'saving'; stopTimers()
    try {
      const result = await write(a.proof)
      a.proof = null
      if (current(a)) { active = null; state.value = 'idle'; message.value = ''; stopTimers() }
      return result
    } catch (e) {
      if (current(a)) {
        if (!e.status || e.status >= 500 || e.status === 401 || e.status === 403 || e.code?.startsWith('LEASE_') || e.code === 'VERSION_CONFLICT' || state.value === 'lost' || !valid(a)) lost(e.message)
        else { state.value = 'owned'; arm(a) }
      }
      throw e
    }
  }
  const disconnect = () => lost()
  const checkExpiry = () => { if (active?.proof && !valid(active)) lost() }
  watch(identity, cancel, { flush: 'sync' })
  window.addEventListener('collaboration-disconnected', disconnect)
  window.addEventListener('offline', disconnect)
  window.addEventListener('pagehide', disconnect)
  window.addEventListener('freeze', disconnect)
  window.addEventListener('focus', checkExpiry)
  window.addEventListener('resume', checkExpiry)
  document.addEventListener('visibilitychange', checkExpiry)
  editors.add(cancel)
  onScopeDispose(() => {
    cancel(); disposed = true; editors.delete(cancel)
    window.removeEventListener('collaboration-disconnected', disconnect)
    window.removeEventListener('offline', disconnect)
    window.removeEventListener('pagehide', disconnect)
    window.removeEventListener('freeze', disconnect)
    window.removeEventListener('focus', checkExpiry)
    window.removeEventListener('resume', checkExpiry)
    document.removeEventListener('visibilitychange', checkExpiry)
  })
  return { state, message, latest, canSubmit, open, save, cancel, recover, accept }
}
