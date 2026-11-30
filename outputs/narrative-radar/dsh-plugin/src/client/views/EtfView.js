import { apiPost, fmtNum, fmtPct, fmtPp, fmtTime, shortSymbol, truncate, zhLabel } from '../api.js'

function createEtfDualChart(React) {
  const h = React.createElement
  const { useState } = React

  return function EtfDualChart({ curve, symbol, rangeDays, showEvents, eventMarkers }) {
    const [hoverIdx, setHoverIdx] = useState(null)

    if (!Array.isArray(curve) || curve.length < 2) {
      return h('div', { className: 'nr-empty' }, '暂无可绘制的已存价格序列。')
    }

    const sliced = rangeDays > 0 && curve.length > rangeDays ? curve.slice(-rangeDays) : curve
    const width = 820
    const priceTop = 20
    const priceHeight = 230
    const ddTop = 276
    const ddHeight = 82
    const totalHeight = 382
    const padL = 50
    const padR = 16
    const plotW = width - padL - padR

    const closes = sliced.map((p) => Number(p.split_adjusted_close ?? p.close))
    const dds = sliced.map((p) => Number(p.drawdown_pct ?? 0))
    const minP = Math.min(...closes)
    const maxP = Math.max(...closes)
    const spanP = Math.max(maxP - minP, 1e-6)
    const minDD = Math.min(-5, ...dds)

    const xAt = (i) => padL + (i / Math.max(sliced.length - 1, 1)) * plotW
    const yP = (v) => priceTop + (1 - (v - minP) / spanP) * priceHeight
    const yDD = (v) => ddTop + (Math.abs(v) / Math.max(Math.abs(minDD), 1)) * ddHeight

    const pricePath = closes.map((v, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yP(v).toFixed(1)}`).join(' ')
    const priceArea = `${pricePath} L${xAt(closes.length - 1).toFixed(1)},${(priceTop + priceHeight).toFixed(1)} L${padL},${(priceTop + priceHeight).toFixed(1)} Z`
    const ddPath = dds.map((v, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yDD(v).toFixed(1)}`).join(' ')
    const ddArea = `M${padL},${ddTop} ${dds.map((v, i) => `L${xAt(i).toFixed(1)},${yDD(v).toFixed(1)}`).join(' ')} L${xAt(dds.length - 1).toFixed(1)},${ddTop} Z`

    // Map narrative/mention dates onto sliced curve dates
    const dateIdxMap = new Map(sliced.map((p, i) => [p.date, i]))
    const visibleEvents = showEvents && Array.isArray(eventMarkers)
      ? eventMarkers.filter((ev) => dateIdxMap.has(ev.date))
      : []

    const activeIdx = hoverIdx !== null && hoverIdx >= 0 && hoverIdx < sliced.length ? hoverIdx : sliced.length - 1
    const pt = sliced[activeIdx]
    const activeX = xAt(activeIdx)
    const activeYP = yP(closes[activeIdx])
    const activeDateEvents = visibleEvents.filter((ev) => ev.date === pt.date)

    const tickIndices = [0, Math.floor(sliced.length * 0.25), Math.floor(sliced.length * 0.5), Math.floor(sliced.length * 0.75), sliced.length - 1]

    return h('div', { style: { display: 'flex', flexDirection: 'column', gap: '8px' } },
      h('div', { className: 'nr-row-top', style: { flexWrap: 'wrap', fontSize: '12px' } },
        h('div', { className: 'nr-pills' },
          h('span', { className: 'nr-badge is-blue nr-num' }, `日期 ${pt.date}`),
          h('span', { className: 'nr-badge nr-num' }, `复权收盘 ${fmtNum(pt.split_adjusted_close ?? pt.close, 3)}`),
          h('span', { className: 'nr-badge is-red nr-num' }, `回撤 ${fmtPct(pt.drawdown_pct, 2)}`),
          activeDateEvents.length > 0
            ? h('span', { className: 'nr-badge is-amber' }, `当日观测线索 ${activeDateEvents.length} 条：${truncate(activeDateEvents[0].label, 22)}`)
            : null,
        ),
        h('span', { className: 'nr-quiet' }, `${symbol} · 展示 ${sliced.length}/${curve.length} 个交易日`),
      ),
      h('svg', {
        viewBox: `0 0 ${width} ${totalHeight}`,
        style: { width: '100%', height: 'auto', display: 'block', borderRadius: '9px', background: 'var(--nr-surface-2)', border: '1px solid var(--nr-border)' },
        onMouseMove: (e) => {
          const rect = e.currentTarget.getBoundingClientRect()
          if (!rect.width) return
          const relX = ((e.clientX - rect.left) / rect.width) * width
          const ratio = Math.max(0, Math.min(1, (relX - padL) / plotW))
          setHoverIdx(Math.round(ratio * (sliced.length - 1)))
        },
        onMouseLeave: () => setHoverIdx(null),
      },
        // Horizontal grid lines for price
        ...[0, 0.25, 0.5, 0.75, 1].map((t, idx) => {
          const y = priceTop + t * priceHeight
          const val = maxP - t * spanP
          return h('g', { key: `g-${idx}` },
            h('line', { x1: padL, x2: width - padR, y1: y, y2: y, stroke: 'var(--nr-border)', strokeDasharray: '3 3' }),
            h('text', { x: padL - 6, y: y + 4, textAnchor: 'end', fill: 'var(--nr-text-3)', fontSize: '10.5' }, val.toFixed(2)),
          )
        }),
        h('path', { d: priceArea, fill: 'var(--nr-accent-soft)' }),
        h('path', { d: pricePath, fill: 'none', stroke: 'var(--nr-accent)', strokeWidth: '2' }),

        // Narrative event markers (time alignment only, never causal inference)
        ...visibleEvents.map((ev, i) => {
          const idx = dateIdxMap.get(ev.date)
          const cx = xAt(idx)
          const cy = yP(closes[idx])
          return h('g', { key: `ev-${ev.date}-${i}` },
            h('line', { x1: cx, x2: cx, y1: priceTop, y2: priceTop + priceHeight, stroke: 'var(--nr-amber)', strokeDasharray: '2 3', opacity: '0.55' }),
            h('circle', { cx, cy, r: '4.5', fill: 'var(--nr-amber)', stroke: 'var(--nr-surface)', strokeWidth: '1.5' }),
          )
        }),

        // Drawdown divider & area
        h('line', { x1: padL, x2: width - padR, y1: ddTop, y2: ddTop, stroke: 'var(--nr-border-strong)' }),
        h('text', { x: padL - 6, y: ddTop + 10, textAnchor: 'end', fill: 'var(--nr-text-3)', fontSize: '10' }, '0%'),
        h('text', { x: padL - 6, y: ddTop + ddHeight, textAnchor: 'end', fill: 'var(--nr-up)', fontSize: '10' }, `${minDD.toFixed(0)}%`),
        h('path', { d: ddArea, fill: 'var(--nr-up-soft)' }),
        h('path', { d: ddPath, fill: 'none', stroke: 'var(--nr-up)', strokeWidth: '1.4' }),

        // Hover crosshair
        h('line', { x1: activeX, x2: activeX, y1: priceTop, y2: ddTop + ddHeight, stroke: 'var(--nr-blue)', strokeDasharray: '3 2', opacity: '0.85' }),
        h('circle', { cx: activeX, cy: activeYP, r: '4', fill: 'var(--nr-accent)', stroke: 'var(--nr-surface)', strokeWidth: '1.6' }),

        // Date ticks
        ...tickIndices.map((ti, idx) =>
          h('text', {
            key: `t-${idx}`,
            x: xAt(ti),
            y: totalHeight - 7,
            textAnchor: idx === 0 ? 'start' : idx === tickIndices.length - 1 ? 'end' : 'middle',
            fill: 'var(--nr-text-3)',
            fontSize: '10.5',
          }, sliced[ti]?.date || ''),
        ),
      ),
    )
  }
}

