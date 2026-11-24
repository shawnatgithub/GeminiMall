import { defineStore } from 'pinia'
import { api } from '@/api/client'

/* 工作区状态：图层/楼层/地图状态/筛选/选择/SVG 缓存。
   三列联动状态机（FR-12.5）：空选→全局统计；单选→详情；多选→矩阵。 */
export const useMapStore = defineStore('map', {
  state: () => ({
    layer: 'tc',
    floor: 'L1',
    items: [],
    summary: null,
    openingDate: null,
    daysToOpening: null,
    asOf: null,
    dataRevision: 0,
    mapStatus: 'idle',       // idle | loading | ready | error | stale
    mapError: null,
    svgCache: {},            // floor -> svg text
    svgStatus: 'idle',
    svgError: null,
    // 筛选（FR-5）
    filterFormats: [],
    filterStates: [],
    search: '',
    // 选择
    selectedUid: null,
    multiUids: [],
    hoverUid: null,
    // 详情面板
    detailTab: 'content',    // content | history
    selectMode: false,       // 目录多选模式（移动/平板累积选择，不跳详情）
    rightCollapsed: false,
    leftCollapsed: false,
    _reqSeq: 0,
    _svgGen: {},             // floor -> loadSvg 代次，用于丢弃被后续加载/发布取代的过期响应
  }),
  getters: {
    formats: (s) => [...new Set(s.items.map((i) => i.business_format).filter(Boolean))].sort(),
    filteredItems: (s) => {
      const q = s.search.trim().toLowerCase()
      return s.items.filter((i) => {
        if (s.filterFormats.length && !s.filterFormats.includes(i.business_format)) return false
        if (s.filterStates.length && !s.filterStates.includes(i.state)) return false
        if (q) {
          const hay = `${i.space_code} ${i.leasing_code} ${i.brand_name || ''} ${i.name || ''}`.toLowerCase()
          if (!hay.includes(q)) return false
        }
        return true
      })
    },
    matchedUids() { return new Set(this.filteredItems.map((i) => i.space_uid)) },
    hasFilter: (s) => s.filterFormats.length > 0 || s.filterStates.length > 0 || s.search.trim() !== '',
    selectionMode: (s) => (s.multiUids.length > 1 ? 'multi' : s.selectedUid ? 'single' : 'empty'),
    activeUids: (s) => (s.multiUids.length > 1 ? s.multiUids : s.selectedUid ? [s.selectedUid] : []),
    selectedItem: (s) => s.items.find((i) => i.space_uid === s.selectedUid) || null,
    itemByUid: (s) => (uid) => s.items.find((i) => i.space_uid === uid),
    /* 多选汇总（§5.7）：总面积/综合完成率/平均逾期 */
    selectionStats: (s) => {
      const sel = s.items.filter((i) => s.multiUids.includes(i.space_uid))
      const area = sel.reduce((a, i) => a + (i.area_m2 || 0), 0)
      const done = sel.filter((i) => i.state === 'COMPLETED').length
      const red = sel.filter((i) => ['CRITICAL', 'DELAYED'].includes(i.state) && i.overdue_days > 0)
      const avg = red.length ? red.reduce((a, i) => a + i.overdue_days, 0) / red.length : 0
      return { count: sel.length, area, completion: sel.length ? done / sel.length : 0, avgOverdue: avg }
    },
    /* 底图待发布：Task 11 起 SVG_NOT_FOUND 表示"这个楼层还没有生效版"，
       L2–L5 首刷前是常态而不是故障，所以它有自己的展示分支而不是混进 error。 */
    svgPending: (s) => s.svgStatus === 'error' && s.svgError?.code === 'SVG_NOT_FOUND',
  },
  actions: {
    async init(layer, floor) {
      this.layer = layer || this.layer
      this.floor = floor || this.floor
      // 底图缺失由 svgPending 呈现，不能让它打断整层切换（调用方是模板里的 @click，没有 catch）。
      await Promise.all([this.loadMap(), this.loadSvg(this.floor).catch(() => null)])
    },
    async setLayer(layer) {
      if (this.layer === layer) return
      this.layer = layer
      this.clearSelection()
      this.detailTab = 'content'
      await this.loadMap()
    },
    async setFloor(floor) {
      if (this.floor === floor) return
      this.floor = floor
      this.clearSelection()
      // 底图缺失由 svgPending 呈现，不能让它打断楼层切换（模板 @click 无 catch）。
      await Promise.all([this.loadMap(), this.loadSvg(floor).catch(() => null)])
    },
    async loadMap() {
      const seq = ++this._reqSeq
      this.mapStatus = 'loading'
      this.mapError = null
      try {
        const res = await api.mapState(this.layer, this.floor)
        if (seq !== this._reqSeq) return  // 丢弃过期响应
        this.applyState(res)
        // 清理已不存在的选择
        this.pruneSelection()
      } catch (e) {
        if (seq !== this._reqSeq) return
        this.mapError = e
        this.mapStatus = this.items.length ? 'stale' : 'error'
      }
    },
    applyState(res) {
      this.items = res.items
      this.summary = res.summary
      this.openingDate = res.opening_date
      this.daysToOpening = res.days_to_opening
      this.asOf = res.as_of
      this.dataRevision = res.data_revision || 0
      this.mapStatus = 'ready'
      this.mapError = null
      this.pruneSelection()
    },
    pruneSelection() {
      const uids = new Set(this.items.map(i => i.space_uid))
      if (this.selectedUid && !uids.has(this.selectedUid)) this.selectedUid = null
      this.multiUids = this.multiUids.filter(uid => uids.has(uid))
    },
    async loadSvg(floor) {
      const isActive = () => floor === this.floor
      if (this.svgCache[floor]) {
        // 回到一个已缓存楼层时不能留着上一个楼层的 pending/error 状态，否则 overlay 会盖住有效底图。
        if (isActive()) { this.svgStatus = 'ready'; this.svgError = null }
        return this.svgCache[floor]
      }
      // 每次进入递增该楼层代次；已过期（被更新加载或发布取代）的响应/错误不得再改缓存与全局状态。
      const gen = (this._svgGen[floor] = (this._svgGen[floor] || 0) + 1)
      if (isActive()) { this.svgStatus = 'loading'; this.svgError = null }
      try {
        const text = await api.mapSvg(floor)
        if (gen !== this._svgGen[floor]) return this.svgCache[floor]   // 过期成功：保留更新者的结果
        this.svgCache[floor] = text
        if (isActive()) { this.svgStatus = 'ready'; this.svgError = null }
        return text
      } catch (e) {
        if (gen !== this._svgGen[floor]) throw e                        // 过期失败：不碰全局状态
        if (isActive()) { this.svgError = e; this.svgStatus = 'error' }
        throw e
      }
    },
    /* 写后重绘（FR-4 ≤3s）：刷新地图状态，保留选择 */
    async refresh() {
      this.mapStatus = 'stale'
      await this.loadMap()
    },
    /* 发布新生效版后失效该楼层的 svg 缓存：缓存 key 只有楼层没有 revision，
       不丢缓存就会永远显示旧几何（Task 9 的 plan_revision_published 事件消费端）。 */
    async onReleasePublished(floor) {
      if (!floor) return
      // 递增代次以作废该楼层所有已在途的发布前加载，再丢缓存；否则旧响应回来后会把旧几何重新写回缓存。
      this._svgGen[floor] = (this._svgGen[floor] || 0) + 1
      delete this.svgCache[floor]
      if (floor === this.floor) await this.loadSvg(floor).catch(() => null)
    },
    select(uid, { additive = false, range = false } = {}) {
      if (range && this.selectedUid) {
        const list = this.filteredItems.map((i) => i.space_uid)
        const a = list.indexOf(this.selectedUid)
        const b = list.indexOf(uid)
        if (a >= 0 && b >= 0) {
          const [lo, hi] = a < b ? [a, b] : [b, a]
          this.multiUids = list.slice(lo, hi + 1)
          this.selectedUid = uid
          return
        }
      }
      if (additive) {
        const set = new Set(this.multiUids.length ? this.multiUids : this.selectedUid ? [this.selectedUid] : [])
        if (set.has(uid)) set.delete(uid)
        else set.add(uid)
        this.multiUids = [...set]
        this.selectedUid = this.multiUids.length === 1 ? this.multiUids[0] : null
        if (this.multiUids.length === 0) this.selectedUid = null
        return
      }
      this.selectedUid = uid
      this.multiUids = []
    },
    setMulti(uids) {
      this.multiUids = uids
      this.selectedUid = uids.length === 1 ? uids[0] : null
    },
    clearSelection() { this.selectedUid = null; this.multiUids = [] },
    setHover(uid) { this.hoverUid = uid },
    toggleFilterFormat(f) {
      const i = this.filterFormats.indexOf(f)
      if (i >= 0) this.filterFormats.splice(i, 1)
      else this.filterFormats.push(f)
    },
    toggleFilterState(st) {
      const i = this.filterStates.indexOf(st)
      if (i >= 0) this.filterStates.splice(i, 1)
      else this.filterStates.push(st)
    },
    resetFilters() { this.filterFormats = []; this.filterStates = []; this.search = '' },
  },
})