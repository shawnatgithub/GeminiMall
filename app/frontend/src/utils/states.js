/* 业务状态元数据（PRD §5.1）：颜色 + 图标 + 文字三通道（FR-15 可访问性）。
   业务态：深红/红/黄/蓝/绿（无橙无灰）；数据态：未配置/不适用。 */

export const STATE_META = {
  CRITICAL: { label: '深红 · 开业风险', short: '深红', icon: 'warning', css: 'st-critical', color: 'var(--st-critical)', order: 0 },
  DELAYED: { label: '红色 · 延误', short: '延误', icon: 'error', css: 'st-delayed', color: 'var(--st-delayed)', order: 1 },
  WARNING: { label: '黄色 · 预警', short: '预警', icon: 'schedule', css: 'st-warning', color: 'var(--st-warning)', order: 2 },
  IN_PROGRESS: { label: '蓝色 · 进行中', short: '进行中', icon: 'progress', css: 'st-progress', color: 'var(--st-progress)', order: 3 },
  COMPLETED: { label: '绿色 · 完成', short: '完成', icon: 'check_circle', css: 'st-completed', color: 'var(--st-completed)', order: 4 },
  UNCONFIGURED: { label: '未配置', short: '未配置', icon: 'help', css: 'st-unconfigured', color: 'var(--st-unconfigured)', order: 5 },
  NOT_APPLICABLE: { label: '不适用', short: '不适用', icon: 'block', css: 'st-na', color: 'var(--st-na)', order: 6 },
}

export const BUSINESS_STATES = ['CRITICAL', 'DELAYED', 'WARNING', 'IN_PROGRESS', 'COMPLETED']

export function stateMeta(item) {
  if (!item) return STATE_META.IN_PROGRESS
  if (item.data_state === 'UNCONFIGURED') return STATE_META.UNCONFIGURED
  if (item.data_state === 'NOT_APPLICABLE') return STATE_META.NOT_APPLICABLE
  return STATE_META[item.state] || STATE_META.IN_PROGRESS
}

export function stateCss(item) { return stateMeta(item).css }

/* 图层元数据 */
export const LAYER_META = {
  leasing: { name: '招商进度', icon: 'handshake', mode: 'stage', unit: '阶段' },
  tc: { name: 'TC 租户协调', icon: 'engineering', mode: 'sequential', unit: '节点' },
  conditions: { name: '店铺工程条件', icon: 'bolt', mode: 'conditions', unit: '条件' },
  punchlist: { name: '查验整改', icon: 'fact_check', mode: 'punchlist', unit: '事项' },
}
export const LAYER_ORDER = ['leasing', 'tc', 'conditions', 'punchlist']

export const ROLE_META = {
  admin: { name: '系统管理员', icon: 'admin_panel_settings' },
  business_admin: { name: '业务管理员', icon: 'manage_accounts' },
  patrol: { name: '巡场员', icon: 'directions_walk' },
  viewer: { name: '只读账号', icon: 'visibility' },
}

export const NODE_STATUS = {
  not_started: { label: '未开始', icon: 'radio_button_unchecked' },
  in_progress: { label: '进行中', icon: 'pending' },
  completed: { label: '已完成', icon: 'check_circle' },
}

export const ISSUE_STATUS = ['未整改', '整改中', '已销项']
export const RISK_LEVELS = ['高', '中', '低']
export const RISK_META = {
  高: { color: 'var(--st-delayed)', icon: 'priority_high' },
  中: { color: 'var(--st-warning)', icon: 'remove' },
  低: { color: 'var(--st-progress)', icon: 'arrow_downward' },
}

/* 业态（与种子/规格矩阵一致） */
export const BUSINESS_FORMATS = ['零售', '餐饮', '超市', '影院', '儿童', '服务', '娱乐', '主力店']

/* 楼层导航器与校验的唯一来源：地上 5 层 + B1。L6 未纳入（18 分区零编号，spec 决策 6），
   放开它必须先有裁决过的刷新包。 */
export const FLOORS = ['L1', 'L2', 'L3', 'L4', 'L5', 'B1']