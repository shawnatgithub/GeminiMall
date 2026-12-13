import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { ApiError, api } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import { useRefreshStore } from './refresh'

// ApiError 用真实类而不是手搓替身: 本仓后端错误是**顶层** {code,message,details}
// 信封 (main.py 的全局 handler), store 的分支全靠 err.code / err.details。
// 手搓的替身一旦少抄一个字段, 测过的分支就和生产行为不是一回事。
vi.mock('@/api/client', async (importActual) => {
  const real = await importActual()
  return {
    ...real,
    api: { revisions: vi.fn(), revisionZones: vi.fn(), revisionBaseSvg: vi.fn(),
           putAdjudications: vi.fn(), confirmRevision: vi.fn(), publishRevision: vi.fn(),
           abandonRevision: vi.fn(), uploadRevisionPackage: vi.fn(), codeContract: vi.fn() },
  }
})
vi.mock('@/utils/codes', async () => {
  const real = await vi.importActual('@/utils/codes')
  return { ...real, loadCodeContract: vi.fn(async () => ({ space: null, leasing: null, suffixCase: 'lower' })) }
})

const zones = (items, over = {}) => ({
  revision_id: 'r1', floor: 'L2', status: 'uploaded', zone_count: items.length,
  adjudicated_count: 0, refresh_version: 5,
  provenance: { source_dxf: 'a.dxf', code_rule: 'L' }, pending_spaces: [], items, ...over,
})
const item = (over) => ({
  zone_serial: 'L2-ZONE-01', state: 'unique', cad_text: 'NL201', final: 'L201',
  suggested_space_code: 'L2-SHOP-201', suggested_space_uid: null, adjudication: null, ...over })

let r
beforeEach(() => {
  setActivePinia(createPinia())
  r = useRefreshStore()
  // open() 会把 base-svg 与 zones 并发拉; 默认的 vi.fn() 返回 undefined,
  // 对 undefined 调 .catch() 直接 TypeError, 每条 open 用例都会挂在同一处。
  api.revisionBaseSvg.mockResolvedValue('<svg xmlns="http://www.w3.org/2000/svg"/>')
  vi.spyOn(useUiStore(), 'ask').mockResolvedValue(true)
})
afterEach(() => vi.restoreAllMocks())

it('stages new_space (not adopted_suggestion) on a floor with no master data', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  r.stageAllDefaults()
  expect(r.dirty['L2-ZONE-01'].outcome).toBe('new_space')
  expect(r.dirty['L2-ZONE-01'].form).toEqual({ space: 'L2-SHOP-201', leasing: 'L201' })
  expect(r.hasDirty).toBe(true)
})

it('stages adopted_suggestion when the code is already on the floor', async () => {
  api.revisionZones.mockResolvedValue(zones([item({ suggested_space_uid: 'u1' })]))
  await r.open('r1')
  r.stageAllDefaults()
  expect(r.dirty['L2-ZONE-01'].outcome).toBe('adopted_suggestion')
})

it('batch stages one group only, and never overwrites an existing verdict', async () => {
  api.revisionZones.mockResolvedValue(zones([
    item({}),
    item({ zone_serial: 'L2-ZONE-02', state: 'multi', cad_text: 'NL221+NL222' }),
    item({ zone_serial: 'L2-ZONE-03', adjudication: { outcome: 'not_on_plan' } })]))
  await r.open('r1')
  r.stageAllDefaults('unique')
  expect(Object.keys(r.dirty)).toEqual(['L2-ZONE-01'])   // 组 2 要人挑, 已判的不覆盖
})

it('saves only dirty rows with the CAS version, then advances it', async () => {
  // 两次 zones 响应要分别给: save() 末尾会用服务端回读覆盖乐观视图,
  // 若回读仍返回 v5, 断言 v6 就是在测替身不一致而不是测 CAS 推进。
  api.revisionZones
    .mockResolvedValueOnce(zones([item({})]))                                    // 打开时 v5
    .mockResolvedValueOnce(zones([item({})], { status: 'adjudicating', refresh_version: 6 }))  // 回读 v6
  await r.open('r1')
  r.stage('L2-ZONE-01', 'not_on_plan', {})
  api.putAdjudications.mockResolvedValue({ status: 'adjudicating', adjudicated_count: 1, refresh_version: 6 })
  await r.save()
  const [id, body] = api.putAdjudications.mock.calls[0]
  expect(id).toBe('r1')
  expect(body.expected_version).toBe(5)
  expect(body.adjudications).toEqual([{ zone_serial: 'L2-ZONE-01', outcome: 'not_on_plan' }])
  expect(r.refreshVersion).toBe(6)
  expect(r.hasDirty).toBe(false)
})

