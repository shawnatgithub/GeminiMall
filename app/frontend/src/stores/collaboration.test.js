import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises } from '@vue/test-utils'
import { api, setToken } from '@/api/client'
import { useMapStore } from './map'
import { useAuthStore } from './auth'
import { useCollaborationStore } from './collaboration'

const encoder = new TextEncoder()
let sync, map, streams, snapshots, requests
const snapshot = (cursor = 10, name = 'Snapshot') => ({
  cursor, data_revision: 2, replay_floor: 0, server_time: new Date().toISOString(),
  revisions: { a: 2 }, leases: {},
  map: { layer: 'tc', floor: 'L1', data_revision: 2, items: [{ space_uid: 'a', name }], summary: { total: 1 } },
})
function send(index, event, data, id) {
  const text = `${id == null ? '' : `id: ${id}
`}event: ${event}
data: ${JSON.stringify(data)}

`
  streams[index].enqueue(encoder.encode(text))
}
async function settle() { await flushPromises(); await flushPromises() }
beforeEach(() => {
  vi.useFakeTimers()
  setActivePinia(createPinia()); setToken('bearer-proof')
  sync = useCollaborationStore(); map = useMapStore()
  streams = []; snapshots = [snapshot()]; requests = []
  vi.stubGlobal('fetch', async (url, options) => {
    requests.push({ url, options })
    if (url.startsWith('/api/collaboration/snapshot')) return new Response(JSON.stringify(snapshots.shift() || snapshot()))
    if (url.startsWith('/api/collaboration/events')) {
      const body = new ReadableStream({ start(controller) {
        streams.push(controller)
        options.signal.addEventListener('abort', () => { try { controller.close() } catch {} })
      } })
      return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
    }
    if (url.startsWith('/api/map/state')) return new Response(JSON.stringify({ ...snapshot().map, data_revision: 3, items: [{ space_uid: 'a', name: 'Committed change' }] }))
    throw new Error(`Unexpected URL ${url}`)
  })
})
afterEach(async () => { sync.stop(); await settle(); vi.useRealTimers(); setToken('') })

it('loads a snapshot then consumes chunked authenticated events without disturbing workspace state', async () => {
  map.selectedUid = 'a'; map.search = 'shop'; map.filterFormats = ['Retail']; map.svgCache = { L1: '<svg/>' }
  sync.start(); await settle()
  expect(map.items[0].name).toBe('Snapshot')
  expect(sync.cursor).toBe(10)
  const request = requests.find(r => r.url.includes('/events'))
  expect(request.url).toBe('/api/collaboration/events?after=10')
  expect(request.options.headers.Authorization).toBe('Bearer bearer-proof')
  expect(request.url).not.toContain('bearer-proof')
  const change = 'id: 11\r\nevent: change\r\ndata: {"cursor":11,"kind":"shop_changed",\r\ndata: "space_uid":"a","revision":3,"payload":{}}\r\n\r\n'
  for (const char of ': heartbeat\n\n' + change) streams[0].enqueue(encoder.encode(char))
  await settle(); await vi.advanceTimersByTimeAsync(100); await settle()
  expect(sync.cursor).toBe(11)
  expect(map.items[0].name).toBe('Committed change')
  expect(map.selectedUid).toBe('a'); expect(map.search).toBe('shop')
  expect(map.filterFormats).toEqual(['Retail']); expect(map.svgCache.L1).toBe('<svg/>')
})

it('ignores duplicates, replays after disconnect, and resets an expired cursor', async () => {
  sync.start(); await settle()
  send(0, 'change', { cursor: 11, kind: 'shop_changed', space_uid: 'a', revision: 3, payload: {} }, 11)
  await settle()
  const stamp = sync.stamp(['a'])
  send(0, 'change', { cursor: 11, kind: 'shop_changed', space_uid: 'a', revision: 3, payload: {} }, 11)
  await settle(); expect(sync.stamp(['a'])).toBe(stamp)
  streams[0].close(); await settle(); expect(sync.status).toBe('reconnecting')
  await vi.advanceTimersByTimeAsync(1000); await settle()
  expect(requests.filter(r => r.url.includes('/events')).at(-1).url).toContain('after=11')
  snapshots.push(snapshot(30, 'Resynchronized'))
  send(1, 'resync', { message: 'Expired cursor' }); await settle()
  await vi.advanceTimersByTimeAsync(2000); await settle()
  expect(sync.cursor).toBe(30); expect(map.items[0].name).toBe('Resynchronized')
  expect(sync.stamp(['a'])).not.toBe(stamp)
})

it('backs off repeated resync requests instead of looping snapshots and streams', async () => {
  sync.start(); await settle()
  for (const [index, delay] of [1000, 2000, 4000, 8000, 10000, 10000].entries()) {
    send(index, 'resync', { message: 'Replay unavailable' }); await settle()
    expect(sync.status).toBe('reconnecting')
    expect(sync.cursor).toBeNull()
    expect(streams).toHaveLength(index + 1)
    await vi.advanceTimersByTimeAsync(delay - 1); await settle()
    expect(streams).toHaveLength(index + 1)
    await vi.advanceTimersByTimeAsync(1); await settle()
    expect(streams).toHaveLength(index + 2)
  }
  send(6, 'change', { cursor: 11, kind: 'shop_changed', space_uid: 'a', revision: 3, payload: {} }, 11)
  await settle()
  expect(sync.cursor).toBe(11)
  streams[6].close(); await settle()
  await vi.advanceTimersByTimeAsync(1000); await settle()
  expect(streams).toHaveLength(8)
})

