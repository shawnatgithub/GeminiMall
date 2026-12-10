import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import { GROUPS, buildRow, cadTokens, defaultOutcome, groupOf, loadCodeContract, splitPair, validatePair } from './codes'

vi.mock('@/api/client', () => ({ api: { codeContract: vi.fn() } }))

const CONTRACT = { space_code: '^(B[1-3]|L[1-5])-SHOP-\\d{3}[A-Za-z]?$', leasing_code: '^[BL]\\d{3}[A-Za-z]?$', suffix_case: 'lower' }

// 每个用例自己强制灌一次契约: 模块级缓存在文件内是跨用例存续的, 不 force 就会
// 被上一个用例（尤其是降级用例）留下的状态污染。
beforeEach(async () => { api.codeContract.mockResolvedValue(CONTRACT); await loadCodeContract(true) })
afterEach(() => vi.restoreAllMocks())

describe('loadCodeContract', () => {
  it('fetches once and builds RegExp without duplicating the pattern literal', async () => {
    await loadCodeContract()
    await loadCodeContract()
    const c = await loadCodeContract()
    expect(api.codeContract).toHaveBeenCalledTimes(1)   // 缓存生效, 不每行打一次
    await loadCodeContract(true)
    expect(api.codeContract).toHaveBeenCalledTimes(2)   // force 才重取
    expect(c.space.test('L4-SHOP-405a')).toBe(true)
    expect(c.space.test('L4-SHOP-405A')).toBe(true)     // 大小写都收, 入库才折叠
    expect(c.space.test('L4-SHOP-405-A')).toBe(false)
    expect(c.leasing.test('L405a')).toBe(true)
    expect(c.suffixCase).toBe('lower')
  })

  it('degrades to no-live-validation when the endpoint fails', async () => {
    api.codeContract.mockRejectedValue(Object.assign(new Error('x'), { code: 'HTTP_500' }))
    const c = await loadCodeContract(true)
    expect(c.space).toBeNull()
    expect(validatePair(c, 'anything', 'x')).toBeNull()  // 不拦, 交服务端 422 定夺
  })
})

describe('groupOf / defaultOutcome', () => {
  const item = (over) => ({
    zone_serial: 'L4-ZONE-01', state: 'unique', cad_text: 'NL401',
    suggested_space_code: 'L4-SHOP-401', suggested_space_uid: null, final: 'L401', ...over })

  it('keeps the four spec §3 groups in order', () => {
    expect(GROUPS).toEqual(['unique', 'multi', 'outside', 'none'])
    expect(groupOf(item({ state: 'outside' }))).toBe('outside')
    expect(groupOf(item({ state: 'nonsense' }))).toBe('none')
  })

  it('adopts only when the suggested code is already an on-floor space', () => {
    // L2~L4 首次建库: 零 Space 行 ⇒ suggested_space_uid 为 null ⇒ 只能新建。
    // 这条是本页最容易搞反的判据: 对没有主数据的层发 adopted_suggestion 会整批 422。
    expect(defaultOutcome(item({}))).toBe('new_space')
    expect(defaultOutcome(item({ suggested_space_uid: 'u1' }))).toBe('adopted_suggestion')
    expect(defaultOutcome(item({ state: 'multi' }))).toBeNull()
    expect(defaultOutcome(item({ state: 'none', suggested_space_code: '' }))).toBeNull()
    expect(defaultOutcome(item({ state: 'unique', suggested_space_code: '' }))).toBeNull()
  })

  it('trusts the server adoptable flag over a re-derivation', () => {
    // zone_view 已经算了 adoptable (adjudication.py:177), 前端重推一份就是第二个判据。
    expect(defaultOutcome(item({ adoptable: true }))).toBe('adopted_suggestion')
    expect(defaultOutcome(item({ adoptable: false, suggested_space_uid: 'u1' }))).toBe('new_space')
  })

  it('keeps an already-recorded adjudication instead of re-guessing it', () => {
    expect(defaultOutcome(item({ adjudication: { outcome: 'not_on_plan' } }))).toBe('not_on_plan')
    expect(defaultOutcome(item({ adjudication: { outcome: 'manual_code' } }))).toBe('manual_code')
  })
})

