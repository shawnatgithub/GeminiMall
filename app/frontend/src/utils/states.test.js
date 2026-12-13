import { describe, expect, it } from 'vitest'
import { FLOORS } from './states'

describe('FLOORS', () => {
  it('lists the five above-ground levels plus B1, in navigator order', () => {
    // 顺序即楼层导航器自上而下的排列顺序，也是 L6 的排除边界。
    expect(FLOORS).toEqual(['L1', 'L2', 'L3', 'L4', 'L5', 'B1'])
  })
})
