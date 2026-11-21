import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { shallowMount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { setToken } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useCollaborationStore } from '@/stores/collaboration'
import Workspace from './WorkspaceView.vue'

let wrapper, streamSignal, requests
beforeEach(() => {
  setActivePinia(createPinia()); setToken('test-session')
  const auth = useAuthStore(); auth.token = 'test-session'; auth.user = { role: 'admin' }
  requests = []; streamSignal = null
  const map = { layer: 'tc', floor: 'L1', data_revision: 1, items: [], summary: {} }
  vi.stubGlobal('fetch', async (url, options) => {
    requests.push(url)
    if (url.includes('/events')) {
      streamSignal = options.signal
      return new Response(new ReadableStream({ start(c) { options.signal.addEventListener('abort', () => c.close()) } }),
        { headers: { 'Content-Type': 'text/event-stream' } })
    }
    if (url.includes('/snapshot')) return new Response(JSON.stringify({ cursor: 1, data_revision: 1, revisions: {}, leases: {}, map }))
    if (url.includes('/map/svg')) return new Response('<svg/>')
    return new Response(JSON.stringify(map))
  })
})
afterEach(() => { wrapper?.unmount(); useCollaborationStore().stop(); setToken('') })

it('starts synchronization only after password gating and closes it on unmount', async () => {
  const auth = useAuthStore(); auth.mustChangePassword = true
  wrapper = shallowMount(Workspace)
  await flushPromises(); expect(requests).toEqual([])
  auth.mustChangePassword = false
  await flushPromises(); await flushPromises()
  expect(useCollaborationStore().status).toBe('live')
  expect(streamSignal.aborted).toBe(false)
  wrapper.unmount(); wrapper = null
  expect(streamSignal.aborted).toBe(true)
  expect(useCollaborationStore().status).toBe('idle')
})

it('does not restart the stream after logout makes the password gate false', async () => {
  wrapper = shallowMount(Workspace)
  await flushPromises(); await flushPromises()
  expect(useCollaborationStore().status).toBe('live')
  useAuthStore().clear(); await nextTick(); await flushPromises()
  expect(streamSignal.aborted).toBe(true)
  expect(useCollaborationStore().status).toBe('idle')
  expect(wrapper.find('.workspace__body').exists()).toBe(false)
})