it('does not call save with an empty batch (backend min_length=1)', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  expect(await r.save()).toBe(true)
  expect(api.putAdjudications).not.toHaveBeenCalled()
})

it('keeps the draft on a version conflict instead of clobbering it', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  r.stage('L2-ZONE-01', 'not_on_plan', {})
  api.putAdjudications.mockRejectedValue(new ApiError(409, { code: 'VERSION_CONFLICT', message: '别人刚存过' }))
  await r.save()
  expect(r.hasDirty).toBe(true)              // 未落库的暂存必须留着
  expect(r.error.code).toBe('VERSION_CONFLICT')
})

it('reloads the server view after a successful save', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  r.stage('L2-ZONE-01', 'not_on_plan', {})
  api.putAdjudications.mockResolvedValue({ status: 'adjudicating', adjudicated_count: 1, refresh_version: 6 })
  api.revisionZones.mockResolvedValue(zones([item({ adjudication: { outcome: 'not_on_plan' } })]))
  await r.save()
  await vi.waitFor(() => expect(r.items[0].adjudication.outcome).toBe('not_on_plan'))
})

it('surfaces ADJUDICATION_INCOMPLETE with the server count instead of a generic error', async () => {
  // 一行已落库、一行未判: 客户端算出的未决数与服务端 details.adjudicated 必须一致,
  // 否则页面显示"还差 1 个"而点确认永远 409。
  api.revisionZones.mockResolvedValue(zones([
    item({}), item({ zone_serial: 'L2-ZONE-02', adjudication: { outcome: 'not_on_plan' } })]))
  await r.open('r1')
  api.confirmRevision.mockRejectedValue(new ApiError(409, {
    code: 'ADJUDICATION_INCOMPLETE', message: '还有分区未人工判定',
    details: { zone_count: 2, adjudicated: 1, missing: ['L2-ZONE-01'] } }))
  await r.confirm()
  expect(r.error.code).toBe('ADJUDICATION_INCOMPLETE')
  expect(r.undecidedCount).toBe(1)
  expect(r.error.details.missing).toEqual(['L2-ZONE-01'])   // 能直接把那一行滚到眼前
  expect(r.status).toBe('uploaded')           // 没确认成功就不假装换态
})

it('counts a staged retraction as undecided', async () => {
  // 撤销一行裁决会让服务端删掉它 (apply_adjudications 的 retracted 分支), 所以暂存瞬间
  // 该分区就回到"未决"。按"服务端已判数"减法算会把这格漏掉, confirm 前显示 0 而必然 409。
  api.revisionZones.mockResolvedValue(zones([item({ adjudication: { outcome: 'not_on_plan' } })]))
  await r.open('r1')
  expect(r.undecidedCount).toBe(0)
  r.stage('L2-ZONE-01', null, {})
  expect(r.undecidedCount).toBe(1)
})

it('shares one selection between the candidate map and the list', async () => {
  // spec §3 的"图上逐个点选"模式: 点图与点行必须落到同一个状态, 否则图能看不能联动。
  api.revisionZones.mockResolvedValue(zones([item({}), item({ zone_serial: 'L2-ZONE-02' })]))
  await r.open('r1')
  r.select('L2-ZONE-02')
  expect(r.picked).toBe('L2-ZONE-02')
  r.select('L2-ZONE-02')                      // 再点一次收起
  expect(r.picked).toBe('')
  expect(r.items).toHaveLength(2)             // 取消选中不得顺手清数据
})

it('lands on error instead of spinning when the package cannot be read', async () => {
  api.revisionZones.mockRejectedValue(new ApiError(409, { code: 'REFRESH_IN_PROGRESS' }))
  await r.open('r1')
  expect(r.status).toBe('error')
  expect(r.error.code).toBe('REFRESH_IN_PROGRESS')
  expect(r.items).toEqual([])
})

