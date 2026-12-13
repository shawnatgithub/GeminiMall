import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { api } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import { FLOORS } from '@/utils/states'
import MdSelect from '@/components/md/MdSelect.vue'
import MdTabs from '@/components/md/MdTabs.vue'
import AdminView from './AdminView.vue'

let wrapper
beforeEach(() => {
  setActivePinia(createPinia())
  vi.spyOn(api, 'users').mockResolvedValue({ users: [] })
  vi.spyOn(useUiStore(), 'ask').mockResolvedValue(true)
  wrapper = shallowMount(AdminView, { global: { stubs: { KeepAlive: false } } })
})
afterEach(() => wrapper.unmount())

it('sends the user version captured when the editor opened', async () => {
  const patch = vi.spyOn(api, 'patchUser').mockResolvedValue({})
  const user = { id: 'u1', name: 'Alex', username: 'alex', role: 'viewer', managed_layers: [], status: 'active', version: 3 }
  wrapper.vm.openEditUser(user)
  user.version = 4
  await wrapper.vm.saveUser()
  expect(patch).toHaveBeenCalledWith('u1', expect.objectContaining({ version: 3 }))
})

it('captures the status version before waiting for confirmation', async () => {
  let confirm
  useUiStore().ask.mockImplementation(() => new Promise(r => { confirm = r }))
  const patch = vi.spyOn(api, 'patchUser').mockResolvedValue({})
  const user = { id: 'u1', username: 'alex', status: 'active', version: 3 }
  const saving = wrapper.vm.toggleStatus(user)
  user.version = 4
  confirm(true); await saving
  expect(patch).toHaveBeenCalledWith('u1', { version: 3, status: 'disabled' })
})

it('saves visibility against its loaded version and advances after success', async () => {
  vi.spyOn(api, 'fieldVisibility').mockResolvedValue({ version: 6, rules: [] })
  const sent = []
  vi.stubGlobal('fetch', async (_, options) => {
    sent.push(JSON.parse(options.body))
    return new Response(JSON.stringify({ ok: true, version: 7 }), { status: 200 })
  })
  await wrapper.vm.loadVisibility()
  await wrapper.vm.saveVisibility()
  await wrapper.vm.saveVisibility()
  expect(sent.map(s => s.version)).toEqual([6, 7])
})

it('does not save defaults when visibility loading fails', async () => {
  vi.spyOn(api, 'fieldVisibility').mockRejectedValue(new Error('Offline'))
  const save = vi.spyOn(api, 'putVisibility').mockResolvedValue({})
  await wrapper.vm.loadVisibility(); await wrapper.vm.saveVisibility()
  expect(save).not.toHaveBeenCalled()
})

it('sends exactly the selected recommended versions captured before confirmation', async () => {
  vi.spyOn(api, 'specMatrix').mockResolvedValue({ matrix: [
    { id: 'm1', condition_key: 'power', value_source: 'recommended', version: 3 },
    { id: 'm2', condition_key: 'water', value_source: 'recommended', version: 4 },
    { id: 'm3', condition_key: 'power', value_source: 'business', version: 5 },
  ] })
  const save = vi.spyOn(api, 'signOffMatrix').mockResolvedValue({ instances_updated: 1 })
  let confirm
  useUiStore().ask.mockImplementation(() => new Promise(r => { confirm = r }))
  await wrapper.vm.loadMatrix()
  wrapper.vm.signKeys = ['power']; wrapper.vm.signedBy = 'Alex'
  const saving = wrapper.vm.doSignOff()
  wrapper.vm.matrix[0].version = 9
  wrapper.vm.signKeys.push('water')
  confirm(true); await saving; await flushPromises()
  expect(save).toHaveBeenCalledWith({ condition_keys: ['power'], versions: { m1: 3 }, signed_by: 'Alex', reason: null })
})

it('offers every released floor in the default-floor picker instead of a hardcoded pair', () => {
  // 默认楼层下拉在 MdDialog 插槽里; VTU 2.6 的 shallowMount 默认不渲染子组件
  // 的默认插槽 (renderStubDefaultSlot=false), 所以用一个会把插槽渲染出来的 MdDialog 桩单独挂载。
  const view = shallowMount(AdminView, {
    global: { stubs: { MdDialog: { props: ['modelValue'], template: '<div><slot /></div>' } } },
  })
  const picker = view.findAllComponents(MdSelect).find((c) => c.props('label') === '默认楼层')
  expect(picker).toBeTruthy()
  expect(picker.props('options')).toEqual([
    { value: '', label: '自动' },
    ...FLOORS.map((f) => ({ value: f, label: f })),
  ])
  view.unmount()
})

it('offers the sixth base-map refresh tab and renders its pane on selection', async () => {
  const tabs = wrapper.getComponent(MdTabs)
  expect(tabs.props('tabs')).toHaveLength(6)
  expect(tabs.props('tabs').find(t => t.value === 'refresh')).toEqual({ value: 'refresh', label: '底图刷新', icon: 'map' })
  tabs.vm.$emit('update:modelValue', 'refresh')
  await flushPromises()
  expect(wrapper.findComponent({ name: 'RefreshPanel' }).exists()).toBe(true)
  expect(wrapper.find('.catalog-grid').exists()).toBe(false)
})