export function createEtfView(React) {
  const h = React.createElement
  const { useState, useEffect } = React
  const DualChart = createEtfDualChart(React)

  return function EtfView(props) {
    const {
      etfState,
      forecastList,
      initialSymbol,
      initialSubTab,
      initialForecastParams,
      searchText,
      onContextChange,
      onAskCopilot,
    } = props

    const watchlist = Array.isArray(etfState?.watchlist) ? etfState.watchlist : []
    const quotes = Array.isArray(etfState?.quotes) ? etfState.quotes : []
    const quoteMap = new Map(quotes.map((q) => [q.symbol, q]))

    const [symbol, setSymbol] = useState(() => initialSymbol || watchlist[0]?.symbol || quotes[0]?.symbol || '159995.SZ')
    const [subTab, setSubTab] = useState(() => initialSubTab || 'performance')
    const [rangeDays, setRangeDays] = useState(0)
    const [showEvents, setShowEvents] = useState(true)
    const [analytics, setAnalytics] = useState(null)
    const [analyticsLoading, setAnalyticsLoading] = useState(false)
    const [analyticsError, setAnalyticsError] = useState('')
    const [expandedCompany, setExpandedCompany] = useState('')

    // Forecast replay state
    const snapshots = Array.isArray(forecastList?.snapshots) ? forecastList.snapshots : []
    const [snapId, setSnapId] = useState(() => initialForecastParams?.snapshotId || forecastList?.standard_id || forecastList?.default_id || snapshots[0]?.id || '')
    const activeSnap = snapshots.find((s) => s.id === snapId) || snapshots[0] || null
    const snapTopics = Array.isArray(activeSnap?.topics) ? activeSnap.topics : []
    const [topicId, setTopicId] = useState(() => initialForecastParams?.topicId || (typeof snapTopics[0] === 'object' ? snapTopics[0]?.id : snapTopics[0]) || 'ai-work')
    const [replay, setReplay] = useState(null)
    const [replayLoading, setReplayLoading] = useState(false)
    const [replayError, setReplayError] = useState('')
    const [inspectedDay, setInspectedDay] = useState(null)
    const [dayInspectData, setDayInspectData] = useState(null)
    const [dayInspectLoading, setDayInspectLoading] = useState(false)

    useEffect(() => {
      if (initialSymbol && initialSymbol !== symbol) setSymbol(initialSymbol)
    }, [initialSymbol])

    useEffect(() => {
      if (initialSubTab && initialSubTab !== subTab) setSubTab(initialSubTab)
    }, [initialSubTab])

    useEffect(() => {
      if (!snapId && (forecastList?.standard_id || snapshots[0]?.id)) {
        setSnapId(forecastList?.standard_id || snapshots[0]?.id)
      }
    }, [snapshots.length])

    useEffect(() => {
      if (!symbol) return
      let cancelled = false
      setAnalyticsLoading(true)
      setAnalyticsError('')
      const q = quoteMap.get(symbol)
      onContextChange?.({
        etfSymbol: symbol,
        etfLabel: `${q?.name || shortSymbol(symbol)} ${shortSymbol(symbol)}`,
        selection: { kind: 'etf', symbol },
      })
      apiPost('/api/etf/analytics', { symbol })
        .then((res) => { if (!cancelled) setAnalytics(res) })
        .catch((err) => { if (!cancelled) setAnalyticsError(err?.message || '读取 ETF 分析数据失败') })
        .finally(() => { if (!cancelled) setAnalyticsLoading(false) })
      return () => { cancelled = true }
    }, [symbol])

    useEffect(() => {
      if (subTab !== 'forecast' || !snapId || !topicId) return
      let cancelled = false
      setReplayLoading(true)
      setReplayError('')
      apiPost('/api/etf/forecast-replay/run', { id: snapId, topic_id: topicId })
        .then((res) => { if (!cancelled) setReplay(res) })
        .catch((err) => { if (!cancelled) setReplayError(err?.message || '运行历史回放失败') })
        .finally(() => { if (!cancelled) setReplayLoading(false) })
      return () => { cancelled = true }
    }, [subTab, snapId, topicId])

    async function inspectDateRow(row) {
      setInspectedDay(row.day)
      setDayInspectLoading(true)
      onContextChange?.({ forecastDay: row.day })
      try {
        const res = await apiPost('/api/etf/forecast-operations/inspect', {
          id: snapId,
          topic_id: topicId,
          day: row.day,
        })
        setDayInspectData(res)
      } catch (err) {
        setDayInspectData({ error: err?.message || '读取日期详情失败', row })
      } finally {
        setDayInspectLoading(false)
      }
    }

    const activeQuote = quoteMap.get(symbol) || {}
    const perf = analytics?.performance || {}
    const metrics = perf.metrics || {}
    const holdings = analytics?.holdings || {}
    const holdingsRows = Array.isArray(holdings.rows) ? holdings.rows : []
    const mentions = analytics?.narrative_mentions || {}
    const companies = Array.isArray(mentions.companies) ? mentions.companies : []
    const qLower = String(searchText || '').trim().toLowerCase()

    // Collect deduplicated date-level event markers from matched company mentions
    const eventMarkers = []
    const seenEvDates = new Set()
    for (const c of companies) {
      for (const m of (c.matches || [])) {
        const d = String(m.published_at || m.published_date || '').slice(0, 10)
        if (d && !seenEvDates.has(`${d}:${c.name}`)) {
          seenEvDates.add(`${d}:${c.name}`)
          eventMarkers.push({ date: d, label: `${c.name} · ${m.source_title || ''}` })
        }
      }
    }

    const filteredHoldings = holdingsRows.filter((r) => !qLower || `${r.name || ''} ${r.code || ''}`.toLowerCase().includes(qLower))
    const filteredCompanies = companies.filter((c) => !qLower || `${c.name || ''} ${c.code || ''}`.toLowerCase().includes(qLower))

    return h('div', { className: 'nr-split-narrow' },
      // Left watchlist rail (mirrors Screenshot 2)
      h('aside', { className: 'nr-card', style: { overflowY: 'auto' } },
        h('div', { className: 'nr-card-head' },
          h('strong', null, '自选 ETF'),
          h('span', { className: 'nr-badge' }, `${watchlist.length}`),
        ),
        h('div', { className: 'nr-list' },
          ...watchlist.map((w) => {
            const q = quoteMap.get(w.symbol) || {}
            const chg = Number(q.change_pct)
            const cls = Number.isNaN(chg) ? '' : chg > 0 ? 'nr-up' : chg < 0 ? 'nr-down' : ''
            return h('button', {
              key: w.symbol,
              type: 'button',
              className: `nr-row${symbol === w.symbol ? ' is-selected' : ''}`,
              onClick: () => setSymbol(w.symbol),
            },
              h('div', { className: 'nr-row-top' },
                h('span', { className: 'nr-row-title' }, w.name || shortSymbol(w.symbol)),
                h('span', { className: `nr-num ${cls}`, style: { fontSize: '12px', fontWeight: 600 } }, fmtPct(q.change_pct, 2)),
              ),
              h('div', { className: 'nr-row-top nr-quiet nr-num' },
                h('span', null, w.symbol),
                h('span', null, fmtNum(q.last, 3)),
              ),
            )
          }),
        ),
        h('div', { style: { borderTop: '1px solid var(--nr-border)', paddingTop: '9px', marginTop: '4px' } },
          h('div', { className: 'nr-quiet' }, '口径说明：公司名称命中仅反映原文提及，不等同于业务暴露、上下游关系或收益归因。'),
        ),
      ),

      // Main ETF canvas
      h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
        // Compact Screenshot-2 style header with inline KPIs beside price
        h('div', { className: 'nr-etf-header' },
          h('div', { style: { display: 'flex', alignItems: 'baseline', gap: '8px', flexWrap: 'wrap' } },
            h('h2', { className: 'nr-card-title', style: { fontSize: '17px' } }, activeQuote.name || analytics?.basic?.label || symbol),
            h('span', { className: 'nr-quiet nr-num' }, symbol),
            h('strong', {
              className: `nr-num ${Number(activeQuote.change_pct) > 0 ? 'nr-up' : Number(activeQuote.change_pct) < 0 ? 'nr-down' : ''}`,
              style: { fontSize: '19px' },
            }, fmtNum(activeQuote.last, 3)),
            h('span', { className: `nr-num ${Number(activeQuote.change_pct) > 0 ? 'nr-up' : Number(activeQuote.change_pct) < 0 ? 'nr-down' : ''}` },
              fmtPct(activeQuote.change_pct, 2),
            ),
            h('span', { className: 'nr-quiet' }, `观测 ${fmtTime(activeQuote.quote_at)}`),
          ),
          h('div', { className: 'nr-etf-inline-metrics' },
            h('div', { className: 'nr-inline-stat' },
              h('small', null, '区间收益(暂定)'),
              h('strong', { className: Number(metrics.window_return_pct) >= 0 ? 'nr-up' : 'nr-down' }, fmtPct(metrics.window_return_pct, 2)),
            ),
            h('div', { className: 'nr-inline-stat' },
              h('small', null, '最大回撤'),
              h('strong', { className: 'nr-down' }, fmtPct(metrics.max_drawdown_pct, 2)),
            ),
            h('div', { className: 'nr-inline-stat' },
              h('small', null, '样本波动(未年化)'),
              h('strong', null, fmtPct(metrics.sample_volatility_pct, 2)),
            ),
            h('div', { className: 'nr-inline-stat' },
              h('small', null, '观测日'),
              h('strong', null, String((perf.curve || []).length || '—')),
            ),
            h('button', {
              type: 'button',
              className: 'nr-btn',
              onClick: () => onAskCopilot(`请结合已存持仓与原文提及，分析 ${activeQuote.name || symbol} 的当前叙事观察边界。`, { etfSymbol: symbol, etfLabel: `${activeQuote.name || symbol} ${shortSymbol(symbol)}` }),
            }, '✦ 问协同'),
          ),
        ),

        // Sub-tabs + chart toolbar
        h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
          h('div', { className: 'nr-pills' },
            ...[
              { id: 'performance', label: '行情与风险' },
              { id: 'holdings', label: `披露持仓（${holdingsRows.length}）` },
              { id: 'mentions', label: `公司提及（${mentions.summary?.matched_holding_company_count ?? companies.length}）` },
              { id: 'forecast', label: '五日预测实验' },
            ].map((t) =>
              h('button', {
                key: t.id,
                type: 'button',
                className: `nr-pill${subTab === t.id ? ' is-active' : ''}`,
                onClick: () => setSubTab(t.id),
              }, t.label),
            ),
          ),
          subTab === 'performance'
            ? h('div', { className: 'nr-pills' },
                ...[
                  { days: 30, label: '近30日' },
                  { days: 90, label: '近90日' },
                  { days: 180, label: '近180日' },
                  { days: 0, label: '全部' },
                ].map((r) =>
                  h('button', {
                    key: r.days,
                    type: 'button',
                    className: `nr-pill${rangeDays === r.days ? ' is-active' : ''}`,
                    onClick: () => setRangeDays(r.days),
                  }, r.label),
                ),
                h('button', {
                  type: 'button',
                  className: `nr-pill${showEvents ? ' is-active' : ''}`,
                  title: '在走势图上标注原文提及日期，仅作时间先后对照，不代表因果归因',
                  onClick: () => setShowEvents((v) => !v),
                }, `叙事时间点(${eventMarkers.length})`),
              )
            : null,
        ),

        analyticsLoading && subTab !== 'forecast'
          ? h('div', { className: 'nr-empty' }, '正在加载已存 ETF 分析数据…')
          : analyticsError && subTab !== 'forecast'
            ? h('div', { className: 'nr-empty' }, analyticsError)
            : null,

        // Tab 1: Large Interactive Dual Chart
        !analyticsLoading && subTab === 'performance' && analytics
          ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: '8px' } },
              h(DualChart, { curve: perf.curve, symbol, rangeDays, showEvents, eventMarkers }),
              h('div', { className: 'nr-quiet' },
                `文献门控：已通过源文献校验（${analytics.method?.method_id || 'ETF描述性分析口径v1'}） · 黄色圆点为原文发表日时间对照（非因果归因）；年化波动率、加权暴露聚合与收益归因保持禁用。`,
              ),
            )
          : null,

        // Tab 2: Disclosed Holdings
        !analyticsLoading && subTab === 'holdings' && analytics
          ? (holdingsRows.length === 0
              ? h('div', { className: 'nr-empty' }, `持仓报告期未取得（状态：${zhLabel(holdings.status, '缺失')}）。系统不会用其他标的或旧报告期替代。`)
              : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '9px' } },
                  h('div', { className: 'nr-pills' },
                    h('span', { className: 'nr-badge is-green' }, `报告期 ${holdings.report_period_end || '未知'}`),
                    h('span', { className: 'nr-badge' }, `前十合计 ${fmtPct(holdings.top10_weight_pct, 2)}`),
                    h('span', { className: 'nr-badge is-blue' }, `来源：${zhLabel(holdings.source_kind, '已保存披露')}`),
                    h('span', { className: 'nr-badge' }, `项目采集：${fmtTime(holdings.acquired_at)}`),
                  ),
                  h('div', { className: 'nr-table-wrap' },
                    h('table', { className: 'nr-table' },
                      h('thead', null,
                        h('tr', null,
                          h('th', null, '#'),
                          h('th', null, '证券代码'),
                          h('th', null, '公司名称'),
                          h('th', null, '占净值比例'),
                          h('th', null, '原报告页'),
                        ),
                      ),
                      h('tbody', null,
                        ...filteredHoldings.slice(0, 70).map((r, i) =>
                          h('tr', { key: `${r.code}-${i}` },
                            h('td', { className: 'nr-quiet nr-num' }, String(i + 1)),
                            h('td', { className: 'nr-num' }, r.code),
                            h('td', null, h('strong', null, r.name)),
                            h('td', { className: 'nr-num' }, r.weight_pct_nav !== undefined ? `${Number(r.weight_pct_nav).toFixed(2)}%` : '—'),
                            h('td', { className: 'nr-quiet' }, r.pdf_page ? `第 ${r.pdf_page} 页` : '—'),
                          ),
                        ),
                      ),
                    ),
                  ),
                ))
          : null,

        // Tab 3: Company Mentions
        !analyticsLoading && subTab === 'mentions' && analytics
          ? (companies.length === 0
              ? h('div', { className: 'nr-empty' }, '暂未取得持仓公司提及结果（无披露持仓或在已读正文范围内无精确字面命中）。')
              : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '9px' } },
                  h('div', { className: 'nr-pills' },
                    h('span', { className: 'nr-badge is-green' }, `命中公司 ${mentions.summary?.matched_holding_company_count ?? companies.length} 家`),
                    h('span', { className: 'nr-badge' }, `未命中 ${mentions.summary?.unmatched_holding_company_count ?? 0} 家`),
                    h('span', { className: 'nr-badge is-amber' }, '仅精确证券名称字面命中 · 不代表业务暴露或因果效应'),
                  ),
                  h('div', { className: 'nr-list' },
                    ...filteredCompanies.map((c) => {
                      const isExp = expandedCompany === c.company_id
                      const matches = Array.isArray(c.matches) ? c.matches : []
                      return h('div', { key: c.company_id, className: 'nr-row', onClick: () => setExpandedCompany(isExp ? '' : c.company_id) },
                        h('div', { className: 'nr-row-top' },
                          h('span', { className: 'nr-row-title' }, `${c.name}（${c.code}） · 占净值 ${Number(c.holding_weight_pct_nav ?? 0).toFixed(2)}%`),
                          h('span', { className: 'nr-badge is-blue' }, `${matches.length} 条原句 ${isExp ? '▾' : '▸'}`),
                        ),
                        h('div', { className: 'nr-quiet' }, `报告期 ${c.holding_report_period_end || '—'} · 点击展开回读原句与时间口径`),
                        isExp
                          ? h('div', { style: { marginTop: '8px', display: 'flex', flexDirection: 'column', gap: '8px' }, onClick: (e) => e.stopPropagation() },
                              ...matches.map((m, i) =>
                                h('div', { key: i, className: 'nr-card', style: { padding: '10px', background: 'var(--nr-surface)' } },
                                  h('div', { className: 'nr-row-top' },
                                    h('strong', { style: { fontSize: '12px' } }, m.source_title || m.source_id),
                                    h('span', { className: 'nr-badge is-amber' }, m.scope_label || zhLabel(m.match_kind, '候选材料')),
                                  ),
                                  h('div', { className: 'nr-quiet' }, `${m.source_name || '未知来源'} · 发表 ${fmtTime(m.published_at)} · Unicode 字符区间 [${m.match_start}, ${m.match_end})`),
                                  h('div', { className: 'nr-muted', style: { fontSize: '12.5px', lineHeight: 1.6 } }, m.quote),
                                ),
                              ),
                            )
                          : null,
                      )
                    }),
                  ),
                ))
          : null,

        // Tab 4: 5-Day Forecast Experiment
        subTab === 'forecast'
          ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
              h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
                h('div', { style: { display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' } },
                  h('select', {
                    className: 'nr-select',
                    value: snapId,
                    onChange: (e) => setSnapId(e.target.value),
                    style: { maxWidth: '280px' },
                  },
                    ...snapshots.map((s) => h('option', { key: s.id, value: s.id }, `${s.title || s.asset}（${s.start}..${s.end}）`)),
                  ),
                  h('select', {
                    className: 'nr-select',
                    value: topicId,
                    onChange: (e) => setTopicId(e.target.value),
                  },
                    ...(snapTopics.length ? snapTopics : [{ id: 'ai-work', title: 'AI 工作替代' }, { id: 'ai-server-memory', title: 'AI 服务器与存储供需' }]).map((t) => {
                      const tid = typeof t === 'object' ? t.id : t
                      const tlabel = typeof t === 'object' ? (t.title || t.id) : t
                      return h('option', { key: tid, value: tid }, tlabel)
                    }),
                  ),
                ),
                h('span', { className: 'nr-badge is-amber' }, '目标：相对沪深 300（000300）五日收益差（百分点）'),
              ),
              replayLoading
                ? h('div', { className: 'nr-empty' }, '正在按冻结口径复算历史回放…')
                : replayError
                  ? h('div', { className: 'nr-empty' }, replayError)
                  : replay
                    ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
                        h('div', { className: 'nr-quiet' },
                          `主题定义：${replay.definition || '—'} · 冻结规则：归组日 D 后一交易日 21:00 北京时间冻结，D+2 开盘入场持有 5 个交易日。`,
                        ),
                        h('div', { className: 'nr-table-wrap' },
                          h('table', { className: 'nr-table' },
                            h('thead', null,
                              h('tr', null,
                                h('th', null, '比较方法'),
                                h('th', null, '有效评分数'),
                                h('th', null, '平均绝对误差 MAE'),
                                h('th', null, '均方根误差 RMSE'),
                                h('th', null, '方向命中'),
                              ),
                            ),
                            h('tbody', null,
                              ...Object.entries(replay.metrics || {}).map(([key, m]) =>
                                h('tr', { key },
                                  h('td', null, h('strong', null, replay.model_labels?.[key] || key)),
                                  h('td', { className: 'nr-num' }, String(m?.count ?? m?.n ?? '—')),
                                  h('td', { className: 'nr-num' }, m?.mae !== null && m?.mae !== undefined ? `${Number(m.mae).toFixed(3)} pp` : '—'),
                                  h('td', { className: 'nr-num' }, m?.rmse !== null && m?.rmse !== undefined ? `${Number(m.rmse).toFixed(3)} pp` : '—'),
                                  h('td', { className: 'nr-num' }, m?.direction_hits !== null && m?.direction_hits !== undefined ? `${m.direction_hits}/${m.direction_total ?? m.count ?? '—'}` : '不适用'),
                                ),
                              ),
                            ),
                          ),
                        ),
                        h('div', { className: 'nr-table-wrap' },
                          h('table', { className: 'nr-table' },
                            h('thead', null,
                              h('tr', null,
                                h('th', null, '归组日 D'),
                                h('th', null, '21:00 冻结截点'),
                                h('th', null, '持有窗口'),
                                h('th', null, '样本 T / N'),
                                h('th', null, '实际收益差'),
                                h('th', null, '状态（点击核查）'),
                              ),
                            ),
                            h('tbody', null,
                              ...(Array.isArray(replay.rows) ? replay.rows : []).slice(-20).reverse().map((row) =>
                                h('tr', {
                                  key: row.day,
                                  style: { cursor: 'pointer' },
                                  onClick: () => void inspectDateRow(row),
                                },
                                  h('td', { className: 'nr-num' }, row.day),
                                  h('td', { className: 'nr-quiet nr-num' }, fmtTime(row.freeze)),
                                  h('td', { className: 'nr-quiet nr-num' }, `${row.entry || '—'} → ${row.exit || '—'}`),
                                  h('td', { className: 'nr-num' }, row.sample ? `${row.sample.T ?? '—'} / ${row.sample.N ?? '—'}` : '—'),
                                  h('td', { className: 'nr-num' }, fmtPp(row.actual)),
                                  h('td', null,
                                    h('span', { className: `nr-badge ${row.state === 'scored' ? 'is-green' : row.state === 'missing_sample' ? 'is-amber' : ''}` }, zhLabel(row.state, '已记录')),
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ),
                      )
                    : null,
            )
          : null,
      ),

      // Structured Chinese Date Inspection Modal (no raw JSON dump!)
      inspectedDay
        ? h('div', { className: 'nr-modal-backdrop', onClick: () => setInspectedDay(null) },
            h('div', { className: 'nr-modal', onClick: (e) => e.stopPropagation() },
              h('div', { className: 'nr-card-head' },
                h('h3', { className: 'nr-card-title' }, `归组日 ${inspectedDay} · 口径与冻结状态核查`),
                h('button', { type: 'button', className: 'nr-btn', onClick: () => setInspectedDay(null) }, '关闭'),
              ),
              dayInspectLoading
                ? h('div', { className: 'nr-empty' }, '正在核查该日样本、覆盖回执与 21:00 冻结时点…')
                : dayInspectData?.error
                  ? h('div', { className: 'nr-empty' }, dayInspectData.error)
                  : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
                      h('div', { className: 'nr-pills' },
                        h('span', { className: 'nr-badge is-blue' }, `模式：${zhLabel(dayInspectData?.mode, '历史回放')}`),
                        h('span', { className: `nr-badge ${dayInspectData?.can_freeze_prospective ? 'is-green' : 'is-amber'}` },
                          dayInspectData?.can_freeze_prospective ? '满足前瞻冻结条件' : '当前不可作为前瞻冻结（仅历史回放/回补）',
                        ),
                        h('span', { className: 'nr-badge' }, `价格口径：${zhLabel(dayInspectData?.price_basis, '不复权')}`),
                      ),
                      h('div', { className: 'nr-kv-grid' },
                        h('div', { className: 'nr-kv' }, h('small', null, '冻结截点（北京时间）'), h('strong', { className: 'nr-num' }, fmtTime(dayInspectData?.freeze_at))),
                        h('div', { className: 'nr-kv' }, h('small', null, '入场开盘 → 第五日收盘'), h('strong', { className: 'nr-num' }, `${dayInspectData?.entry || '—'} → ${dayInspectData?.exit || '—'}`)),
                        h('div', { className: 'nr-kv' }, h('small', null, '前瞻入池 / 覆盖回执'), h('strong', null, `${dayInspectData?.prospective_admitted ?? 0} 篇 · ${dayInspectData?.prospective_coverage ? '有冻结前回执' : '缺冻结前回执'}`)),
                        h('div', { className: 'nr-kv' }, h('small', null, '已入池 / 迟到回补样本'), h('strong', { className: 'nr-num' }, `${dayInspectData?.sample_counts?.included ?? 0} / ${dayInspectData?.sample_counts?.late ?? 0}`)),
                      ),
                      Array.isArray(dayInspectData?.prospective_gaps) && dayInspectData.prospective_gaps.length > 0
                        ? h('div', { className: 'nr-card', style: { background: 'var(--nr-surface-2)' } },
                            h('strong', { style: { fontSize: '12px' } }, '前瞻纳入缺口说明'),
                            ...dayInspectData.prospective_gaps.map((g, i) => {
                              const line = typeof g === 'string'
                                ? g
                                : `${g?.title || g?.topic_id || '该主题'}：${Array.isArray(g?.reasons) ? g.reasons.join('；') : (g?.reason || '未满足冻结前纳入条件')}`
                              return h('div', { key: i, className: 'nr-quiet' }, `• ${line}`)
                            }),
                          )
                        : null,
                      Array.isArray(dayInspectData?.outcome_missing) && dayInspectData.outcome_missing.length > 0
                        ? h('div', { className: 'nr-quiet' },
                            `待补齐收盘/基准行情字段：${dayInspectData.outcome_missing.map((m) => (typeof m === 'string' ? m : [m?.day, m?.symbol, m?.field || m?.label].filter(Boolean).join(' '))).join('、')}`,
                          )
                        : null,
                      h('div', { className: 'nr-quiet' }, '口径红线：冻结后迟到的正文与复核只进入历史回补，绝不改写已冻结前瞻记录；定向搜索返回为空不等于当日没有相关报道。'),
                    ),
            ),
          )
        : null,
    )
  }
}
