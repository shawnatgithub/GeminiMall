import { onScopeDispose, watch } from 'vue'

// Identity generations also reject A -> B -> A navigation and unmounted work.
export function useResourceScope(identity) {
  let generation = 0
  let requestSequence = 0
  let disposed = false
  watch(identity, () => { generation++ }, { flush: 'sync' })
  onScopeDispose(() => { disposed = true; generation++ })

  function capture(values = {}) {
    const key = identity()
    const epoch = generation
    return Object.freeze({
      ...values,
      current: () => !disposed && epoch === generation && key === identity(),
    })
  }

  function request() {
    const context = capture()
    const sequence = ++requestSequence
    return () => context.current() && sequence === requestSequence
  }

  return { capture, request }
}
