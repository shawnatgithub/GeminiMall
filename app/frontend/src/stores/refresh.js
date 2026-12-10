/* 底图刷新会话状态 (Plan 3 Task 5, spec §2/§3)。
   与 map store 同构的两条约定必须守住: 迟到响应不得覆盖新状态 (_reqSeq),
   以及按 err.code 分支而不是把业务码揉进通用 error —— ADJUDICATION_INCOMPLETE
   是"还有 3 个分区没判"的可执行提示, 显示成"加载失败"就废了。 */
import { defineStore } from 'pinia'
import { api } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import { buildRow, defaultOutcome, GROUPS, loadCodeContract } from '@/utils/codes'

const EMPTY = () => ({
  floor: 'L1', revisions: [], revision: null, items: [], pendingSpaces: [],
  provenance: {}, contract: null, status: 'idle', error: null, svg: '', svgStatus: 'idle',
  dirty: {}, refreshVersion: 0, saving: false, picked: '', zoneCount: 0,
  // _reqSeq 必须在这里声明: 未初始化时 ++undefined = NaN, 而 NaN !== NaN 恒真,
  // open() 里的过期响应判断会把每次加载都当"迟到"丢弃, 页面永远空着。
  // 沿用 stores/map.js:34 的写法。
  _reqSeq: 0,
})

const groupOf = (it) => (GROUPS.includes(it.state) ? it.state : 'none')

