<script setup>
import MdButton from '@/components/md/MdButton.vue'
defineProps({ lease: { type: Object, required: true } })
</script>

<template>
  <div v-if="lease.state.value !== 'idle'" class="lease-notice" role="status" aria-live="polite">
    <span v-if="lease.state.value === 'owned'">You own editing for this shop across all four layers.</span>
    <span v-else-if="lease.state.value === 'saving'">Saving changes…</span>
    <span v-else-if="['opening', 'recovering'].includes(lease.state.value)">Acquiring ownership and loading current data…</span>
    <template v-else-if="lease.state.value === 'review'">
      <p>Your draft has not been changed. Compare it with the current server values below before saving again. A previous disconnected save may already have succeeded.</p>
      <details open><summary>Current server values</summary><pre>{{ JSON.stringify(lease.latest.value, null, 2) }}</pre></details>
      <MdButton variant="outlined" @click="lease.accept">I reviewed the current values; keep my draft</MdButton>
    </template>
    <template v-else>
      <p>{{ lease.message.value }}</p>
      <template v-if="lease.state.value === 'lost'">
        <p>Submission is disabled. Your draft is preserved. Nothing will be replayed automatically.</p>
        <MdButton variant="outlined" @click="lease.recover">Reacquire and compare</MdButton>
      </template>
    </template>
  </div>
</template>

<style scoped>
.lease-notice { padding: 10px 12px; border: 1px solid var(--md-outline-variant); border-radius: var(--shape-sm); background: var(--md-surface-container); font-size: .8125rem; }
.lease-notice p { margin: 0 0 8px; }
.lease-notice pre { max-height: 220px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
