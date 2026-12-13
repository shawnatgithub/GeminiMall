/* API 客户端：JWT Bearer、统一错误信封 {code,message,details}、401 失效回调、
   409 版本冲突透传、blob 下载、multipart 上传。 */

const BASE = '/api'
let _token = localStorage.getItem('choukai_token') || ''
let _onUnauthorized = null

export function setToken(t) {
  _token = t || ''
  if (t) localStorage.setItem('choukai_token', t)
  else localStorage.removeItem('choukai_token')
}
export function getToken() { return _token }
export function onUnauthorized(fn) { _onUnauthorized = fn }

export class ApiError extends Error {
  constructor(status, payload) {
    const detail = payload?.detail
    const envelope = payload?.code ? payload
      : Array.isArray(detail) ? { code: 'VALIDATION_ERROR', message: 'Request validation failed', details: detail }
      : typeof detail === 'string' ? { message: detail }
      : detail || payload || {}
    super(envelope.message || `请求失败 (${status})`)
    this.status = status
    this.code = envelope.code || `HTTP_${status}`
    this.details = envelope.details ?? null
    this.payload = payload || {}
  }
}

async function request(method, path, { body, query, raw = false, formData = null, lease = null, signal } = {}) {
  let url = BASE + path
  if (query) {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(query)) {
      if (v !== undefined && v !== null && v !== '') qs.append(k, v)
    }
    const s = qs.toString()
    if (s) url += '?' + s
  }
  const headers = {}
  if (_token) headers['Authorization'] = `Bearer ${_token}`
  if (lease) {
    headers['X-Edit-Session'] = lease.edit_session_id
    headers['X-Lease-Token'] = lease.token
    headers['X-Lease-Generation'] = String(lease.generation)
  }
  let payload
  if (formData) {
    payload = formData
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  let res
  try {
    res = await fetch(url, { method, headers, body: payload, signal })
  } catch (e) {
    if (signal?.aborted) throw e
    throw new ApiError(0, { code: 'NETWORK_ERROR', message: '网络连接失败，请检查后端服务' })
  }
  if (res.status === 401) {
    if (_onUnauthorized) _onUnauthorized()
    throw new ApiError(401, await safeJson(res) || { code: 'UNAUTHORIZED', message: '会话已失效，请重新登录' })
  }
  if (raw) {
    if (!res.ok) throw new ApiError(res.status, await safeJson(res))
    return res
  }
  if (res.status === 204) return null
  const data = await safeJson(res)
  if (!res.ok) throw new ApiError(res.status, data)
  return data
}

async function safeJson(res) {
  try { return await res.json() } catch { return null }
}

const get = (p, query) => request('GET', p, { query })
const post = (p, body, query) => request('POST', p, { body, query })
const patch = (p, body) => request('PATCH', p, { body })
const put = (p, body) => request('PUT', p, { body })
const del = (p, query) => request('DELETE', p, { query })

