const API_BASE = '/api/narrative-radar'

export function createRequestId(prefix = 'nr') {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}-${crypto.randomUUID()}`
  }
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

export async function apiGet(path, { signal, timeoutMs = 15000 } = {}) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(new Error('请求超时')), timeoutMs)
  const onAbort = () => controller.abort(signal.reason)
  if (signal) {
    if (signal.aborted) controller.abort(signal.reason)
    else signal.addEventListener('abort', onAbort, { once: true })
  }
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method: 'GET',
      headers: { Accept: 'application/json' },
      cache: 'no-store',
      signal: controller.signal,
    })
    const text = await res.text()
    const data = text ? safeJsonParse(text) : {}
    if (!res.ok) {
      throw new Error(data?.error || `请求失败（HTTP ${res.status}）`)
    }
    return data
  } finally {
    clearTimeout(timer)
    if (signal) signal.removeEventListener('abort', onAbort)
  }
}

export async function apiPost(path, body = {}, { signal, timeoutMs = 20000 } = {}) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(new Error('请求超时')), timeoutMs)
  const onAbort = () => controller.abort(signal.reason)
  if (signal) {
    if (signal.aborted) controller.abort(signal.reason)
    else signal.addEventListener('abort', onAbort, { once: true })
  }
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method: 'POST',
      headers: {
        Accept: 'application/json',
        'Content-Type': 'application/json',
        'X-NR-Plugin': '1',
      },
      body: JSON.stringify(body),
      cache: 'no-store',
      signal: controller.signal,
    })
    const text = await res.text()
    const data = text ? safeJsonParse(text) : {}
    if (!res.ok) {
      throw new Error(data?.error || `操作失败（HTTP ${res.status}）`)
    }
    return data
  } finally {
    clearTimeout(timer)
    if (signal) signal.removeEventListener('abort', onAbort)
  }
}

function safeJsonParse(text) {
  try {
    return JSON.parse(text)
  } catch {
    return { raw: text }
  }
}

export function fmtPct(val, digits = 2) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return '—'
  const n = Number(val)
  const sign = n > 0 ? '+' : ''
  return `${sign}${n.toFixed(digits)}%`
}

export function fmtPp(val, digits = 2) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return '—'
  const n = Number(val)
  const sign = n > 0 ? '+' : ''
  return `${sign}${n.toFixed(digits)} pp`
}

export function fmtNum(val, digits = 3) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return '—'
  return Number(val).toFixed(digits)
}

export function fmtTime(iso) {
  if (!iso || typeof iso !== 'string') return '时间未知'
  const s = iso.replace('T', ' ').replace(/\.\d+/, '')
  const m = /^(\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}(?::\d{2})?)?)/.exec(s)
  return m ? m[1] : s.slice(0, 19)
}

export function shortSymbol(sym) {
  return String(sym || '').replace(/\.(SZ|SH|BJ)$/i, '')
}

export function truncate(str, max = 90) {
  const s = String(str || '').trim()
  if (s.length <= max) return s
  return `${s.slice(0, max - 1)}…`
}

// Unified Chinese label mappings — never expose raw backend enum keys to users
export const ZH_LABELS = {
  // Evidence / tracking relations
  support: '支持',
  same_claim: '同一解释',
  oppose: '反对',
  counter: '反对',
  counterargument: '反例',
  paraphrase: '转述',
  mixed: '混合',
  conditional: '条件限定',
  related: '相关背景',
  related_context: '相关背景',
  background: '背景材料',
  undetermined: '待定',
  unknown: '无法判断',
  unrelated: '无关排除',
  literal_match_pending_review: '字面命中 · 待复核',
  pending_review: '待复核',

  // Holdings / source provenance
  official_fund_disclosure: '基金官方定期报告',
  third_party_holdings_transcription: '第三方持仓转引',
  saved_source: '已保存公开资料',
  partial: '部分可用',
  missing: '数据缺失',
  unavailable: '暂未取得',

  // Forecast replay & prospective statuses
  scored: '历史回放已评分',
  settled: '已结算',
  ready: '已就绪',
  pending_freeze: '待冻结（21:00）',
  frozen: '已冻结待到期',
  pending_maturity: '未到期',
  missing_sample: '缺正文样本',
  missing_market: '缺行情数据',
  missing_outcome: '待收盘行情',
  missing_data: '资料缺口',
  excluded: '未入池',
  public_history: '公开历史回放',
  strict_prospective: '严格前瞻冻结',
  unadjusted_price: '不复权价格收益率',

  // Cross-platform comparison
  insufficient_comparable_sources: '可比信源覆盖不足（暂不跨平台判分歧）',
  comparable: '满足可比条件',
  covered: '覆盖已记录',
  not_collected: '未采集',
  manual_pending: '待人工采集',
  blocked: '来源受限/拒访',
  active: '跟踪中',
  draft: '草稿',
  completed: '已完成',
  done: '已完成',
  failed: '失败',
  captured_bounded_supplement: '已采受限补充',
  blocked_previous_refusal: '沿用拒访止损',
  manual_browser_pending: '待人工浏览器采集',

  // OpenCLI 7 read-only platforms
  weixin_opencli: '微信公众号（OpenCLI）',
  weibo_opencli: '微博（OpenCLI）',
  xiaohongshu_opencli: '小红书（OpenCLI）',
  xueqiu_opencli: '雪球（OpenCLI）',
  twitter_opencli: 'X / Twitter（OpenCLI）',
  zhihu_opencli: '知乎（OpenCLI）',
  zsxq_opencli: '知识星球（OpenCLI）',

  // OpenCLI status & error codes
  ok: '本次读取成功',
  verified_empty: '本次检索返回空结果',
  opencli_unavailable: '本机未检测到 OpenCLI',
  opencli_browser_unavailable: 'OpenCLI 守护进程或浏览器扩展未连接',
  auth_required: '来源要求登录，本轮已停止',
  access_denied: '来源拒绝访问或要求验证，本轮已停止',
  rate_limited: '来源限流，本轮已停止',
  timeout: 'OpenCLI 调用超时',
  response_too_large: '响应超过 2MB 上限',
  schema_error: 'OpenCLI 响应结构与预期不符',
  opencli_error: 'OpenCLI 读取失败',
  skipped_after_previous_refusal: '同轮前序请求已停止，本项跳过',
  available_not_tested: '已有方式，本轮尚未核验',
  verified_empty_bounded_sample: '本次有界检索返回空样本',
  not_collected_or_unavailable: '本次未采集或来源不可用',
  no_daily_discussion_passed_heat_and_date: '今日有界检索未命中达标讨论',
}

export function zhLabel(code, fallback) {
  if (!code) return fallback || '未知'
  const key = String(code).trim()
  return ZH_LABELS[key] || fallback || key
}
