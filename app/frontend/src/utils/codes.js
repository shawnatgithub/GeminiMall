/* 裁决页的编号语义层 (Plan 3 Task 4)。刻意不碰 DOM、不引组件。
   正则字面量不在这里 —— 由后端 code_contract 经 /api/code-contract 下发,
   这里只负责缓存与使用。历史上三条各抄一份导致放宽拆铺口径时漏改一处
   (app/backend/app/code_contract.py 的 docstring 记着), 前端不再重演。 */
import { api } from '@/api/client'

/* spec §3.1 的四个分组, 顺序即页面队列顺序 (建议唯一 → 需人工挑 → 存疑 → 无字)。
   键名照抄后端 revision_package.STATE_BY_HOW 推出的 state, 不另起中文名;
   标题取 spec §3.1 表格的组名, 去掉「N 个」「X m」这类要按行数据现算的量词。 */
export const GROUPS = ['unique', 'multi', 'outside', 'none']
export const GROUP_LABEL = {
  unique: '编号文字在分区内',
  multi: '分区内有多个编号文字',
  outside: '编号文字在分区外',
  none: '未找到编号文字',
}

let contract = null

/** 取一次、缓一次。失败也缓存一个"无契约"对象, 免得每行输入都重试打后端。 */
export async function loadCodeContract(force = false) {
  if (contract && !force) return contract
  try {
    const c = await api.codeContract()
    // new RegExp(undefined) 会得到 /(?:)/ —— 一条匹配一切的正则, 校验器静默失效。
    // 端点字段改名或返回空体时必须落到下面的 catch 走降级, 不能带着假阳性上线。
    if (typeof c?.space_code !== 'string' || typeof c?.leasing_code !== 'string') {
      throw new Error('code-contract 未返回 pattern 字符串')
    }
    contract = {
      space: new RegExp(c.space_code),
      leasing: new RegExp(c.leasing_code),
      suffixCase: c.suffix_case || 'lower',
    }
  } catch {
    contract = { space: null, leasing: null, suffixCase: 'lower' }
  }
  return contract
}

export function groupOf(item) {
  return GROUPS.includes(item.state) ? item.state : 'none'
}

/** 该分区默认落哪种裁决结果; null = 平台不替人决定, 必须管理员点。
   adopted_suggestion 在服务端要求"建议编号在本层有在册铺位"
   (adjudication._bind 的 SUGGESTION_NOT_ADOPTABLE), 所以判据是 uid 而不是 state。
   L2~L4 首次建库时 uid 恒为 null, 批量动作因此必须是 new_space。 */
export function defaultOutcome(item) {
  if (item.adjudication) return item.adjudication.outcome
  if (item.state !== 'unique') return null
  // adoptable 就是服务端对 SUGGESTION_NOT_ADOPTABLE 的同一判据 (adjudication.py:177),
  // 能用就别重推; 老包或漏字段时退回"有在册 uid 才可采纳"。
  const canAdopt = item.adoptable ?? !!item.suggested_space_uid
  if (canAdopt) return 'adopted_suggestion'
  return item.suggested_space_code ? 'new_space' : null
}

/* 只做形状切分, 不复述楼层集合: 后端 SPACE_CODE_RE 管的是 (B[1-3]|L[1-5]),
   这里写死 [1-5] 就会多出一个第二真源 (拆铺字母与楼层集合都改过口径)。楼层合法性
   唯一由 validatePair 用下发契约判。 */
const SEAM = /^([BL])(\d)-SHOP-(\d{3}[A-Za-z]?)$/

/** L4-SHOP-405a → L405a。楼层号即招商编号首位数字, 所以丢掉 `-SHOP-` 右侧的楼层 token。
   不自洽就返回空: 全部映射表 194 对真实 (空间编码, 招商编号) 里“首位数字 == 楼层号”
   零例外, 而 L4-SHOP-205a → L205a 这种派生两边正则都会放过 —— 它不是格式错误而是
   把身份悄悄改到另一层, 比留空让管理员重填更坏。 */
export function splitPair(spaceCode) {
  const m = SEAM.exec((spaceCode || '').trim())
  return m && m[2] === m[3][0] ? m[1] + m[3] : ''
}

export function validatePair(c, spaceCode, leasingCode) {
  if (!c || !c.space) return null
  const s = (spaceCode || '').trim()
  const l = (leasingCode || '').trim()
  if (!s || !l) return '空间编码与招商编号必填'
  if (!c.space.test(s)) return '空间编码格式不符（形如 L4-SHOP-405a）'
  if (!c.leasing.test(l)) return '招商编号格式不符（形如 L405a）'
  return null
}

/** 行模型 → PUT 请求体。四种 outcome 的必填/禁填矩阵逐格对齐 adjudication._bind。 */
export function buildRow(serial, outcome, form = {}) {
  if (!outcome) return { zone_serial: serial, outcome: null }
  const row = { zone_serial: serial, outcome }
  // cad_code 是留痕不是身份字段: _bind 对四种 outcome 都调 _cad(), 所以统一带上即可。
  const cad = (form.cad_code || '').trim()
  if (cad) row.cad_code = cad
  if (outcome === 'manual_code') {
    const uid = (form.space_uid || '').trim()
    if (uid) row.space_uid = uid   // 空 uid 交给服务端 UID_NOT_CLAIMABLE, 这里不假填
  } else if (outcome === 'new_space') {
    row.proposed_space_code = (form.space || '').trim()
    row.proposed_leasing_code = (form.leasing || '').trim()
  }
  // adopted_suggestion / not_on_plan 只带 zone_serial + outcome(+cad_code):
  // 多带 space_uid 或 proposal 会分别撞 ADOPTION_IS_SERVER_RESOLVED / NOT_ON_PLAN_TAKES_NO_CODE。
  return row
}

/** spec §3 组 2/3「从原文选一个」的候选来源。刻意只做纯文本拆分:
    图纸原文可能还是 NL 旧写法, 把 NL203 翻成 L203 是离线管线 rename_rule 的职责
    (scripts/shop_codes.py), 前端再抄一份前缀规则就成了第二定义点。
    所以这里只负责"让管理员看清有几个候选", 能不能一键填入由 Task 7 用
    splitPair() 判定 —— 它背后就是后端下发的那条契约。 */
export function cadTokens(item) {
  const seen = new Set()
  // `+` 是管线写“一个分区多个编号”的真实分隔符 (data/L2_shop_mapping.csv 的
  // NL221+NL222), 漏了它就把两个可填候选压成一个填不了的串, 恰好废掉本函数的目的。
  for (const t of (item.cad_text || '').split(/[+/、,;；\s]+/)) {
    if (t.trim()) seen.add(t.trim())
  }
  return [...seen]
}
