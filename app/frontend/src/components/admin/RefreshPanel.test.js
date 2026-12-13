import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useRefreshStore } from '@/stores/refresh'
import { useUiStore } from '@/stores/ui'
import CandidateMap from './CandidateMap.vue'
import ZoneWorkbench from './ZoneWorkbench.vue'
import RefreshPanel from './RefreshPanel.vue'

const REV = { revision_id: 'r1', floor: 'L2', status: 'adjudicating', zone_count: 1, decided_count: 0, is_current: false }
const VIEW = {
  revision_id: 'r1', floor: 'L2', status: 'uploaded', zone_count: 1, adjudicated_count: 0,
  refresh_version: 3, provenance: { code_rule: 'L', source_dxf: 'floor.dxf' }, pending_spaces: [],
  items: [{ zone_serial: 'L2-ZONE-01', state: 'unique', cad_text: 'L201', final: 'L201', suggested_space_code: 'L2-SHOP-201', suggested_space_uid: null, adjudication: null }],
}
let store, wrapper
beforeEach(async () => {
  setActivePinia(createPinia())
  useAuthStore().user = { role: 'admin', default_floor: 'L2' }
  vi.spyOn(api, 'revisions').mockResolvedValue({ items: [REV] })
  vi.spyOn(api, 'codeContract').mockResolvedValue({ space_code: '^(B[1-3]|L[1-5])-SHOP-\\d{3}[A-Za-z]?$', leasing_code: '^[BL]\\d{3}[A-Za-z]?$', suffix_case: 'lower' })
  vi.spyOn(api, 'revisionZones').mockResolvedValue(structuredClone(VIEW))
  vi.spyOn(api, 'revisionBaseSvg').mockResolvedValue('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><path id="L2-ZONE-01" d="M0 0 L10 0 L10 10 Z"/></svg>')
  vi.spyOn(api, 'spaces').mockResolvedValue({ items: [], total: 0 })
  vi.spyOn(api, 'uploadRevisionPackage').mockResolvedValue(REV)
  vi.spyOn(api, 'putAdjudications').mockResolvedValue({ status: 'adjudicating', refresh_version: 4 })
  vi.spyOn(api, 'confirmRevision').mockResolvedValue({ status: 'confirmed', refresh_version: 5 })
  vi.spyOn(api, 'publishRevision').mockResolvedValue({ status: 'published', refresh_version: 6 })
  vi.spyOn(api, 'abandonRevision').mockResolvedValue({ status: 'abandoned' })
  vi.spyOn(useUiStore(), 'ask').mockResolvedValue(true)
  store = useRefreshStore()
  wrapper = mount(RefreshPanel)
  await flushPromises()
})
afterEach(() => wrapper.unmount())
async function open() {
  await wrapper.get('[data-rev="r1"] [data-act="open"]').trigger('click')
  await flushPromises()
}
async function choose(file) {
  await wrapper.get('.dropzone').trigger('drop', { dataTransfer: { files: [file] } })
}

it('loads the preferred floor, changes floors, and excludes L6', async () => {
  expect(api.revisions).toHaveBeenCalledWith({ floor: 'L2' })
  expect(wrapper.text()).toContain('r1')
  expect(wrapper.findAll('[data-field="floor"] option').map(o => o.element.value)).not.toContain('L6')
  await wrapper.get('[data-field="floor"] select').setValue('L3')
  await flushPromises()
  expect(api.revisions).toHaveBeenLastCalledWith({ floor: 'L3' })
})

it('opens an undecided package and connects real map clicks and row selection', async () => {
  await open()
  expect(api.revisionZones).toHaveBeenCalledWith('r1')
  await wrapper.get('#L2-ZONE-01').trigger('click')
  expect(store.picked).toBe('L2-ZONE-01')
  expect(wrapper.getComponent(CandidateMap).props('picked')).toBe('L2-ZONE-01')
  expect(wrapper.get('[data-serial="L2-ZONE-01"]').attributes('data-picked')).toBe('1')
  await wrapper.get('[data-serial="L2-ZONE-01"]').trigger('click')
  expect(store.picked).toBe('')
  expect(wrapper.get('#L2-ZONE-01').attributes('data-picked')).toBeUndefined()
  expect(wrapper.text()).toContain('floor.dxf')
})

