import { afterEach, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import CandidateMap from './CandidateMap.vue'

const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
  + '<g id="layer-zones"><path id="L2-ZONE-01" d="M0 0 L10 0 L10 10 Z"/>'
  + '<g id="L2-ZONE-02"><path id="nested-path" d="M20 0 L30 0 L30 10 Z"/></g></g>'
  + '<g id="layer-labels"><text id="label">Label</text></g></svg>'
const wrappers = []
function render(props = {}) {
  const w = mount(CandidateMap, { props: { svg: SVG, states: { 'L2-ZONE-01': 'none', 'L2-ZONE-02': 'multi' }, ...props } })
  wrappers.push(w)
  return w
}
afterEach(() => wrappers.splice(0).forEach(w => w.unmount()))

it('mounts a namespaced inline SVG and colors zones on the initial render', () => {
  const w = render()
  expect(w.get('#L2-ZONE-01').element.namespaceURI).toBe('http://www.w3.org/2000/svg')
  expect(w.get('#L2-ZONE-01').attributes('data-refresh-state')).toBe('none')
  expect(w.get('#L2-ZONE-02').attributes('data-refresh-state')).toBe('multi')
})

it('emits a known zone serial even when the clicked descendant has its own id', async () => {
  const w = render()
  await w.get('#nested-path').trigger('click')
  await w.get('#label').trigger('click')
  expect(w.emitted('pick')).toEqual([['L2-ZONE-02']])
})

it('changes selection and state attributes without replacing SVG nodes or accumulating listeners', async () => {
  const w = render()
  const node = w.get('#L2-ZONE-01').element
  await w.setProps({ picked: 'L2-ZONE-01' })
  expect(w.get('#L2-ZONE-01').attributes('data-picked')).toBe('L2-ZONE-01')
  expect(w.get('#L2-ZONE-02').attributes('data-picked')).toBeUndefined()
  await w.setProps({ states: { 'L2-ZONE-01': 'unique', 'L2-ZONE-02': 'outside' }, picked: 'L2-ZONE-02' })
  expect(w.get('#L2-ZONE-01').element).toBe(node)
  expect(node.hasAttribute('data-picked')).toBe(false)
  await w.get('#L2-ZONE-02').trigger('click')
  expect(w.emitted('pick')).toHaveLength(1)
})

it('re-tints after SVG arrives and removes stale tags when a zone leaves states', async () => {
  const w = render({ svg: '', states: {} })
  await w.setProps({ states: { 'L2-ZONE-01': 'outside' } })
  await w.setProps({ svg: SVG })
  expect(w.get('#L2-ZONE-01').attributes('data-refresh-state')).toBe('outside')
  await w.setProps({ states: {} })
  expect(w.get('#L2-ZONE-01').attributes('data-refresh-state')).toBeUndefined()
  await w.get('#L2-ZONE-01').trigger('click')
  expect(w.emitted('pick')).toBeUndefined()
})

it('shows the list fallback when no candidate SVG is available', () => {
  const w = render({ svg: '' })
  expect(w.text()).toContain('候选底图不可得')
  expect(w.find('svg').exists()).toBe(true) // Toolbar icons remain available.
  expect(w.find('.cand__canvas').exists()).toBe(false)
})

it('provides bounded zoom and resets it for a different SVG', async () => {
  const w = render()
  for (let i = 0; i < 20; i++) await w.get('[data-act="zoom-in"]').trigger('click')
  expect(w.get('[data-zoom]').attributes('data-zoom')).toBe('4')
  expect(w.get('.cand__canvas').element.style.width).toBe('400%')
  for (let i = 0; i < 20; i++) await w.get('[data-act="zoom-out"]').trigger('click')
  expect(w.get('[data-zoom]').attributes('data-zoom')).toBe('0.5')
  expect(w.get('.cand__canvas').element.style.width).toBe('50%')
  await w.setProps({ svg: SVG.replace('Label', 'New label') })
  expect(w.get('[data-zoom]').attributes('data-zoom')).toBe('1')
})
