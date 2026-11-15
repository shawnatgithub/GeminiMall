/* 格式化与日期工具（业务时区 Asia/Shanghai，基准日恒为今日）。 */

export function fmtDate(v) {
  if (!v) return '—'
  return String(v).slice(0, 10)
}

export function fmtArea(v) {
  if (v == null || v === '') return '—'
  const n = Number(v)
  if (Number.isNaN(n)) return '—'
  return `${n.toFixed(2)}㎡`
}

export function fmtNum(v, digits = 0) {
  if (v == null || v === '') return '—'
  const n = Number(v)
  return Number.isNaN(n) ? String(v) : n.toFixed(digits)
}

export function fmtDateTime(v) {
  if (!v) return '—'
  const d = new Date(v)
  if (Number.isNaN(d.getTime())) return String(v)
  return d.toLocaleString('zh-CN', { hour12: false, timeZone: 'Asia/Shanghai' })
}

export function relDays(n) {
  if (n == null) return ''
  if (n > 0) return `逾期 ${n} 天`
  if (n < 0) return `剩余 ${-n} 天`
  return '今日到期'
}

/* 深红事实原因（§5.6）：后端返回结构化 dict，统一格式化为可读文案 */
export function criticalReasonText(r) {
  if (!r || typeof r !== 'object') return String(r ?? '')
  const date = fmtDate(r.planned_date || r.target_close_date)
  if (r.node_name) return `节点「${r.node_name}」计划 ${date} 晚于开业日`
  if (r.condition_key) return `必需条件「${r.condition_key}」计划 ${date} 晚于开业日`
  if (r.issue_desc) return `整改「${r.issue_desc}」计划销项 ${date} 晚于开业日`
  return JSON.stringify(r)
}

/* 锚点摘要文案 */
export function anchorSummary(item) {
  const a = item?.anchor
  if (!a) return null
  return {
    name: a.node_name,
    seq: a.seq,
    planned: fmtDate(a.planned_date),
    actual: fmtDate(a.actual_date),
    owner: a.owner || '—',
    overdue: a.overdue_days || 0,
    remaining: a.remaining_days,
    status: a.status,
  }
}

export function pct(v, digits = 0) {
  if (v == null) return '0%'
  return `${(Number(v) * 100).toFixed(digits)}%`
}

export function todayISO() {
  return new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' })
}

export function uid() {
  return (crypto.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`)
}

export function debounce(fn, ms = 250) {
  let t
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms) }
}

export function clamp(v, lo, hi) { return Math.min(hi, Math.max(lo, v)) }