it('does not offer published or abandoned packages for adjudication and resumes confirmed packages for publication', async () => {
  store.revisions = ['published', 'abandoned', 'confirmed'].map(status => ({ ...REV, revision_id: status, status }))
  await flushPromises()
  expect(wrapper.find('[data-rev="published"] [data-act="open"]').exists()).toBe(false)
  expect(wrapper.find('[data-rev="abandoned"] [data-act="open"]').exists()).toBe(false)
  api.revisionZones.mockResolvedValue({ ...VIEW, status: 'confirmed' })
  await wrapper.get('[data-rev="confirmed"] [data-act="inspect"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-act="save"]').element.disabled).toBe(true)
  expect(wrapper.get('[data-act="confirm"]').element.disabled).toBe(true)
  expect(wrapper.get('[data-act="publish"]').element.disabled).toBe(false)
})

it('accepts ZIP drops and uploads the selected file', async () => {
  const file = new File(['zip'], 'L2_refresh.ZIP')
  await choose(file)
  await wrapper.get('[data-act="upload"]').trigger('click')
  await flushPromises()
  expect(api.uploadRevisionPackage).toHaveBeenCalledWith(file)
  expect(store.revision.revision_id).toBe('r1')
})

it('accepts a file selected through the file input', async () => {
  const file = new File(['zip'], 'refresh.zip')
  const input = wrapper.get('input[type="file"]')
  Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
  await input.trigger('change')
  await wrapper.get('[data-act="upload"]').trigger('click')
  await flushPromises()
  expect(api.uploadRevisionPackage).toHaveBeenCalledWith(file)
})

it('rejects non-ZIP and oversized files without uploading a previous selection', async () => {
  await choose(new File(['zip'], 'valid.zip'))
  await choose(new File(['dxf'], 'source.dxf'))
  expect(wrapper.text()).toContain('.zip')
  expect(wrapper.get('[data-act="upload"]').element.disabled).toBe(true)
  const large = new File(['zip'], 'large.zip')
  Object.defineProperty(large, 'size', { value: 16 * 1024 * 1024 + 1 })
  await choose(large)
  expect(wrapper.text()).toContain('16 MB')
  expect(api.uploadRevisionPackage).not.toHaveBeenCalled()
})

it('offers explicit navigation to the in-flight revision after an upload conflict', async () => {
  api.uploadRevisionPackage.mockRejectedValue(Object.assign(new Error('Already refreshing'), {
    code: 'REFRESH_IN_PROGRESS', details: { revision_id: 'inflight' },
  }))
  await choose(new File(['zip'], 'refresh.zip'))
  await wrapper.get('[data-act="upload"]').trigger('click')
  await flushPromises()
  expect(api.revisionZones).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('REFRESH_IN_PROGRESS')
  await wrapper.get('[data-act="open-inflight"]').trigger('click')
  await flushPromises()
  expect(api.revisionZones).toHaveBeenCalledWith('inflight')
})

it('replaces the adjudication surface with a coded load error and retries the attempted package', async () => {
  await open()
  store.revisions = [...store.revisions, { ...REV, revision_id: 'r2' }]
  api.revisionZones.mockRejectedValueOnce(Object.assign(new Error('Unavailable'), { code: 'REVISION_NOT_FOUND' }))
  await flushPromises()
  await wrapper.get('[data-rev="r2"] [data-act="open"]').trigger('click')
  await flushPromises()
  expect(wrapper.findComponent(ZoneWorkbench).exists()).toBe(false)
  expect(wrapper.findComponent(CandidateMap).exists()).toBe(false)
  expect(wrapper.text()).toContain('REVISION_NOT_FOUND')
  await wrapper.get('[data-act="retry-open"]').trigger('click')
  await flushPromises()
  expect(api.revisionZones).toHaveBeenLastCalledWith('r2')
  expect(wrapper.findComponent(ZoneWorkbench).exists()).toBe(true)
})

it('keeps list adjudication available when only the SVG request fails', async () => {
  api.revisionBaseSvg.mockRejectedValueOnce(new Error('Unavailable'))
  await open()
  expect(wrapper.text()).toContain('候选底图不可得')
  expect(wrapper.findComponent(ZoneWorkbench).exists()).toBe(true)
})