it('shows lease owner until database expiry and clears ownership on a save', async () => {
  sync.start(); await settle()
  const payload = { busy: true, owner: { username: 'alex', name: 'Alex' }, generation: 4,
    server_time: new Date().toISOString(), expires_at: new Date(Date.now() + 2000).toISOString() }
  send(0, 'change', { cursor: 11, kind: 'lease_acquired', space_uid: 'a', payload }, 11)
  await settle(); expect(sync.owner('a')?.name).toBe('Alex')
  await vi.advanceTimersByTimeAsync(2500); expect(sync.owner('a')).toBeNull()
  send(0, 'change', { cursor: 12, kind: 'lease_renewed', space_uid: 'a', payload: { ...payload, expires_at: new Date(Date.now() + 60000).toISOString() } }, 12)
  await settle(); expect(sync.owner('a')?.name).toBe('Alex')
  send(0, 'change', { cursor: 13, kind: 'shop_changed', space_uid: 'a', revision: 3, payload: {} }, 13)
  await settle(); expect(sync.owner('a')).toBeNull()
})

it('rejects missing event cursors with a fresh snapshot and aborts silently stalled streams', async () => {
  sync.start(); await settle()
  snapshots.push(snapshot(20))
  send(0, 'change', { cursor: 15, kind: 'shop_changed', space_uid: 'a', payload: {} }, 15)
  await settle(); await vi.advanceTimersByTimeAsync(1000); await settle()
  expect(sync.cursor).toBe(20)
  await vi.advanceTimersByTimeAsync(35000); await settle()
  expect(sync.status).toBe('reconnecting')
  expect(requests.filter(r => r.url.includes('/events')).at(-1).options.signal.aborted).toBe(true)
})

it('stops on authentication clear and ignores a late snapshot', async () => {
  let resolve
  vi.spyOn(api, 'collaborationSnapshot').mockImplementation(() => new Promise(r => { resolve = r }))
  sync.start(); await settle()
  useAuthStore().clear()
  resolve(snapshot(99, 'Must not appear')); await settle()
  expect(sync.status).toBe('idle'); expect(sync.cursor).toBeNull()
  expect(map.items).toEqual([]); expect(streams).toHaveLength(0)
})

it('retries an aborted initial snapshot even when its response resolves late', async () => {
  let resolve
  vi.spyOn(api, 'collaborationSnapshot').mockImplementationOnce(() => new Promise(r => { resolve = r }))
  sync.start(); await settle()
  window.dispatchEvent(new Event('offline'))
  resolve(snapshot(99, 'Aborted response')); await settle()
  expect(map.items).toEqual([])
  await vi.advanceTimersByTimeAsync(1000); await settle()
  expect(sync.status).toBe('live')
  expect(map.items[0].name).toBe('Snapshot')
  expect(sync.cursor).toBe(10)
})

it('refreshes read views on reconnection without needing another business event', async () => {
  sync.start(); await settle()
  const stamp = sync.stamp(['a'])
  streams[0].close(); await settle()
  await vi.advanceTimersByTimeAsync(1100); await settle()
  expect(sync.status).toBe('live')
  expect(sync.stamp(['a'])).not.toBe(stamp)
  expect(map.items[0].name).toBe('Committed change')
  expect(sync.cursor).toBe(10)
})

it('discards a late map refresh after the collaboration run stops', async () => {
  sync.start(); await settle()
  let resolve
  vi.spyOn(api, 'mapState').mockImplementationOnce(() => new Promise(r => { resolve = r }))
  send(0, 'change', { cursor: 11, kind: 'shop_changed', space_uid: 'a', revision: 3, payload: {} }, 11)
  await settle(); await vi.advanceTimersByTimeAsync(50)
  sync.stop()
  resolve(snapshot(99, 'Old user data').map); await settle()
  expect(map.items[0].name).toBe('Snapshot')
  expect(sync.status).toBe('idle')
})

it('revalidates authentication and stops replay when the server requests it', async () => {
  const revalidate = vi.fn()
  sync.start({ revalidate }); await settle()
  send(0, 'auth_required', { message: 'Revalidate' }); await settle()
  expect(sync.status).toBe('auth_required')
  expect(revalidate).toHaveBeenCalledOnce()
  await vi.advanceTimersByTimeAsync(5000); expect(streams).toHaveLength(1)
})

it('reloads the map svg when a floor release is published', async () => {
  vi.spyOn(api, 'mapSvg').mockResolvedValue('<svg data-release="1"/>')
  sync.start(); await settle()
  const published = vi.spyOn(map, 'onReleasePublished')
  send(0, 'change', { cursor: 11, kind: 'plan_revision_published', payload: { floor: 'L1' } }, 11)
  await settle()
  expect(published).toHaveBeenCalledWith('L1')
  expect(sync.cursor).toBe(11)
})
