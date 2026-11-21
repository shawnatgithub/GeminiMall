import { describe, expect, it, vi } from 'vitest'
import { api } from './client'

function respond(status, payload) {
  vi.stubGlobal('fetch', async () => new Response(JSON.stringify(payload), { status }))
}

describe('explicit shop ownership transport', () => {
  it.each([
    ['patchSpace', ['a', { version: 2 }]],
    ['codeChange', ['a', { version: 2 }]],
    ['patchNode', ['a', 'node', { version: 2 }]],
    ['createNode', ['a', { layer_id: 'tc' }]],
    ['deleteNode', ['a', 'node', 2, 'tc']],
    ['patchCondition', ['a', 'condition', { version: 2 }]],
    ['createCondition', ['a', {}]],
    ['patchIssue', ['a', 'issue', { version: 2 }]],
    ['createIssue', ['a', {}]],
  ])('%s sends only the supplied immutable proof', async (method, args) => {
    const calls = []
    vi.stubGlobal('fetch', async (url, options) => {
      calls.push({ url, ...options })
      return new Response('{}', { status: 200 })
    })
    await api[method](...args, { edit_session_id: 'tab-a', token: 'opaque-a', generation: 7 })
    await api.space('b')
    expect(calls[0].headers).toMatchObject({ 'X-Edit-Session': 'tab-a', 'X-Lease-Token': 'opaque-a', 'X-Lease-Generation': '7' })
    expect(calls[1].headers['X-Lease-Token']).toBeUndefined()
    expect(calls[0].body || '').not.toContain('opaque-a')
  })
})

describe('API error envelopes', () => {
  it.each([false, true])('preserves conflict details (nested=%s)', async (nested) => {
    const payload = { code: 'VERSION_CONFLICT', message: 'Another editor saved', details: { current_version: 9, latest: { name: 'Current' } } }
    respond(409, nested ? { detail: payload } : payload)
    await expect(api.patchSpace('shop-a', { version: 1 })).rejects.toMatchObject({
      status: 409, ...payload,
    })
  })

  it('preserves legacy validation field errors', async () => {
    const errors = [{ loc: ['body', 'version'], msg: 'Field required', type: 'missing' }]
    respond(422, { detail: errors })
    await expect(api.patchSpace('shop-a', {})).rejects.toMatchObject({
      code: 'VALIDATION_ERROR', details: errors,
    })
  })

  it('keeps string HTTP errors actionable', async () => {
    respond(403, { detail: 'Permission denied' })
    await expect(api.patchSpace('shop-a', {})).rejects.toMatchObject({
      status: 403, message: 'Permission denied',
    })
  })
})
