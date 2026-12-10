import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useMapStore } from '@/stores/map'
import { useCollaborationStore } from '@/stores/collaboration'
import Timeline from './DualTrackTimeline.vue'
import Conditions from './ConditionsPanel.vue'
import Punchlist from './PunchlistPanel.vue'
import Detail from './DetailPanel.vue'
import Matrix from './NodeMatrix.vue'

function deferred() {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const record = {
  id: 'record-a', node_key: 'ls_intent', node_name: 'Record A', condition_key: 'power_density',
  condition_name: 'Record A', issue_desc: 'Record A', risk_level: '高', target_close_date: '2026-06-01',
  status: 'not_started', planned_date: '2026-06-01', version: 2, exists: true, is_applicable: true,
}
const cases = [
  { name: 'timeline', component: Timeline, api: 'nodes', list: 'nodes', state: 'nodes', save: 'save', patch: 'patchNode' },
  { name: 'conditions', component: Conditions, api: 'conditions', list: 'conditions', state: 'conds', save: 'save', patch: 'patchCondition' },
  { name: 'punchlist', component: Punchlist, api: 'issues', list: 'issues', state: 'issues', save: 'doSave', patch: 'patchIssue' },
]
let wrappers = []
function mount(component, props = {}) {
  const wrapper = shallowMount(component, {
    props,
    global: { stubs: { LeaseNotice: false, MdDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /><slot name="actions" /></div>' } } },
  })
  wrappers.push(wrapper)
  return wrapper
}
beforeEach(() => {
  setActivePinia(createPinia())
  useAuthStore().user = { role: 'admin', managed_layers: ['leasing', 'tc', 'conditions', 'punchlist'] }
  vi.spyOn(useMapStore(), 'refresh').mockResolvedValue()
  vi.stubGlobal('fetch', async (url, options) => new Response(JSON.stringify({
    space_uid: 'a', busy: true, owner: { username: 'admin', name: 'Admin' }, generation: 1,
    expires_at: new Date(Date.now() + 60000).toISOString(), server_time: new Date().toISOString(),
    renew_after_seconds: 20, revision: 1, token: 'lease-token',
    edit_session_id: JSON.parse(options?.body || '{}').edit_session_id,
  }), { status: 200 }))
})
afterEach(() => { wrappers.forEach(w => w.unmount()); wrappers = [] })

for (const entry of cases) {
  describe(entry.name, () => {
    it('discards an old shop response after the selection changes', async () => {
      const old = deferred()
      vi.spyOn(api, entry.api).mockImplementation(uid => uid === 'a' ? old.promise : Promise.resolve({ [entry.list]: [{ ...record, id: 'record-b' }] }))
      const w = mount(entry.component, { uid: 'a', layer: 'leasing' })
      await w.setProps({ uid: 'b' }); await flushPromises()
      old.resolve({ [entry.list]: [record] }); await flushPromises()
      expect(w.vm[entry.state].map(r => r.id)).toEqual(['record-b'])
    })

    it('ignores an old request error after a newer successful response', async () => {
      const old = deferred()
      vi.spyOn(api, entry.api).mockImplementation(uid => uid === 'a' ? old.promise : Promise.resolve({ [entry.list]: [] }))
      const w = mount(entry.component, { uid: 'a', layer: 'leasing' })
      await w.setProps({ uid: 'b' }); await flushPromises()
      old.reject(new Error('Old network failure')); await flushPromises()
      expect(w.vm.status).toBe('ready')
      expect(w.vm.error).toBeNull()
    })

    it('loads the current record under ownership before opening an editor', async () => {
      vi.spyOn(api, entry.api).mockResolvedValueOnce({ [entry.list]: [record] })
        .mockResolvedValue({ [entry.list]: [{ ...record, version: 8, remark: 'Fresh data' }] })
      const w = mount(entry.component, { uid: 'a', layer: 'leasing' })
      await flushPromises()
      await w.vm.openEdit(record)
      expect(w.vm.editing.version).toBe(8)
      expect(w.vm.editOpen).toBe(true)
    })

    it('leaves a busy shop read-only and identifies its owner', async () => {
      vi.spyOn(api, entry.api).mockResolvedValue({ [entry.list]: [record] })
      vi.stubGlobal('fetch', async () => new Response(JSON.stringify({ code: 'LEASE_BUSY', message: 'Another editor owns this shop', details: { owner: { name: 'Alex' } } }), { status: 409 }))
      const w = mount(entry.component, { uid: 'a', layer: 'leasing' })
      await flushPromises()
      await w.vm.openEdit(record)
      expect(w.vm.editOpen).toBe(false)
      expect(w.text()).toContain('Alex')
    })

    it('blocks offline submission without clearing the draft', async () => {
      vi.spyOn(api, entry.api).mockResolvedValue({ [entry.list]: [record] })
      const patch = vi.spyOn(api, entry.patch).mockResolvedValue({})
      const w = mount(entry.component, { uid: 'a', layer: 'leasing' })
      await flushPromises(); await w.vm.openEdit(record)
      w.vm.form.remark = 'Unsaved draft'
      window.dispatchEvent(new Event('offline'))
      await w.vm[entry.save]()
      expect(patch).not.toHaveBeenCalled()
      expect(w.vm.editOpen).toBe(true)
      expect(w.vm.form.remark).toBe('Unsaved draft')
    })

    it('refreshes committed data without changing the open draft or editor fence', async () => {
      vi.spyOn(api, entry.api).mockResolvedValue({ [entry.list]: [record] })
      const w = mount(entry.component, { uid: 'a', layer: 'leasing' })
      await flushPromises(); await w.vm.openEdit(record)
      w.vm.form.remark = 'My draft'
      api[entry.api].mockResolvedValue({ [entry.list]: [{ ...record, version: 9, remark: 'Remote change' }] })
      useCollaborationStore().revisions.a = 9
      await flushPromises()
      expect(w.vm[entry.state][0].remark).toBe('Remote change')
      expect(w.vm.form.remark).toBe('My draft')
      expect(w.vm.lease.latest.value.version).toBe(2)
      expect(w.vm.editOpen).toBe(true)
    })

    it('invalidates an open editor on shop navigation without sending a write', async () => {
      vi.spyOn(api, entry.api).mockResolvedValue({ [entry.list]: [record] })
      const patch = vi.spyOn(api, entry.patch).mockResolvedValue({})
      const w = mount(entry.component, { uid: 'a', layer: 'leasing' })
      await flushPromises()
      await w.vm.openEdit(record)
      await w.setProps({ uid: 'b' }); await flushPromises()
      expect(w.vm.editOpen).toBe(false)
      await w.vm[entry.save]()
      expect(patch).not.toHaveBeenCalled()
    })
  })
}

it('creates a missing node with the full editor payload in one request', async () => {
  vi.spyOn(api, 'nodes').mockResolvedValue({ nodes: [{ ...record, id: null, version: null, exists: false }] })
  const create = vi.spyOn(api, 'createNode').mockResolvedValue({})
  const patch = vi.spyOn(api, 'patchNode').mockResolvedValue({})
  const w = mount(Timeline, { uid: 'a', layer: 'leasing' })
  await flushPromises()
  await w.vm.openEdit({ ...record, id: null, version: null, exists: false })
  w.vm.form.status = 'completed'
  w.vm.form.actual_date = '2026-04-02'
  await w.vm.save()
  expect(create).toHaveBeenCalledWith('a', expect.objectContaining({ layer_id: 'leasing', node_key: 'ls_intent', status: 'completed', actual_date: '2026-04-02' }), expect.objectContaining({ token: 'lease-token' }))
  expect(patch).not.toHaveBeenCalled()
})

it('does not offer placeholder editing to patrol users', async () => {
  useAuthStore().user.role = 'patrol'
  vi.spyOn(api, 'nodes').mockResolvedValue({ nodes: [{ ...record, id: null, version: null, exists: false }] })
  const w = mount(Timeline, { uid: 'a', layer: 'leasing' })
  await flushPromises()
  expect(w.find('[title="编辑"]').exists()).toBe(false)
})

it.each(['business_admin', 'patrol', 'viewer'])('keeps master data visible but read-only for %s', async role => {
  useAuthStore().user.role = role
  const map = useMapStore()
  map.items = [{ space_uid: 'a', space_code: 'L1-SHOP-001', business_format: '零售-首层', area_m2: 120, version: 1 }]
  map.selectedUid = 'a'
  const w = mount(Detail)
  await flushPromises()
  expect(w.text()).toContain('L1-SHOP-001')
  expect(w.text()).toContain('零售-首层')
  expect(w.find('[title="编辑铺位"]').exists()).toBe(false)
  expect(w.find('[title="编号变更"]').exists()).toBe(false)
})

it('invalidates the master-data editor on shop navigation', async () => {
  const map = useMapStore()
  map.items = ['a', 'b'].map((uid, i) => ({ space_uid: uid, space_code: uid, version: i + 1 }))
  map.selectedUid = 'a'
  const patch = vi.spyOn(api, 'patchSpace').mockResolvedValue({})
  vi.spyOn(api, 'space').mockResolvedValue(map.items[0])
  const w = mount(Detail)
  await w.vm.openEdit()
  map.selectedUid = 'b'; await nextTick()
  expect(w.vm.editOpen).toBe(false)
  await w.vm.doEdit()
  expect(patch).not.toHaveBeenCalled()
})

it('disables an open editor immediately when authentication is cleared', async () => {
  vi.spyOn(api, 'nodes').mockResolvedValue({ nodes: [record] })
  const patch = vi.spyOn(api, 'patchNode').mockResolvedValue({})
  const w = mount(Timeline, { uid: 'a', layer: 'leasing' })
  await flushPromises(); await w.vm.openEdit(record)
  useAuthStore().clear()
  expect(w.vm.lease.canSubmit.value).toBe(false)
  await w.vm.save()
  expect(patch).not.toHaveBeenCalled()
})

it('discards history belonging to the previous shop', async () => {
  const old = deferred()
  vi.spyOn(api, 'auditLogs').mockReturnValue(old.promise)
  const map = useMapStore()
  map.items = ['a', 'b'].map(uid => ({ space_uid: uid, space_code: uid, version: 1 }))
  map.selectedUid = 'a'; map.detailTab = 'history'
  const w = mount(Detail)
  map.selectedUid = 'b'; await nextTick()
  old.resolve({ items: [{ id: 'old', operator: 'Previous shop' }] }); await flushPromises()
  expect(w.vm.history).toEqual([])
})

it('shows passive ownership before an edit attempt and disables master-data editing', async () => {
  const map = useMapStore()
  map.items = [{ space_uid: 'a', space_code: 'A', version: 1 }]; map.selectedUid = 'a'
  useCollaborationStore().setLease('a', { busy: true, owner: { name: 'Alex' }, generation: 1,
    server_time: new Date().toISOString(), expires_at: new Date(Date.now() + 60000).toISOString() })
  const w = mount(Detail); await flushPromises()
  expect(w.text()).toContain('Alex')
  expect(w.find('[title="编辑铺位"]').attributes('disabled')).toBeDefined()
})

it('refreshes history after committed changes without switching tabs', async () => {
  const map = useMapStore()
  map.items = [{ space_uid: 'a', space_code: 'A', version: 1 }]; map.selectedUid = 'a'; map.detailTab = 'history'
  vi.spyOn(api, 'auditLogs').mockResolvedValue({ items: [] })
  const w = mount(Detail); await flushPromises()
  api.auditLogs.mockResolvedValue({ items: [{ id: 'new', operator: 'Remote editor' }] })
  useCollaborationStore().revisions.a = 2; await flushPromises()
  expect(w.vm.history[0].operator).toBe('Remote editor')
  expect(map.detailTab).toBe('history')
})

it('refreshes selected matrix cells when a shop revision changes', async () => {
  const map = useMapStore(); map.layer = 'leasing'; map.multiUids = ['a', 'b']
  map.items = ['a', 'b'].map(uid => ({ space_uid: uid, space_code: uid, version: 1 }))
  vi.spyOn(api, 'nodeTemplates').mockResolvedValue({ templates: [{ node_key: 'ls_intent', node_name: 'Intent' }] })
  vi.spyOn(api, 'nodes').mockResolvedValue({ nodes: [record] })
  const w = mount(Matrix); await flushPromises()
  api.nodes.mockResolvedValue({ nodes: [{ ...record, status: 'completed' }] })
  useCollaborationStore().revisions.a = 3; await flushPromises()
  expect(w.vm.cells.a.ls_intent.status).toBe('completed')
  expect(map.multiUids).toEqual(['a', 'b'])
})

it('updates overdue facts and new issue dates after the server business day changes', async () => {
  const map = useMapStore(); map.asOf = '2030-05-01'
  vi.spyOn(api, 'issues').mockResolvedValue({ issues: [{ ...record, status: '未整改', target_close_date: '2030-05-01' }] })
  const w = mount(Punchlist, { uid: 'a' }); await flushPromises()
  expect(w.find('.is-overdue').exists()).toBe(false)
  map.asOf = '2030-05-02'; await nextTick()
  expect(w.text()).toContain('1 项已逾期')
  await w.vm.openCreate()
  expect(w.vm.form.raised_at).toBe('2030-05-02')
})

it('recalculates punchlist matrix totals using the refreshed server day', async () => {
  const map = useMapStore(); map.layer = 'punchlist'; map.multiUids = ['a']; map.asOf = '2030-05-01'
  map.items = [{ space_uid: 'a', space_code: 'a', version: 1 }]
  vi.spyOn(api, 'issues').mockResolvedValue({ issues: [{ ...record, status: '未整改', target_close_date: '2030-05-01' }] })
  const w = mount(Matrix); await flushPromises()
  expect(w.vm.cells.a.overdue.n).toBe(0)
  map.asOf = '2030-05-02'; await flushPromises()
  expect(w.vm.cells.a.overdue.n).toBe(1)
})

it('keeps matrix cells attached to the requested shop set', async () => {
  const old = deferred()
  vi.spyOn(api, 'nodeTemplates').mockResolvedValue({ templates: [{ node_key: 'ls_intent', node_name: 'Intent' }] })
  vi.spyOn(api, 'nodes').mockImplementation(uid => uid === 'a' ? old.promise : Promise.resolve({ nodes: [{ ...record, status: 'completed' }] }))
  const map = useMapStore()
  map.layer = 'leasing'; map.multiUids = ['a']
  map.items = ['a', 'b'].map(uid => ({ space_uid: uid, space_code: uid, version: 1 }))
  const w = mount(Matrix)
  await flushPromises()
  map.multiUids = ['b']; await flushPromises()
  old.resolve({ nodes: [record] }); await flushPromises()
  expect(w.vm.cells.b.ls_intent.status).toBe('completed')
  expect(w.vm.cells.a).toBeUndefined()
})
