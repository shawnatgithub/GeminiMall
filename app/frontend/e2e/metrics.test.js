import { describe, expect, it } from 'vitest'
import { summarizeTimings } from './metrics.js'

describe('qualification timing evidence', () => {
  it('reports the nearest-rank P95 without averaging away slow clients', () => {
    const samples = [...Array(18).fill(100), 3100, 9000]
    expect(summarizeTimings(samples)).toEqual({ samples: 20, p95_ms: 3100, max_ms: 9000 })
    expect(samples[19]).toBe(9000)
  })
  for (const samples of [[], [NaN], [Infinity], [-1], ['100']]) {
    it(`rejects missing or invalid samples: ${String(samples)}`, () => {
      expect(() => summarizeTimings(samples)).toThrow()
    })
  }
})
