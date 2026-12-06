import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { api } from '@/api/client'
import { useRefreshStore } from '@/stores/refresh'
import { useUiStore } from '@/stores/ui'
import ZoneWorkbench from './ZoneWorkbench.vue'

const VIEW = {
  revision_id: 'r1', floor: 'L2', status: 'uploaded', zone_count: 4, adjudicated_count: 1,
  refresh_version: 5, provenance: { code_rule: 'L', source_dxf: 'a.dxf' }, pending_spaces: [],
  items: [
    { zone_serial: 'L2-ZONE-01', state: 'unique', final: 'L201', suggested_space_code: 'L2-SHOP-201', suggested_space_uid: null, adjudication: null, cad_text: 'L201' },
    { zone_serial: 'L2-ZONE-02', state: 'unique', final: 'L202', suggested_space_code: 'L2-SHOP-202', suggested_space_uid: 'u2', adjudication: null, cad_text: 'L202' },
    { zone_serial: 'L2-ZONE-03', state: 'multi', final: '', suggested_space_code: '', suggested_space_uid: null, adjudication: null, cad_text: 'L203 / NL204' },
    { zone_serial: 'L2-ZONE-04', state: 'none', final: '', suggested_space_code: '', suggested_space_uid: null, adjudication: { outcome: 'not_on_plan' }, cad_text: '' },
  ],
}
const PENDING = { space_uid: 'u9', space_code: 'L2-SHOP-299', leasing_code: 'L299', svg_element_id: 'L2-ZONE-77' }
const LEASE = { edit_session_id: 'session', token: 'proof', generation: 2 }
let store, wrapper
const row = (n) => wrapper.get(`[data-serial="L2-ZONE-0${n}"]`)
beforeEach(async () => {
  setActivePinia(createPinia())
  vi.spyOn(api, 'codeContract').mockResolvedValue({ space_code: '^(B[1-3]|L[1-5])-SHOP-\\d{3}[A-Za-z]?$', leasing_code: '^[BL]\\d{3}[A-Za-z]?$', suffix_case: 'lower' })
  vi.spyOn(api, 'revisionZones').mockResolvedValue(structuredClone(VIEW))
  vi.spyOn(api, 'revisionBaseSvg').mockResolvedValue('<svg/>')
  vi.spyOn(api, 'spaces').mockResolvedValue({ total: 1, items: [{ space_uid: 'u2', space_code: 'L2-SHOP-202', leasing_code: 'L202' }] })
  vi.spyOn(api, 'space').mockResolvedValue({ space_uid: 'u9', version: 7 })
  vi.spyOn(api, 'acquireLease').mockResolvedValue(LEASE)
  vi.spyOn(api, 'releaseLease').mockResolvedValue({ ok: true })
  vi.spyOn(api, 'patchSpace').mockResolvedValue({ space_uid: 'u9', status: 'archived', version: 8 })
  vi.spyOn(useUiStore(), 'ask').mockResolvedValue(true)
  store = useRefreshStore()
  await store.open('r1')
  wrapper = mount(ZoneWorkbench)
  await flushPromises()
})
afterEach(() => wrapper.unmount())

it('groups rows, distinguishes new from adopted suggestions, and displays saved outcomes', () => {
  expect(wrapper.findAll('.zw__group h4').map(h => h.text())).toEqual([
    expect.stringContaining('编号文字在分区内'), expect.stringContaining('分区内有多个编号文字'), expect.stringContaining('未找到编号文字'),
  ])
  expect(row(1).attributes('data-suggested-outcome')).toBe('new_space')
  expect(row(2).attributes('data-suggested-outcome')).toBe('adopted_suggestion')
  expect(row(4).attributes('data-outcome')).toBe('not_on_plan')
  expect(row(4).text()).toContain('非租区')
  expect(row(4).find('input').exists()).toBe(false)
})

it('batch stages only undecided suggestions without overriding local or server decisions', async () => {
  store.stage('L2-ZONE-02', 'not_on_plan', {})
  await wrapper.get('[data-act="stage-unique"]').trigger('click')
  expect(store.dirty['L2-ZONE-01'].outcome).toBe('new_space')
  expect(store.dirty['L2-ZONE-02'].outcome).toBe('not_on_plan')
  expect(store.dirty['L2-ZONE-04']).toBeUndefined()
})

it('validates inline and preserves both typed fields when staging', async () => {
  await row(3).get('[data-act="manual"]').trigger('click')
  await row(3).get('[data-field="space"] input').setValue('L2-SHOP-205-A')
  expect(row(3).get('.zw__err').text()).toContain('空间编码')
  await row(3).get('[data-act="apply"]').trigger('click')
  expect(store.dirty['L2-ZONE-03']).toBeUndefined()
  await row(3).get('[data-field="space"] input').setValue('L2-SHOP-205a')
  await row(3).get('[data-field="leasing"] input').setValue('L205a')
  await row(3).get('[data-act="apply"]').trigger('click')
  expect(store.dirty['L2-ZONE-03']).toMatchObject({ outcome: 'new_space', form: { space: 'L2-SHOP-205a', leasing: 'L205a' } })
})