export const api = {
  // 认证
  login: (username, password) => post('/auth/login', { username, password }),
  logout: () => post('/auth/logout'),
  changePassword: (old_password, new_password) => post('/auth/change-password', { old_password, new_password }),
  me: () => get('/users/me'),
  getPrefs: () => get('/users/me/preferences'),
  putPrefs: (body) => put('/users/me/preferences', body),

  // 元数据
  health: () => get('/health'),
  layers: () => get('/layers'),
  nodeTemplates: (layer) => get('/node-templates', { layer }),
  projectConfig: () => get('/project-config'),

  collaborationSnapshot: (layer, floor, signal) => request('GET', '/collaboration/snapshot', { query: { layer, floor }, signal }),
  eventStream: (after, signal) => request('GET', '/collaboration/events', { query: { after }, signal, raw: true }),

  // 地图
  mapState: (layer, floor) => get('/map/state', { layer, floor }),
  mapSvgUrl: (floor) => `${BASE}/map/svg/${floor}`,
  async mapSvg(floor) {
    const res = await request('GET', `/map/svg/${floor}`, { raw: true })
    return await res.text()
  },

  // 空间
  spaces: (query) => get('/spaces', query),
  space: (uid) => get(`/spaces/${uid}`),
  createSpace: (body) => post('/spaces', body),
  patchSpace: (uid, body, lease) => request('PATCH', `/spaces/${uid}`, { body, lease }),
  codeChange: (uid, body, lease) => request('POST', `/spaces/${uid}/code-change`, { body, lease }),
  leaseStatus: (uid) => get(`/spaces/${uid}/lease`),
  acquireLease: (uid, edit_session_id) => post(`/spaces/${uid}/lease/acquire`, { edit_session_id }),
  renewLease: (uid, proof) => post(`/spaces/${uid}/lease/renew`, proof),
  releaseLease: (uid, proof) => post(`/spaces/${uid}/lease/release`, proof),
  shopCommand: (uid, operations, lease) => request('POST', `/spaces/${uid}/commands`, { body: { operations }, lease }),

  // 节点
  nodes: (uid, layer) => get(`/spaces/${uid}/nodes`, { layer }),
  patchNode: (uid, key, body, lease) => request('PATCH', `/spaces/${uid}/nodes/${key}`, { body, lease }),
  createNode: (uid, body, lease) => request('POST', `/spaces/${uid}/nodes`, { body, lease }),
  deleteNode: (uid, key, version, layer, lease) => request('DELETE', `/spaces/${uid}/nodes/${key}`, { query: { version, layer }, lease }),

  // 工程条件
  conditions: (uid) => get(`/spaces/${uid}/conditions`),
  patchCondition: (uid, key, body, lease) => request('PATCH', `/spaces/${uid}/conditions/${key}`, { body, lease }),
  createCondition: (uid, body, lease) => request('POST', `/spaces/${uid}/conditions`, { body, lease }),

  // 整改
  issues: (uid) => get(`/spaces/${uid}/issues`),
  createIssue: (uid, body, lease) => request('POST', `/spaces/${uid}/issues`, { body, lease }),
  patchIssue: (uid, id, body, lease) => request('PATCH', `/spaces/${uid}/issues/${id}`, { body, lease }),

  // 底图刷新与编号裁决 (spec §2/§3)
  codeContract: () => get('/code-contract'),
  revisions: (query) => get('/revisions', query),
  revision: (id) => get(`/revisions/${id}`),
  revisionZones: (id) => get(`/revisions/${id}/zones`),
  // raw: true —— 底图是 SVG 文本不是 JSON, 走 safeJson 会静默变 null 而画不出图
  revisionBaseSvg: (id) => request('GET', `/revisions/${id}/base-svg`, { raw: true })
    .then((res) => res.text()),
  uploadRevisionPackage: (file) => {
    const fd = new FormData()
    fd.append('file', file)
    return request('POST', '/revisions/packages', { formData: fd })
  },
  putAdjudications: (id, body) => put(`/revisions/${id}/adjudications`, body),
  confirmRevision: (id, body) => post(`/revisions/${id}/confirm`, body),
  publishRevision: (id, body) => post(`/revisions/${id}/publish`, body),
  abandonRevision: (id, body) => post(`/revisions/${id}/abandon`, body),

  // 导入导出
  precheck: (file, idempotencyKey) => {
    const fd = new FormData()
    fd.append('file', file)
    return request('POST', '/import/excel/precheck', { formData: fd, query: { idempotency_key: idempotencyKey } })
  },
  confirmImport: (batchId) => post('/import/excel/confirm', undefined, { batch_id: batchId }),
  importTask: (batchId) => get(`/import/tasks/${batchId}`),
  importErrors: (batchId, query) => get(`/import/tasks/${batchId}/errors`, query),
  importBatches: (query) => get('/import/batches', query),
  rollbackBatch: (batchId, reason) => post(`/import/batches/${batchId}/rollback`, undefined, { reason }),
  async exportExcel() {
    const res = await request('GET', '/export/excel', { raw: true })
    const blob = await res.blob()
    const cd = res.headers.get('Content-Disposition') || ''
    const m = cd.match(/filename="?([^"]+)"?/)
    const name = m ? m[1] : `choukai_export_${Date.now()}.xlsx`
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = name
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(a.href), 4000)
    return name
  },

  // 管理
  users: () => get('/users'),
  createUser: (body) => post('/users', body),
  patchUser: (id, body) => patch(`/users/${id}`, body),
  auditLogs: (query) => get('/audit-logs', query),
  fieldVisibility: () => get('/field-visibility'),
  putVisibility: (rules, version) => put('/field-visibility', { rules, version }),
  conditionCatalog: () => get('/condition-catalog'),
  specMatrix: (business_format) => get('/format-spec-matrix', { business_format }),
  signOffMatrix: (body) => put('/format-spec-matrix', body),
  checkpointRules: () => get('/checkpoint-rules'),
}