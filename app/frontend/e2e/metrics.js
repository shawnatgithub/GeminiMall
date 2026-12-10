// Timing evidence must include every client, including slow clients.
export function summarizeTimings(samples) {
  if (!Array.isArray(samples) || !samples.length
    || samples.some(value => !Number.isFinite(value) || value < 0)) {
    throw new Error('Timing evidence requires nonempty, finite, nonnegative samples')
  }
  const ordered = [...samples].sort((a, b) => a - b)
  return { samples: ordered.length, p95_ms: ordered[Math.ceil(ordered.length * 0.95) - 1], max_ms: ordered.at(-1) }
}