it('exposes pending spaces as claimable UIDs and rejects an empty manual claim', async () => {
  store.pendingSpaces = [PENDING]
  await row(3).get('[data-act="claim"]').trigger('click')
  await row(3).get('[data-act="apply"]').trigger('click')
  expect(store.dirty['L2-ZONE-03']).toBeUndefined()
  expect(row(3).get('.zw__err').text()).toContain('在册铺位')
  await row(3).get('[data-field="space-uid"] select').setValue('u9')
  await row(3).get('[data-act="apply"]').trigger('click')
  expect(store.dirty['L2-ZONE-03']).toMatchObject({ outcome: 'manual_code', form: { space_uid: 'u9' } })
  await row(2).get('[data-act="claim"]').trigger('click')
  await row(2).get('[data-act="apply"]').trigger('click')
  expect(store.dirty['L2-ZONE-02']).toMatchObject({ outcome: 'manual_code', form: { space_uid: 'u2' } })
})

it('stages non-rental and adopted decisions through the row editor', async () => {
  await row(3).get('[data-act="non-rental"]').trigger('click')
  await row(3).get('[data-act="apply"]').trigger('click')
  expect(store.dirty['L2-ZONE-03'].outcome).toBe('not_on_plan')
  await row(2).get('[data-act="adopt"]').trigger('click')
  await row(2).get('[data-act="apply"]').trigger('click')
  expect(store.dirty['L2-ZONE-02'].outcome).toBe('adopted_suggestion')
})

it('fills valid CAD tokens but leaves legacy or cross-floor text as reference only', async () => {
  store.items[2].cad_text = 'L203 / NL204 / L301'
  await flushPromises()
  const tokens = row(3).findAll('[data-act="use-cad"]')
  expect(tokens.map(t => t.element.disabled)).toEqual([false, true, true])
  await tokens[0].trigger('click')
  expect(row(3).get('[data-field="space"] input').element.value).toBe('L2-SHOP-203')
  expect(row(3).get('[data-field="leasing"] input').element.value).toBe('L203')
  expect(store.dirty['L2-ZONE-03']).toBeUndefined()
})

it('flags renumbering and links selection in both directions without toggling on input clicks', async () => {
  store.items[0].code_drift = true
  store.items[0].previous_binding = { space_code: 'L2-SHOP-199' }
  store.select('L2-ZONE-03')
  await flushPromises()
  expect(row(1).text()).toContain('改号')
  expect(row(1).text()).toContain('L2-SHOP-199')
  expect(row(3).attributes('data-picked')).toBe('1')
  await row(1).trigger('click')
  expect(store.picked).toBe('L2-ZONE-01')
  await row(1).get('[data-act="manual"]').trigger('click')
  await row(1).get('input').trigger('click')
  expect(store.picked).toBe('L2-ZONE-01')
})

it('archives explicitly with a fresh version and lease, then reloads zones', async () => {
  store.pendingSpaces = [PENDING]
  await flushPromises()
  await wrapper.get('[data-pending="u9"] [data-act="archive"]').trigger('click')
  await flushPromises()
  expect(api.acquireLease).toHaveBeenCalledWith('u9', expect.any(String))
  expect(api.space).toHaveBeenCalledWith('u9')
  expect(api.patchSpace).toHaveBeenCalledWith('u9', { status: 'archived', version: 7 }, LEASE)
  expect(api.releaseLease).toHaveBeenCalledWith('u9', LEASE)
  expect(api.revisionZones).toHaveBeenCalledTimes(2)
})

it.each(['space', 'patchSpace'])('retains archive errors from %s and releases the lease', async (method) => {
  const error = Object.assign(new Error('Conflict'), { code: 'VERSION_CONFLICT' })
  api[method].mockRejectedValue(error)
  store.pendingSpaces = [PENDING]
  await flushPromises()
  await wrapper.get('[data-act="archive"]').trigger('click')
  await flushPromises()
  expect(store.error).toBe(error)
  expect(api.releaseLease).toHaveBeenCalledWith('u9', LEASE)
  expect(api.revisionZones).toHaveBeenCalledTimes(1)
})

it('does not archive without confirmation, while dirty, or in a terminal revision', async () => {
  store.pendingSpaces = [PENDING]
  await flushPromises()
  useUiStore().ask.mockResolvedValue(false)
  await wrapper.get('[data-act="archive"]').trigger('click')
  await flushPromises()
  expect(api.patchSpace).not.toHaveBeenCalled()
  store.stage('L2-ZONE-01', 'not_on_plan', {})
  await flushPromises()
  expect(wrapper.get('[data-act="archive"]').element.disabled).toBe(true)
  store.status = 'published'
  await flushPromises()
  expect(row(1).get('[data-act="manual"]').element.disabled).toBe(true)
  expect(wrapper.get('[data-act="stage-unique"]').element.disabled).toBe(true)
})

it('reports a missing drawing without archiving or discarding staged judgements', async () => {
  store.pendingSpaces = [PENDING]
  store.stage('L2-ZONE-01', 'not_on_plan', {})
  await flushPromises()
  await wrapper.get('[data-act="missing"]').trigger('click')
  expect(store.error.code).toBe('DRAWING_INCOMPLETE')
  expect(store.error.message).toContain('确认')
  expect(api.patchSpace).not.toHaveBeenCalled()
  expect(store.hasDirty).toBe(true)
})
