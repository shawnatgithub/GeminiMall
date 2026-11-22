import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import { api, ApiError } from '@/api/client'
import { useEditLease, stopEditing } from './useEditLease'

let scope, lease, identity, ctx
function state(extra = {}) {
  return { space_uid: 'a', busy: true, owner: { username: 'admin', name: 'Admin' }, generation: 1,
    edit_session_id: 'tab', token: 'secret', revision: 1, renew_after_seconds: 20,
    expires_at: new Date(Date.now() + 60000).toISOString(), server_time: new Date().toISOString(), ...extra }
}
function deferred() {
  let resolve
  const promise = new Promise(r => { resolve = r })
  return { promise, resolve }
}
beforeEach(() => {
  vi.useFakeTimers()
  vi.spyOn(api, 'acquireLease').mockImplementation(async () => state())
  vi.spyOn(api, 'renewLease').mockImplementation(async () => state())
  vi.spyOn(api, 'releaseLease').mockResolvedValue({ ok: true })
  identity = ref('a'); scope = effectScope()
  scope.run(() => { lease = useEditLease(() => identity.value) })
  ctx = { uid: 'a', current: () => identity.value === 'a' }
})
afterEach(() => { scope.stop(); vi.useRealTimers() })

it('releases an acquisition that completes after navigation', async () => {
  const pending = deferred()
  api.acquireLease.mockReturnValue(pending.promise)
  const open = lease.open(ctx, async () => ({ version: 1 }))
  identity.value = 'b'
  pending.resolve(state())
  expect(await open).toBeNull()
  expect(lease.canSubmit.value).toBe(false)
  expect(api.releaseLease).toHaveBeenCalledWith('a', expect.objectContaining({ token: 'secret' }))
})

it('renews ownership without allowing a late renewal to resurrect a canceled editor', async () => {
  await lease.open(ctx, async () => ({ version: 1 }))
  const pending = deferred(); api.renewLease.mockReturnValue(pending.promise)
  await vi.advanceTimersByTimeAsync(20000)
  expect(api.renewLease).toHaveBeenCalledTimes(1)
  await lease.cancel()
  pending.resolve(state()); await Promise.resolve(); await Promise.resolve()
  expect(lease.canSubmit.value).toBe(false)
  expect(lease.state.value).toBe('idle')
})

it('blocks saves at expiry even if the browser has not run its timers', async () => {
  await lease.open(ctx, async () => ({ version: 1 }))
  vi.setSystemTime(Date.now() + 61000)
  const write = vi.fn()
  await expect(lease.save(ctx, write)).rejects.toMatchObject({ code: 'LEASE_LOST' })
  expect(write).not.toHaveBeenCalled()
})

it('retains ownership on validation error and consumes it only after successful save', async () => {
  await lease.open(ctx, async () => ({ version: 1 }))
  await expect(lease.save(ctx, async () => { throw new ApiError(422, { code: 'VALIDATION_ERROR' }) })).rejects.toMatchObject({ status: 422 })
  expect(lease.canSubmit.value).toBe(true)
  await lease.save(ctx, async proof => ({ accepted: proof.generation }))
  expect(lease.canSubmit.value).toBe(false)
  expect(api.releaseLease).not.toHaveBeenCalled()
})

it('stops renewal when the page freezes and does not replay the draft on resume', async () => {
  await lease.open(ctx, async () => ({ version: 1 }))
  window.dispatchEvent(new Event('freeze'))
  await vi.advanceTimersByTimeAsync(20000)
  window.dispatchEvent(new Event('resume'))
  expect(api.renewLease).not.toHaveBeenCalled()
  expect(lease.state.value).toBe('lost')
  expect(lease.canSubmit.value).toBe(false)
  expect(lease.latest.value.version).toBe(1)
})

it('requires explicit reconciliation after disconnect without replaying any write', async () => {
  let version = 1
  await lease.open(ctx, async () => ({ version }))
  window.dispatchEvent(new Event('offline'))
  window.dispatchEvent(new Event('online'))
  expect(lease.canSubmit.value).toBe(false)
  version = 2
  await lease.recover()
  expect(lease.latest.value.version).toBe(2)
  expect(lease.state.value).toBe('review')
  expect(lease.canSubmit.value).toBe(false)
  lease.accept()
  expect(lease.canSubmit.value).toBe(true)
})

it('does not reuse a proof when the save outcome is unknown', async () => {
  await lease.open(ctx, async () => ({ version: 1 }))
  await expect(lease.save(ctx, async () => { throw new ApiError(0, { code: 'NETWORK_ERROR' }) })).rejects.toMatchObject({ code: 'NETWORK_ERROR' })
  expect(lease.canSubmit.value).toBe(false)
  expect(lease.state.value).toBe('lost')
})

it('invalidates pending and owned editors on logout', async () => {
  await lease.open(ctx, async () => ({ version: 1 }))
  stopEditing()
  expect(lease.canSubmit.value).toBe(false)
  expect(api.releaseLease).toHaveBeenCalledWith('a', expect.objectContaining({ token: 'secret' }))
})

it('continues renewal after a slow initial data reload', async () => {
  const data = deferred()
  const opening = lease.open(ctx, () => data.promise)
  await vi.advanceTimersByTimeAsync(25000)
  data.resolve({ version: 1 }); await opening
  await vi.advanceTimersByTimeAsync(20000)
  expect(api.renewLease).toHaveBeenCalledTimes(1)
  expect(lease.canSubmit.value).toBe(true)
})

it('permits a fresh open after disconnect during acquisition without an orphan review', async () => {
  const pending = deferred(); api.acquireLease.mockReturnValueOnce(pending.promise)
  const opening = lease.open(ctx, async () => ({ version: 1 }))
  window.dispatchEvent(new Event('offline'))
  pending.resolve(state()); await opening
  expect(lease.canSubmit.value).toBe(false)
  expect(await lease.open(ctx, async () => ({ version: 2 }))).toEqual({ version: 2 })
})

it('preserves reconciliation state when the notification connection disconnects', async () => {
  await lease.open(ctx, async () => ({ version: 1 }))
  window.dispatchEvent(new Event('collaboration-disconnected'))
  expect(lease.canSubmit.value).toBe(false)
  expect(lease.state.value).toBe('lost')
  expect(lease.latest.value.version).toBe(1)
})

it('opens an editor on LAN origins where randomUUID is unavailable', async () => {
  vi.stubGlobal('crypto', { getRandomValues: globalThis.crypto.getRandomValues.bind(globalThis.crypto) })
  vi.resetModules()
  const module = await import('./useEditLease')
  let lanLease
  scope.run(() => { lanLease = module.useEditLease(() => identity.value) })
  vi.stubGlobal('fetch', async (url, options) => new Response(JSON.stringify({
    ...state(), edit_session_id: JSON.parse(options.body).edit_session_id,
  })))
  expect(await lanLease.open(ctx, async () => ({ version: 1 }))).toEqual({ version: 1 })
  expect(lanLease.canSubmit.value).toBe(true)
})

it('never opens after its current-data reload fails', async () => {
  expect(await lease.open(ctx, async () => { throw new Error('Reload failed') })).toBeNull()
  expect(lease.canSubmit.value).toBe(false)
  expect(lease.message.value).toContain('Reload failed')
  expect(api.releaseLease).toHaveBeenCalledTimes(1)
})