it('saves staged decisions with CAS before allowing confirm, and publishes only after confirm', async () => {
  await open()
  await wrapper.get('[data-act="stage-unique"]').trigger('click')
  expect(wrapper.get('[data-act="confirm"]').element.disabled).toBe(true)
  expect(wrapper.get('[data-act="publish"]').element.disabled).toBe(true)
  api.revisionZones.mockResolvedValue({ ...VIEW, status: 'adjudicating', refresh_version: 4, adjudicated_count: 1,
    items: [{ ...VIEW.items[0], adjudication: { outcome: 'new_space', proposed_space_code: 'L2-SHOP-201', proposed_leasing_code: 'L201' } }] })
  await wrapper.get('[data-act="save"]').trigger('click')
  await flushPromises()
  expect(api.putAdjudications).toHaveBeenCalledWith('r1', { expected_version: 3, adjudications: [
    { zone_serial: 'L2-ZONE-01', outcome: 'new_space', proposed_space_code: 'L2-SHOP-201', proposed_leasing_code: 'L201' },
  ] })
  expect(wrapper.get('[data-act="confirm"]').element.disabled).toBe(false)
  await wrapper.get('[data-act="confirm"]').trigger('click')
  await flushPromises()
  expect(api.confirmRevision).toHaveBeenCalledWith('r1', { expected_version: 4 })
  await wrapper.get('[data-act="publish"]').trigger('click')
  await flushPromises()
  expect(api.publishRevision).toHaveBeenCalledWith('r1', { expected_version: 5 })
  expect(store.status).toBe('published')
  expect(wrapper.get('[data-act="save"]').element.disabled).toBe(true)
})

it('retains staged work on conflicts and prevents confirming pending spaces', async () => {
  await open()
  store.stageAllDefaults()
  api.putAdjudications.mockRejectedValue(Object.assign(new Error('Reload required'), { code: 'VERSION_CONFLICT' }))
  await flushPromises()
  await wrapper.get('[data-act="save"]').trigger('click')
  await flushPromises()
  expect(store.hasDirty).toBe(true)
  expect(wrapper.text()).toContain('VERSION_CONFLICT')
  store.dirty = {}
  store.items[0].adjudication = { outcome: 'not_on_plan' }
  store.pendingSpaces = [{ space_uid: 'u9', space_code: 'L2-SHOP-299' }]
  await flushPromises()
  expect(wrapper.get('[data-act="confirm"]').element.disabled).toBe(true)
})

it('does not silently discard dirty work when changing floors or packages', async () => {
  await open()
  store.stageAllDefaults()
  useUiStore().ask.mockResolvedValue(false)
  await wrapper.get('[data-field="floor"] select').setValue('L3')
  await flushPromises()
  expect(store.floor).toBe('L2')
  expect(wrapper.get('[data-field="floor"] select').element.value).toBe('L2')
  expect(store.hasDirty).toBe(true)
  await wrapper.get('[data-rev="r1"] [data-act="open"]').trigger('click')
  await flushPromises()
  expect(api.revisionZones).toHaveBeenCalledTimes(1)
  expect(store.hasDirty).toBe(true)
})

it('protects unstaged row edits from save and navigation', async () => {
  await open()
  await wrapper.get('[data-act="manual"]').trigger('click')
  await wrapper.get('[data-field="space"] input').setValue('L2-SHOP-205a')
  expect(wrapper.get('[data-act="save"]').element.disabled).toBe(true)
  useUiStore().ask.mockResolvedValue(false)
  await wrapper.get('[data-field="floor"] select').setValue('L3')
  await flushPromises()
  expect(store.floor).toBe('L2')
  expect(wrapper.get('[data-field="space"] input').element.value).toBe('L2-SHOP-205a')
})

it('abandons the selected package through the existing confirmation flow', async () => {
  await wrapper.get('[data-rev="r1"] [data-act="abandon"]').trigger('click')
  await flushPromises()
  expect(api.abandonRevision).toHaveBeenCalledWith('r1', {})
  expect(store.revision).toBeNull()
  expect(store.floor).toBe('L2')
})
