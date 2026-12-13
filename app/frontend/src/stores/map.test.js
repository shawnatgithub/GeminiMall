import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { ApiError, api } from '@/api/client'
import { useMapStore } from './map'

const notFound = () => new ApiError(404, { detail: { code: 'SVG_NOT_FOUND', message: '该楼层尚无生效发布版' } })

let map
beforeEach(() => { setActivePinia(createPinia()); map = useMapStore() })
afterEach(() => vi.restoreAllMocks())

describe('map.svgPending', () => {
  it('is true when the only failure is that the floor has no published release', () => {
    map.svgStatus = 'error'
    map.svgError = notFound()
    expect(map.svgPending).toBe(true)
  })

  it('stays false for a real load failure', () => {
    map.svgStatus = 'error'
    map.svgError = new ApiError(500, { detail: { code: 'INTERNAL', message: 'boom' } })
    expect(map.svgPending).toBe(false)
  })

  it('stays false before the first load and after a successful one', () => {
    map.svgError = notFound()
    expect(map.svgPending).toBe(false)
    map.svgStatus = 'ready'
    expect(map.svgPending).toBe(false)
  })

  it('does not reject a floor switch just because the new floor has no release', async () => {
    vi.spyOn(api, 'mapState').mockResolvedValue({ items: [], summary: {}, opening_date: null,
      days_to_opening: null, as_of: null, data_revision: 0 })
    vi.spyOn(api, 'mapSvg').mockRejectedValue(notFound())
    await expect(map.setFloor('L2')).resolves.toBeUndefined()
    expect(map.floor).toBe('L2')
    expect(map.svgStatus).toBe('error')
    expect(map.svgPending).toBe(true)
  })

  it('keeps init alive when the floor has no release', async () => {
    vi.spyOn(api, 'mapState').mockResolvedValue({ items: [], summary: {}, opening_date: null,
      days_to_opening: null, as_of: null, data_revision: 0 })
    vi.spyOn(api, 'mapSvg').mockRejectedValue(notFound())
    await expect(map.init('tc', 'L3')).resolves.toBeUndefined()
    expect(map.mapStatus).toBe('ready')
  })

  it('clears the pending state when switching back to a floor whose svg is cached', async () => {
    // L1(ready) → L2(pending) → L1: cache hit must not leave L1 covered by L2's pending error.
    map.svgCache.L1 = '<svg data-release="1"/>'
    map.svgStatus = 'error'
    map.svgError = notFound()
    await expect(map.loadSvg('L1')).resolves.toBe('<svg data-release="1"/>')
    expect(map.svgStatus).toBe('ready')
    expect(map.svgPending).toBe(false)
  })
})

describe('map.onReleasePublished', () => {
  it('drops a published active floor\'s cached svg and refetches it', async () => {
    map.floor = 'L1'
    map.svgCache.L1 = '<svg data-release="1"/>'
    const svg = vi.spyOn(api, 'mapSvg').mockResolvedValue('<svg data-release="2"/>')
    await map.onReleasePublished('L1')
    expect(svg).toHaveBeenCalledWith('L1')
    expect(map.svgCache.L1).toBe('<svg data-release="2"/>')
    expect(map.svgStatus).toBe('ready')
  })

  it('invalidates a non-active published floor without refetching', async () => {
    map.floor = 'L1'
    map.svgCache.L2 = '<svg/>'
    const svg = vi.spyOn(api, 'mapSvg')
    await map.onReleasePublished('L2')
    expect(map.svgCache.L2).toBeUndefined()
    expect(svg).not.toHaveBeenCalled()
  })

  it('turns a pending active floor ready once its first release lands', async () => {
    map.floor = 'L2'
    map.svgStatus = 'error'
    map.svgError = notFound()
    vi.spyOn(api, 'mapSvg').mockResolvedValue('<svg data-release="1"/>')
    await map.onReleasePublished('L2')
    expect(map.svgPending).toBe(false)
    expect(map.svgStatus).toBe('ready')
  })
})

describe('map.loadSvg request generation', () => {
  // 终审复现的竞态：loadSvg 无条件提交每个响应/错误，删缓存挡不住已在途的请求。
  it('ignores an obsolete svg load that settles after a newer one', async () => {
    map.floor = 'L1'
    let resolveOld, resolveNew
    vi.spyOn(api, 'mapSvg')
      .mockImplementationOnce(() => new Promise(r => { resolveOld = r }))
      .mockImplementationOnce(() => new Promise(r => { resolveNew = r }))
    const p1 = map.onReleasePublished('L1')   // 发布 1 → loadSvg 在途
    const p2 = map.onReleasePublished('L1')   // 发布 2 → 更新的 loadSvg 在途
    resolveNew('<svg data-release="2"/>')
    await p2
    expect(map.svgCache.L1).toBe('<svg data-release="2"/>')
    resolveOld('<svg data-release="1"/>')     // 旧响应最后才回
    await p1
    expect(map.svgCache.L1).toBe('<svg data-release="2"/>')  // 旧的不得覆盖
    expect(map.svgStatus).toBe('ready')
  })

  it('discards a pre-publication load whose late error would restore pending', async () => {
    map.floor = 'L1'
    let rejectStale
    vi.spyOn(api, 'mapSvg')
      .mockImplementationOnce(() => new Promise((_, rej) => { rejectStale = rej }))
      .mockImplementationOnce(() => Promise.resolve('<svg data-release="2"/>'))
    const stale = map.loadSvg('L1')            // 发布前在途，稍后会 reject
    stale.catch(() => {})
    await map.onReleasePublished('L1')         // 重取成功 → ready
    expect(map.svgStatus).toBe('ready')
    rejectStale(notFound())                     // 发布前的请求迟到的 SVG_NOT_FOUND
    await expect(stale).rejects.toBeTruthy()
    expect(map.svgStatus).toBe('ready')         // 过期错误不得把楼层打回 pending
    expect(map.svgPending).toBe(false)
    expect(map.svgCache.L1).toBe('<svg data-release="2"/>')
  })

  it('does not let a non-active floor touch the global svg status', async () => {
    map.floor = 'L2'
    map.svgStatus = 'ready'
    map.svgError = null
    let rejectL1
    vi.spyOn(api, 'mapSvg').mockReturnValue(new Promise((_, rej) => { rejectL1 = rej }))
    const p = map.loadSvg('L1')                // L1 不是当前楼层
    p.catch(() => {})
    expect(map.svgStatus).toBe('ready')        // 非活动层不得抢 loading
    rejectL1(notFound())
    await expect(p).rejects.toBeTruthy()
    expect(map.svgStatus).toBe('ready')        // 非活动层的错误不得盖住当前层
    expect(map.svgPending).toBe(false)
  })
})