it('keeps the list usable when only the base svg is missing', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  api.revisionBaseSvg.mockRejectedValue(new ApiError(409, { code: 'PACKAGE_MISSING' }))
  await r.open('r1')
  expect(r.items).toHaveLength(1)
  expect(r.svg).toBe('')
  expect(r.svgStatus).toBe('error')
  expect(r.status).toBe('uploaded')            // 图没了也能按列表裁决
})

it('publishes then drops the floor out of the editable window', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})], { status: 'confirmed' }))
  await r.open('r1')
  api.publishRevision.mockResolvedValue({ status: 'published', is_current: true })
  await r.publish()
  expect(r.status).toBe('published')
  expect(r.isEditable).toBe(false)            // 已发布的包不可再写裁决
})

it('asks the destructive-action dialog before publishing', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})], { status: 'confirmed' }))
  await r.open('r1')
  useUiStore().ask.mockResolvedValue(false)
  expect(await r.publish()).toBe(false)
  expect(api.publishRevision).not.toHaveBeenCalled()
  const arg = useUiStore().ask.mock.calls[0][0]
  expect(typeof arg).toBe('object')           // ui.js:51 收的是 {title,message,...}
  expect(arg.message).toContain('L2')
})

it('ignores a late zones response that lost the race', async () => {
  let resolveLate
  api.revisionZones.mockReturnValueOnce(new Promise((res) => { resolveLate = res }))
  const first = r.open('r1')                  // seq=1, 故意让它悬着
  await Promise.resolve()                     // 把请求真正发出去
  api.revisionZones.mockResolvedValue(zones([item({ zone_serial: 'L2-ZONE-99' })], { revision_id: 'r2' }))
  await r.open('r2')                          // seq=2, 先回来
  resolveLate(zones([item({ zone_serial: 'L2-ZONE-01' })], { revision_id: 'r1' }))
  await first
  expect(r.items[0].zone_serial).toBe('L2-ZONE-99')   // 迟到的 r1 不得盖掉 r2
  expect(r.revision.revision_id).toBe('r2')
})

it('abandons after confirmation and closes the session', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  api.abandonRevision.mockResolvedValue({ status: 'abandoned' })
  expect(await r.abandon()).toBe(true)
  expect(r.revision).toBeNull()
  expect(r.items).toEqual([])
  expect(r.status).toBe('idle')
})

it('does not abandon when the admin backs out', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  useUiStore().ask.mockResolvedValue(false)
  expect(await r.abandon()).toBe(false)
  expect(api.abandonRevision).not.toHaveBeenCalled()
  expect(r.items).toHaveLength(1)
})

it('groups rows into the four spec §3 queues in order', async () => {
  api.revisionZones.mockResolvedValue(zones([
    item({}), item({ zone_serial: 'L2-ZONE-02', state: 'multi' }),
    item({ zone_serial: 'L2-ZONE-03', state: 'outside' }),
    item({ zone_serial: 'L2-ZONE-04', state: 'none' }),
    item({ zone_serial: 'L2-ZONE-05', state: 'unheard_of' })]))
  await r.open('r1')
  expect(Object.keys(r.grouped)).toEqual(['unique', 'multi', 'outside', 'none'])
  expect(r.grouped.unique.map((i) => i.zone_serial)).toEqual(['L2-ZONE-01'])
  expect(r.grouped.none.map((i) => i.zone_serial)).toEqual(['L2-ZONE-04', 'L2-ZONE-05'])
})

it('carries the in-flight revision id when an upload collides', async () => {
  // 后端 REFRESH_IN_PROGRESS 的 details 带 revision_id (revisions.py:117),
  // 面板要靠它给"直接打开那个包"的入口, 所以 store 不能把 details 抹平。
  api.uploadRevisionPackage.mockRejectedValue(new ApiError(409, {
    code: 'REFRESH_IN_PROGRESS', details: { revision_id: 'r9', status: 'uploaded' } }))
  expect(await r.upload(new File(['z'], 'L2_refresh.zip'))).toBeNull()
  expect(r.error.details.revision_id).toBe('r9')
  expect(r.revision).toBeNull()               // 冲突时不擅自接管那个在飞包
})

it('resets the whole session on close', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  r.stage('L2-ZONE-01', 'not_on_plan', {})
  r.select('L2-ZONE-01')
  r.close()
  expect(r.dirty).toEqual({})
  expect(r.picked).toBe('')
  expect(r.items).toEqual([])
  expect(r.svg).toBe('')
})
