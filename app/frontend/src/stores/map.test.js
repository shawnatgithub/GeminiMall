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
})
