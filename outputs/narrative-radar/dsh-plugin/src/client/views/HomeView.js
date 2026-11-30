import { apiPost, fmtNum, fmtPct, fmtPp, fmtTime, truncate, zhLabel } from '../api.js'

export function HomeView(React, props) {
  const h = React.createElement
  const { useState } = React
  const {
    data,
    searchText,
    onOpenTracking,
    onOpenDiscovery,
    onOpenEtf,
    onOpenForecast,
    onAskCopilot,
    onRefresh,
  } = props

  const [headlineFilter, setHeadlineFilter] = useState('all')
  const [alertsOpen, setAlertsOpen] = useState(false)
  const [ackBusyId, setAckBusyId] = useState('')
  const q = String(searchText || '').trim().toLowerCase()

  const headlines = Array.isArray(data.headlines?.items) ? data.headlines.items : []
  const counts = data.headlines?.counts || {}
  const trackingItems = Array.isArray(data.tracking?.items) ? data.tracking.items : []
  const quotes = Array.isArray(data.etfState?.quotes) ? data.etfState.quotes : []
  const alerts = Array.isArray(data.etfState?.alerts) ? data.etfState.alerts : []
  const unreadAlerts = alerts.filter((a) => a.status !== 'acknowledged')
  const forecastLatest = data.forecastLatest || {}
  const forecastComparison = forecastLatest.comparison || null
  const forecastItems = Array.isArray(forecastLatest.items) ? forecastLatest.items : []
  const subSources = Array.isArray(data.subscriptions?.sources) ? data.subscriptions.sources : []
  const notesCount = data.notesList?.count ?? (Array.isArray(data.notesList?.items) ? data.notesList.items.length : 0)

  const filteredHeadlines = headlines.filter((item) => {
    if (headlineFilter !== 'all' && item.kind !== headlineFilter) return false
    if (!q) return true
    return `${item.title || ''} ${item.summary || ''} ${item.source_name || ''}`.toLowerCase().includes(q)
  })

  const filteredTracking = trackingItems.filter((item) => {
    if (!q) return true
    return `${item.title || ''} ${item.proposition || ''} ${(item.symbols || []).join(' ')}`.toLowerCase().includes(q)
  })

  async function handleAckAlert(alertId) {
    setAckBusyId(alertId)
    try {
      await apiPost('/api/etf/acknowledge', { alert_id: alertId })
      await onRefresh?.()
    } catch { /* ignore */ } finally {
      setAckBusyId('')
    }
  }

  return h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
    // Compact single-row digest banner matching Screenshot 1
    h('section', { className: 'nr-banner', 'aria-label': '今日工作台概览' },
      h('span', { className: 'nr-badge is-blue' }, '今日'),
      h('div', { style: { flex: 1, minWidth: 0, fontSize: '12.5px' } },
        `跟踪 ${trackingItems.length} 条叙事 · 动态 ${headlines.length} 条（叙事 ${counts.narrative ?? 0} / 候选 ${counts.candidate ?? 0} / 订阅 ${counts.subscription ?? 0}） · 个人线索 ${notesCount} 条 · 知识库 ${data.knowledgeState?.count ?? 0} 份（${data.knowledgeState?.agent_enabled_count ?? 0} 可检索）`,
      ),
      h('button', {
        type: 'button',
        className: `nr-badge ${unreadAlerts.length > 0 ? 'is-amber' : ''}`,
        style: { cursor: 'pointer' },
        onClick: () => setAlertsOpen(true),
      }, `异动提醒 ${unreadAlerts.length || alerts.length}`),
      h('button', { type: 'button', className: 'nr-btn', onClick: onRefresh }, '刷新视图'),
    ),

    // Equal-height 2x2 dashboard grid — all 4 core cards visible above the fold at 1440x900
    h('div', { className: 'nr-home-grid' },
      // Card 1: 叙事动态
      h('section', { className: 'nr-card nr-home-card' },
        h('div', { className: 'nr-card-head' },
          h('div', { style: { display: 'flex', alignItems: 'center', gap: '6px' } },
            h('h2', { className: 'nr-card-title' }, '叙事动态'),
            h('span', { className: 'nr-badge is-green' }, `${headlines.length} 条`),
          ),
          h('button', { type: 'button', className: 'nr-btn', onClick: () => onOpenDiscovery() }, '发现新线索 →'),
        ),
        h('div', { className: 'nr-pills' },
          ...[
            { id: 'all', label: `全部 ${headlines.length}` },
            { id: 'narrative', label: `叙事 ${counts.narrative ?? 0}` },
            { id: 'candidate', label: `候选 ${counts.candidate ?? 0}` },
            { id: 'subscription', label: `订阅 ${counts.subscription ?? 0}` },
          ].map((f) =>
            h('button', {
              key: f.id,
              type: 'button',
              className: `nr-pill${headlineFilter === f.id ? ' is-active' : ''}`,
              onClick: () => setHeadlineFilter(f.id),
            }, f.label),
          ),
        ),
        h('div', { className: 'nr-home-card-body' },
          filteredHeadlines.length === 0
            ? h('div', { className: 'nr-empty' }, '当前筛选下没有匹配的叙事动态。')
            : filteredHeadlines.slice(0, 8).map((item) =>
                h('div', {
                  key: `${item.kind}-${item.id}`,
                  className: 'nr-row',
                  onClick: () => {
                    if (item.kind === 'narrative') onOpenTracking(item.id)
                    else onOpenDiscovery({ kind: item.kind, id: item.id, title: item.title })
                  },
                },
                  h('div', { className: 'nr-row-top' },
                    h('span', { className: 'nr-row-title' }, truncate(item.title, 34)),
                    h('span', { className: `nr-badge ${item.kind === 'narrative' ? 'is-green' : item.kind === 'subscription' ? 'is-blue' : ''}` },
                      item.kind === 'narrative' ? '叙事档案' : item.kind === 'subscription' ? '订阅更新' : '解释候选',
                    ),
                  ),
                  h('div', { className: 'nr-row-top' },
                    h('span', { className: 'nr-quiet' }, `${item.source_name || '本机档案'} · ${fmtTime(item.published_at || item.updated_at)}`),
                    h('button', {
                      type: 'button',
                      className: 'nr-btn',
                      style: { height: '21px', padding: '0 6px', fontSize: '11px' },
                      onClick: (e) => {
                        e.stopPropagation()
                        onAskCopilot(`请结合原文出处解读「${item.title}」的适用条件与证据边界。`, { articleTitle: item.title })
                      },
                    }, '问协同'),
                  ),
                ),
              ),
        ),
      ),

      // Card 2: 继续跟踪
      h('section', { className: 'nr-card nr-home-card' },
        h('div', { className: 'nr-card-head' },
          h('div', { style: { display: 'flex', alignItems: 'center', gap: '6px' } },
            h('h2', { className: 'nr-card-title' }, '继续跟踪'),
            h('span', { className: 'nr-badge' }, `${trackingItems.length} 条`),
          ),
          h('button', { type: 'button', className: 'nr-btn', onClick: () => onOpenTracking() }, '全部叙事 →'),
        ),
        h('div', { className: 'nr-home-card-body' },
          filteredTracking.length === 0
            ? h('div', { className: 'nr-empty' }, '暂无匹配的已跟踪叙事。')
            : filteredTracking.map((w) =>
                h('button', {
                  key: w.id,
                  type: 'button',
                  className: 'nr-row',
                  onClick: () => onOpenTracking(w.id),
                },
                  h('div', { className: 'nr-row-top' },
                    h('span', { className: 'nr-row-title' }, truncate(w.title, 34)),
                    h('span', { className: 'nr-badge is-green' }, `v${w.revision ?? 1}`),
                  ),
                  w.proposition ? h('div', { className: 'nr-muted', style: { fontSize: '11.5px' } }, truncate(w.proposition, 64)) : null,
                  h('div', { className: 'nr-quiet' },
                    `标的：${(w.symbols || []).length ? w.symbols.join(', ') : '未绑定'} · ${fmtTime(w.updated_at || w.created_at)}`,
                  ),
                ),
              ),
        ),
      ),

      // Card 3: ETF 五日预测实验
      h('section', { className: 'nr-card nr-home-card' },
        h('div', { className: 'nr-card-head' },
          h('div', { style: { display: 'flex', alignItems: 'center', gap: '6px' } },
            h('h2', { className: 'nr-card-title' }, 'ETF 五日预测实验'),
            h('span', { className: 'nr-badge is-amber' }, '历史回放 / 前瞻分离'),
          ),
          h('button', { type: 'button', className: 'nr-btn', onClick: () => onOpenForecast() }, '进入实验 →'),
        ),
        h('div', { className: 'nr-home-card-body' },
          forecastComparison
            ? h('div', { className: 'nr-row', onClick: () => onOpenForecast({ topicId: forecastComparison.topic_id, day: forecastComparison.day }) },
                h('div', { className: 'nr-row-top' },
                  h('span', { className: 'nr-row-title' }, `${forecastComparison.title || '行业 ETF 对照'} · 基准 ${forecastComparison.benchmark || '000300'}`),
                  h('span', { className: 'nr-badge is-blue nr-num' }, `${forecastComparison.entry || '—'} → ${forecastComparison.exit || '—'}`),
                ),
                Array.isArray(forecastComparison.rows) && forecastComparison.rows.length > 0
                  ? h('div', { className: 'nr-table-wrap' },
                      h('table', { className: 'nr-table' },
                        h('thead', null,
                          h('tr', null,
                            h('th', null, '标的'),
                            h('th', null, '行情＋报道占比'),
                            h('th', null, '实际五日超额'),
                          ),
                        ),
                        h('tbody', null,
                          ...forecastComparison.rows.slice(0, 3).map((r, i) =>
                            h('tr', { key: i },
                              h('td', null, r.asset_label || r.asset || '—'),
                              h('td', { className: 'nr-num' }, fmtPp(r.predictions?.tn ?? r.tn)),
                              h('td', { className: 'nr-num' }, fmtPp(r.actual)),
                            ),
                          ),
                        ),
                      ),
                    )
                  : null,
              )
            : null,
          ...forecastItems.slice(0, 2).map((item, idx) =>
            h('button', {
              key: item.id || idx,
              type: 'button',
              className: 'nr-row',
              onClick: () => onOpenForecast({ snapshotId: item.id, topicId: item.topic_id, day: item.day }),
            },
              h('div', { className: 'nr-row-top' },
                h('span', { className: 'nr-row-title' }, `${item.title || item.topic_id} · ${item.asset || ''}`),
                h('span', { className: 'nr-badge' }, zhLabel(item.status, '已保存')),
              ),
              h('div', { className: 'nr-quiet nr-num' },
                `归组日 ${item.day || '—'} · 窗口 ${item.entry || '—'} → ${item.exit || '—'} · 实际 ${fmtPp(item.actual)}`,
              ),
            ),
          ),
        ),
      ),

      // Card 4: 自选 ETF 观察与订阅信源
      h('section', { className: 'nr-card nr-home-card' },
        h('div', { className: 'nr-card-head' },
          h('h2', { className: 'nr-card-title' }, '自选 ETF 观察与订阅信源'),
          h('button', { type: 'button', className: 'nr-btn', onClick: () => onOpenEtf() }, '我的ETF →'),
        ),
        h('div', { className: 'nr-home-card-body' },
          quotes.length === 0
            ? h('div', { className: 'nr-empty' }, '暂无自选 ETF 行情快照。')
            : h('div', { className: 'nr-table-wrap' },
                h('table', { className: 'nr-table' },
                  h('thead', null,
                    h('tr', null,
                      h('th', null, '证券'),
                      h('th', null, '现价'),
                      h('th', null, '涨跌幅'),
                      h('th', null, '观测时点'),
                    ),
                  ),
                  h('tbody', null,
                    ...quotes.map((qItem) => {
                      const chg = Number(qItem.change_pct)
                      const cls = Number.isNaN(chg) ? '' : chg > 0 ? 'nr-up' : chg < 0 ? 'nr-down' : ''
                      return h('tr', {
                        key: qItem.symbol,
                        style: { cursor: 'pointer' },
                        onClick: () => onOpenEtf(qItem.symbol),
                      },
                        h('td', null,
                          h('strong', null, qItem.name || qItem.symbol),
                          h('div', { className: 'nr-quiet nr-num' }, qItem.symbol),
                        ),
                        h('td', { className: 'nr-num' }, fmtNum(qItem.last, 3)),
                        h('td', { className: `nr-num ${cls}` }, fmtPct(qItem.change_pct, 2)),
                        h('td', { className: 'nr-quiet nr-num' }, fmtTime(qItem.quote_at)),
                      )
                    }),
                  ),
                ),
              ),
          h('div', { style: { borderTop: '1px solid var(--nr-border)', paddingTop: '8px', display: 'flex', flexDirection: 'column', gap: '5px' } },
            h('div', { className: 'nr-row-top' },
              h('span', { className: 'nr-muted', style: { fontWeight: 600, fontSize: '12px' } }, `我的订阅信源（${subSources.length}）`),
              h('span', { className: 'nr-quiet' }, '播客介绍 ≠ 逐字稿'),
            ),
            ...subSources.map((s) =>
              h('div', { key: s.source_id, className: 'nr-row-top', style: { fontSize: '12px' } },
                h('span', null, `${s.name}（${s.kind === 'podcast' ? '播客' : s.kind || 'RSS'}）`),
                h('span', { className: `nr-badge ${s.active ? 'is-green' : ''}` }, s.active ? '已启用' : '停用'),
              ),
            ),
          ),
        ),
      ),
    ),

    // ETF Alerts modal drawer
    alertsOpen
      ? h('div', { className: 'nr-modal-backdrop', onClick: () => setAlertsOpen(false) },
          h('div', { className: 'nr-modal', onClick: (e) => e.stopPropagation() },
            h('div', { className: 'nr-card-head' },
              h('h3', { className: 'nr-card-title' }, `自选 ETF 异动提醒（共 ${alerts.length} 条，未确认 ${unreadAlerts.length} 条）`),
              h('button', { type: 'button', className: 'nr-btn', onClick: () => setAlertsOpen(false) }, '关闭'),
            ),
            h('div', { className: 'nr-quiet' }, '异动记录仅反映页面内行情监测对阈值规则的触发观测，不代表交易建议或精确盘中穿线时刻。'),
            alerts.length === 0
              ? h('div', { className: 'nr-empty' }, '暂无异动记录。')
              : h('div', { className: 'nr-list' },
                  ...alerts.map((a) =>
                    h('div', { key: a.id, className: 'nr-row', style: { cursor: 'default' } },
                      h('div', { className: 'nr-row-top' },
                        h('span', { className: 'nr-row-title' }, `${a.name || a.symbol} · ${a.label || a.rule_type}`),
                        h('div', { style: { display: 'flex', gap: '6px', alignItems: 'center' } },
                          h('span', { className: `nr-badge ${a.status === 'acknowledged' ? '' : 'is-amber'}` }, a.status === 'acknowledged' ? '已确认' : '未读'),
                          a.status !== 'acknowledged'
                            ? h('button', {
                                type: 'button',
                                className: 'nr-btn',
                                style: { height: '22px', fontSize: '11px' },
                                disabled: ackBusyId === a.id,
                                onClick: () => void handleAckAlert(a.id),
                              }, ackBusyId === a.id ? '确认中…' : '标记已读')
                            : null,
                        ),
                      ),
                      h('div', { className: 'nr-quiet nr-num' },
                        `观测值 ${fmtPct(a.value_pct, 2)}（阈值 ${a.threshold_pct}%） · 行情时点 ${fmtTime(a.quote_at)}`,
                      ),
                    ),
                  ),
                ),
          ),
        )
      : null,
  )
}