export const useRefreshStore = defineStore('refresh', {
  state: EMPTY,
  getters: {
    // 与后端 adjudication.EDITABLE_STATES (adjudication.py:43) 逐字对齐。
    isEditable: (s) => ['uploaded', 'adjudicating'].includes(s.status),
    hasDirty: (s) => Object.keys(s.dirty).length > 0,
    adjudicatedOnServer: (s) => s.items.filter((i) => i.adjudication).length,
    /** 还差几个分区才能 confirm。
        不能用「行数 − 服务端已判 − 暂存数」: 撤销一行裁决会让服务端删掉它
        (apply_adjudications 的 retracted 分支), 那种行服务端已判但即将变未判。
        所以按"生效值"逐行判: 暂存覆盖服务端, outcome 为空即未决。 */
    undecidedCount() {
      return this.items.filter((it) => {
        const d = this.dirty[it.zone_serial]
        const effective = d ? d.outcome : (it.adjudication && it.adjudication.outcome)
        return !effective
      }).length
    },
    grouped: (s) => {
      const out = Object.fromEntries(GROUPS.map((g) => [g, []]))
      for (const it of s.items) out[groupOf(it)].push(it)
      return out
    },
  },
  actions: {
    async setFloor(floor) {
      if (this.floor === floor) return
      this.floor = floor
      this.close()
      await this.loadRevisions()
    },
    async loadRevisions() {
      try {
        const res = await api.revisions({ floor: this.floor })
        this.revisions = res.items
      } catch (e) { this.error = e }
    },
    async upload(file) {
      this.saving = true; this.error = null
      try {
        const rev = await api.uploadRevisionPackage(file)
        await this.open(rev.revision_id)
        await this.loadRevisions()
        return rev
      } catch (e) {
        // 不擅自接管那个在飞包: 它可能正被另一个管理员判着。
        // 后端把 revision_id 放在 details 里 (revisions.py:117), 原样留着给 Task 8
        // 的"打开那个包"入口用, 由人决定要不要切过去。
        this.error = e
        return null
      } finally { this.saving = false }
    },
    async open(revisionId) {
      const seq = ++this._reqSeq
      this.status = 'loading'; this.error = null; this.dirty = {}; this.picked = ''
      this.contract = this.contract || await loadCodeContract()
      let z, svg
      try {
        [z, svg] = await Promise.all([
          api.revisionZones(revisionId),
          api.revisionBaseSvg(revisionId).catch(() => ''),   // 底图缺位不阻断裁决, 列表仍可用
        ])
      } catch (e) {
        // zones 拉不到就没有可裁决的行, 停在 loading 会转圈; 只有仍是最新请求才落错
        if (seq === this._reqSeq) { this.error = e; this.status = 'error' }
        return
      }
      if (seq !== this._reqSeq) return        // 迟到的包不得盖掉当前包
      // 楼层跟着包走: 不取 z.floor 的话, 从列表点进另一个层的包后, publish 的确认文案
      // 与随后的 loadRevisions() 都还在说旧层 (zone_view 的响应里本来就有 floor)。
      this.floor = z.floor || this.floor
      this.revision = { revision_id: revisionId }
      this.items = z.items
      this.pendingSpaces = z.pending_spaces
      this.provenance = z.provenance
      this.status = z.status
      this.refreshVersion = z.refresh_version
      this.zoneCount = z.zone_count
      this.svg = svg
      this.svgStatus = svg ? 'ready' : 'error'
    },
    /** 底图点选与列表行点选共用一个状态 (spec §3「图上逐个点选」模式)。 */
    select(serial) { this.picked = this.picked === serial ? '' : serial },
    stage(serial, outcome, form) {
      this.dirty = { ...this.dirty, [serial]: { outcome, form: { ...form } } }
    },
    /** 只填还没判过的行; 已有裁决不动 (服务端已落库的判定优先于批量建议)。
       整层批量与单组批量是同一个 action: 传组名就只处理该组。 */
    stageAllDefaults(onlyGroup = null) {
      for (const it of this.items) {
        if (it.adjudication || this.dirty[it.zone_serial]) continue
        if (onlyGroup && groupOf(it) !== onlyGroup) continue
        const outcome = defaultOutcome(it)
        if (!outcome) continue
        this.stage(it.zone_serial, outcome, outcome === 'new_space'
          ? { space: it.suggested_space_code, leasing: it.final || '' } : {})
      }
    },
    async save() {
      if (!this.hasDirty) return true
      this.saving = true; this.error = null
      const rows = Object.entries(this.dirty).map(([serial, d]) => buildRow(serial, d.outcome, d.form))
      const keep = this.picked
      try {
        // expected_version 后端约束 ge=1 (revisions.py:44), 所以 0 必须转成不送。
        const res = await api.putAdjudications(this.revision.revision_id,
          { adjudications: rows, expected_version: this.refreshVersion || undefined })
        this.refreshVersion = res.refresh_version
        this.status = res.status
        this.dirty = {}
        await this.open(this.revision.revision_id)   // 用服务端回读覆盖乐观视图
        // 220 个分区要逐个过 (spec 决策 1), 存完不能把管理员弹回列表顶部。
        if (keep && this.items.some((i) => i.zone_serial === keep)) this.picked = keep
        return true
      } catch (e) {
        this.error = e                 // 冲突/校验失败: 暂存留着让管理员改完再存
        return false
      } finally { this.saving = false }
    },
    async confirm() {
      this.saving = true; this.error = null
      try {
        const res = await api.confirmRevision(this.revision.revision_id,
          { expected_version: this.refreshVersion || undefined })
        this.status = res.status || 'confirmed'
        this.refreshVersion = res.refresh_version ?? this.refreshVersion
        await this.loadRevisions()
        return true
      } catch (e) { this.error = e; return false } finally { this.saving = false }
    },
    async publish() {
      if (!(await useUiStore().ask({
        title: '发布生效版', danger: true, confirmText: '发布',
        message: `确认把 ${this.floor} 的这份底图设为生效版？线上工作台会立即换图。` }))) return false
      this.saving = true; this.error = null
      try {
        const res = await api.publishRevision(this.revision.revision_id,
          { expected_version: this.refreshVersion || undefined })
        this.status = res.status || 'published'
        this.refreshVersion = res.refresh_version ?? this.refreshVersion
        await this.loadRevisions()
        return true
      } catch (e) { this.error = e; return false } finally { this.saving = false }
    },
    async abandon() {
      if (!(await useUiStore().ask({
        title: '放弃本次刷新', danger: true, confirmText: '放弃',
        message: '放弃本次刷新？已录入的裁决会丢，线上仍是生效版。' }))) return false
      this.error = null
      try {
        await api.abandonRevision(this.revision.revision_id, {})
        const floor = this.floor
        Object.assign(this, EMPTY())
        this.floor = floor
        await this.loadRevisions()
        return true
      } catch (e) { this.error = e; return false }
    },
    close() {
      const floor = this.floor
      Object.assign(this, EMPTY())
      this.floor = floor
    },
  },
})