describe('buildRow — 必填/禁填矩阵 (adjudication._bind)', () => {
  it('adopted_suggestion sends no uid and no proposal', () => {
    expect(buildRow('S', 'adopted_suggestion', {})).toEqual({ zone_serial: 'S', outcome: 'adopted_suggestion' })
  })
  it('manual_code carries only the uid', () => {
    expect(buildRow('S', 'manual_code', { space_uid: 'u9' })).toEqual({ zone_serial: 'S', outcome: 'manual_code', space_uid: 'u9' })
  })
  it('new_space carries both proposals and never a uid', () => {
    expect(buildRow('S', 'new_space', { space: 'L4-SHOP-405a', leasing: 'L405a' }))
      .toEqual({ zone_serial: 'S', outcome: 'new_space', proposed_space_code: 'L4-SHOP-405a', proposed_leasing_code: 'L405a' })
  })
  it('not_on_plan carries neither uid nor proposal', () => {
    expect(buildRow('S', 'not_on_plan', { space: 'L4-SHOP-401', space_uid: 'u1' }))
      .toEqual({ zone_serial: 'S', outcome: 'not_on_plan' })
  })
  it('a null outcome is an explicit retraction, not an omitted row', () => {
    expect(buildRow('S', null, {})).toEqual({ zone_serial: 'S', outcome: null })
  })
  it('preserves cad_code only when the admin overrode the drawing text', () => {
    expect(buildRow('S', 'not_on_plan', { cad_code: 'NL411-1' }).cad_code).toBe('NL411-1')
    expect('cad_code' in buildRow('S', 'new_space', { space: 'a', leasing: 'b', cad_code: '' })).toBe(false)
  })
  it('never fabricates an empty uid for manual_code', () => {
    // 空 uid 留给服务端 UID_NOT_CLAIMABLE, 前端假填会让错误信息指错地方
    expect(buildRow('S', 'manual_code', { space_uid: '  ' })).toEqual({ zone_serial: 'S', outcome: 'manual_code' })
  })
})

describe('splitPair / validatePair', () => {
  it('derives the leasing form from the space form', () => {
    expect(splitPair('L4-SHOP-405a')).toBe('L405a')
    expect(splitPair('B1-SHOP-112a')).toBe('B112a')
    expect(splitPair('L1-SHOP-140')).toBe('L140')
    expect(splitPair('')).toBe('')
    expect(splitPair('L4-SHOP-405-A')).toBe('')   // 非法形状不猜
  })

  it('stays in sync with the server contract instead of restating the floor set', async () => {
    const c = await loadCodeContract(true)
    for (const space of ['L1-SHOP-140', 'L4-SHOP-405a', 'B1-SHOP-112a', 'B3-SHOP-318']) {
      expect(c.space.test(space)).toBe(true)
      const leasing = splitPair(space)
      expect(leasing).not.toBe('')
      expect(c.leasing.test(leasing)).toBe(true)  // 派生物必须落在契约的招商编号集合里
      // 用户口径（2026-12-06）：招商编号首位数字就是楼层号。
      expect(leasing.slice(0, 2)).toBe(space.slice(0, 2))
    }
    // 楼层集合只在后端: B4 不是本项目的层, 合法性由契约拦而不是这里重述。
    expect(splitPair('B4-SHOP-112')).toBe('')
    expect(validatePair(c, 'B4-SHOP-112', 'B112')).toMatch('空间编码')
  })

  it('refuses to invent a cross-floor leasing code', () => {
    // 全部映射表里 194 对 (空间编码, 招商编号) 实例中“招商编号首位数字 == 楼层号”
    // 零例外。所以不自洽的输入必须拒绝, 不能悄悄改写成另一层的编号：
    // L4-SHOP-205a 若派生成 L205a, 两条正则都会放过而身份已经跳到 L2。
    expect(splitPair('L4-SHOP-205a')).toBe('')
    expect(splitPair('B1-SHOP-212a')).toBe('')
    expect(splitPair('L4-SHOP-405a')).toBe('L405a')
    expect(splitPair('L1-SHOP-140')).toBe('L140')
  })

  it('reports which of the two codes is wrong, in Chinese', async () => {
    const c = await loadCodeContract()
    expect(validatePair(c, 'L4-SHOP-405a', 'L405a')).toBeNull()
    expect(validatePair(c, 'L4-SHOP-405-A', 'L405a')).toMatch('空间编码')
    expect(validatePair(c, 'L4-SHOP-405a', 'NL405')).toMatch('招商编号')
    expect(validatePair(c, '', '')).toMatch('必填')
  })
})

describe('cadTokens — spec §3「从原文选一个」', () => {
  it('splits a multi-label cell into clickable candidates', () => {
    expect(cadTokens({ cad_text: 'NL203 / NL204' })).toEqual(['NL203', 'NL204'])
    expect(cadTokens({ cad_text: 'L405a、L405b;L405c' })).toEqual(['L405a', 'L405b', 'L405c'])
    expect(cadTokens({ cad_text: '' })).toEqual([])
    expect(cadTokens({})).toEqual([])
  })

  it('splits the plus form that the pipeline really writes', () => {
    // data/L2_shop_mapping.csv 第 2 行的 CAD设计编号就是 "NL221+NL222",
    // 同行的检查提示称「分区内有多个编号文字…请人工指定」。拆不开就没有候选可选。
    expect(cadTokens({ cad_text: 'NL221+NL222' })).toEqual(['NL221', 'NL222'])
    expect(cadTokens({ cad_text: 'L221+L222' })).toEqual(['L221', 'L222'])
    expect(cadTokens({ cad_text: ' NL219+NL218 ' })).toEqual(['NL219', 'NL218'])
  })

  it('never invents a code: an NL token stays unfillable, an L token fills', () => {
    // 前端不做 NL→L 翻译, 那是管线 rename_rule 的事; 这里只确认判据可用。
    expect(splitPair('L4-SHOP-405a')).toBe('L405a')
    for (const t of cadTokens({ cad_text: 'NL203 / NL204' })) {
      expect(splitPair(t)).toBe('')          // 抄进编号框会被契约判非法, 只作阅读参照
    }
  })
})
