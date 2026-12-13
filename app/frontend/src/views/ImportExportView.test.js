import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import ImportExportView from './ImportExportView.vue'

let wrapper
const batch = (status, extra = {}) => ({ batch_id: 'batch-a', status, operator: 'admin', stats: { rows: 2 }, error_count: 0, ...extra })
beforeEach(() => {
  vi.useFakeTimers()
  setActivePinia(createPinia())
  useAuthStore().user = { username: 'admin', role: 'admin' }
  vi.spyOn(api, 'importBatches').mockResolvedValue({ items: [], total: 0 })
  vi.spyOn(api, 'importErrors').mockResolvedValue({ items: [{ sheet: 'Shop', row_no: 2, field: 'business_format', reason: 'Administrator permission required' }], total: 1 })
  wrapper = shallowMount(ImportExportView, { global: { renderStubDefaultSlot: true } })
  wrapper.vm.setFile(new File(['content'], 'import.xlsx'))
})
afterEach(() => { wrapper.unmount(); vi.useRealTimers() })

it('polls a replayed queued batch until interruption and explains safe retry', async () => {
  vi.spyOn(api, 'precheck').mockResolvedValue(batch('queued'))
  vi.spyOn(api, 'importTask').mockResolvedValue(batch('interrupted', { error_count: 1 }))
  await wrapper.vm.doPrecheck()
  expect(wrapper.vm.step).toBe(3)
  await vi.advanceTimersByTimeAsync(1500); await flushPromises()
  expect(wrapper.vm.batch.status).toBe('interrupted')
  expect(wrapper.vm.pollTimer).toBeNull()
  expect(wrapper.text()).toContain('new precheck')
  expect(wrapper.text()).toContain('Administrator permission required')
})

it('displays row permission errors before confirmation', async () => {
  vi.spyOn(api, 'precheck').mockResolvedValue(batch('prechecked', { error_count: 1 }))
  await wrapper.vm.doPrecheck(); await flushPromises()
  expect(wrapper.text()).toContain('Administrator permission required')
})

it('does not apply an old polling response after a new import starts', async () => {
  let resolve
  vi.spyOn(api, 'importTask').mockImplementation(() => new Promise(r => { resolve = r }))
  wrapper.vm.batch = batch('queued'); wrapper.vm.startPoll()
  await vi.advanceTimersByTimeAsync(1500)
  wrapper.vm.resetImport()
  resolve(batch('done')); await flushPromises()
  expect(wrapper.vm.batch).toBeNull()
  expect(wrapper.vm.step).toBe(1)
})

it('discards late precheck results after a different file is selected', async () => {
  let resolve
  vi.spyOn(api, 'precheck').mockImplementation(() => new Promise(r => { resolve = r }))
  const pending = wrapper.vm.doPrecheck()
  wrapper.vm.setFile(new File(['new'], 'new.xlsx'))
  resolve(batch('prechecked')); await pending; await flushPromises()
  expect(wrapper.vm.batch).toBeNull()
  expect(wrapper.vm.file.name).toBe('new.xlsx')
})

it('offers rollback only for completed batches with a recovery manifest', async () => {
  vi.spyOn(api, 'importBatches').mockResolvedValue({ items: [
    batch('done', { batch_id: 'safe', rollback_available: true }),
    batch('done', { batch_id: 'legacy', rollback_available: false }),
    batch('failed', { batch_id: 'failed', rollback_available: false }),
  ], total: 3 })
  wrapper.vm.tab = 'batches'; await flushPromises()
  expect(wrapper.findAll('md-button-stub').filter(button => button.text() === '回滚')).toHaveLength(1)
})
