import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, setToken } from './client'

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

describe('refresh flow transport', () => {
  // 钩子只套在本 describe 内: 上面两组用例自己 stub fetch, 套到文件顶层会互相干扰
  const json = (data, init = {}) => new Response(JSON.stringify(data),
    { status: 200, headers: { 'Content-Type': 'application/json' }, ...init })

  beforeEach(() => { setToken('t'); vi.stubGlobal('fetch', vi.fn()) })
  afterEach(() => { vi.unstubAllGlobals(); setToken('') })

  it('lists and reads revisions under /api/revisions', async () => {
    fetch.mockResolvedValue(json({ items: [] }))
    await api.revisions({ floor: 'L2', status: 'adjudicating' })
    expect(fetch.mock.calls[0][0]).toBe('/api/revisions?floor=L2&status=adjudicating')
    await api.revisionZones('abc')
    expect(fetch.mock.calls[1][0]).toBe('/api/revisions/abc/zones')
  })

  it('puts adjudications with the CAS version in the body', async () => {
    fetch.mockResolvedValue(json({ refresh_version: 8 }))
    await api.putAdjudications('abc', { adjudications: [], expected_version: 7 })
    const [url, init] = fetch.mock.calls[0]
    expect(url).toBe('/api/revisions/abc/adjudications')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(init.body)).toEqual({ adjudications: [], expected_version: 7 })
  })

  it('reads the candidate base svg as raw text without parsing json', async () => {
    fetch.mockResolvedValue(new Response('<svg/>', { status: 200,
      headers: { 'Content-Type': 'image/svg+xml' } }))
    const text = await api.revisionBaseSvg('abc')
    expect(fetch.mock.calls[0][0]).toBe('/api/revisions/abc/base-svg')
    expect(text).toBe('<svg/>')
  })

  it('uploads the refresh package as multipart', async () => {
    fetch.mockResolvedValue(json({ revision_id: 'abc' }))
    await api.uploadRevisionPackage(new File(['z'], 'L2_refresh.zip'))
    const [url, init] = fetch.mock.calls[0]
    expect(url).toBe('/api/revisions/packages')
    expect(init.body).toBeInstanceOf(FormData)
    expect(init.body.get('file').name).toBe('L2_refresh.zip')
  })

  // 剩下五个方法是同一个形状, 单独开用例只会堆噪声; 但 URL 与 verb 必须逐个钉住,
  // 否则本段接口面里一半名字改坏了也没人响。
  it.each([
    ['codeContract', '/api/code-contract', 'GET', []],
    ['revision', '/api/revisions/abc', 'GET', ['abc']],
    ['confirmRevision', '/api/revisions/abc/confirm', 'POST', ['abc', { expected_version: 7 }]],
    ['publishRevision', '/api/revisions/abc/publish', 'POST', ['abc', { expected_version: 8 }]],
    ['abandonRevision', '/api/revisions/abc/abandon', 'POST', ['abc', { reason: '重做' }]],
  ])('%s hits %s via %s', async (method, url, verb, args) => {
    fetch.mockResolvedValue(json({}))
    await api[method](...args)
    const [called, init] = fetch.mock.calls[0]
    expect(called).toBe(url)
    expect(init.method).toBe(verb)
  })
})
