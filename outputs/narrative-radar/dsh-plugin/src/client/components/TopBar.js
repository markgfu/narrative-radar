import { fmtNum, fmtPct, shortSymbol, truncate } from '../api.js'

export const NAV_TABS = [
  { id: 'overview', label: '今日首页' },
  { id: 'discovery', label: '叙事发现' },
  { id: 'tracking', label: '叙事跟踪' },
  { id: 'etfs', label: '我的ETF' },
  { id: 'knowledge', label: '知识库' },
  { id: 'settings', label: '设置' },
]

export function TopBar(React, props) {
  const h = React.createElement
  const { useState } = React
  const {
    activeTab,
    onSelectTab,
    searchText,
    onSearchChange,
    searchIndex,
    onJumpGlobalHit,
    quotes,
    onSelectEtfSymbol,
    copilotOpen,
    onToggleCopilot,
    hostReady,
  } = props

  const [focused, setFocused] = useState(false)
  const q = String(searchText || '').trim().toLowerCase()

  const groupedHits = []
  if (focused && q.length >= 1 && searchIndex) {
    const etfHits = (searchIndex.etfs || []).filter((x) => `${x.symbol} ${x.name}`.toLowerCase().includes(q)).slice(0, 4)
    if (etfHits.length) groupedHits.push({ group: '自选 ETF', items: etfHits.map((x) => ({ kind: 'etf', id: x.symbol, label: `${x.name} (${x.symbol})`, badge: 'ETF', payload: x })) })

    const watchHits = (searchIndex.narratives || []).filter((x) => `${x.title} ${x.proposition || ''}`.toLowerCase().includes(q)).slice(0, 4)
    if (watchHits.length) groupedHits.push({ group: '在跟踪叙事', items: watchHits.map((x) => ({ kind: 'tracking', id: x.id, label: truncate(x.title, 34), badge: `v${x.revision ?? 1}`, payload: x })) })

    const kbHits = (searchIndex.knowledge || []).filter((x) => `${x.title} ${(x.tags || []).join(' ')}`.toLowerCase().includes(q)).slice(0, 4)
    if (kbHits.length) groupedHits.push({ group: '知识库收藏', items: kbHits.map((x) => ({ kind: 'knowledge', id: x.id, label: truncate(x.title, 34), badge: x.use_agent ? '可检索' : '仅自读', payload: x })) })

    const hlHits = (searchIndex.headlines || []).filter((x) => `${x.title} ${x.source_name || ''}`.toLowerCase().includes(q)).slice(0, 4)
    if (hlHits.length) groupedHits.push({ group: '叙事动态与订阅', items: hlHits.map((x) => ({ kind: 'headline', id: x.id, label: truncate(x.title, 34), badge: x.source_name ? truncate(x.source_name, 10) : '动态', payload: x })) })
  }

  return h('header', { className: 'nr-topbar', role: 'banner' },
    h('div', { className: 'nr-topbar-left' },
      h('div', { className: 'nr-brand', title: hostReady ? '本地叙事雷达后端已连接' : '正在连接本地后端' },
        h('span', { className: 'nr-brand-dot', style: hostReady ? undefined : { background: '#f59e0b' } }),
        h('span', null, '叙事雷达'),
      ),
      ...NAV_TABS.map((tab) =>
        h('button', {
          key: tab.id,
          type: 'button',
          className: `nr-nav-btn${activeTab === tab.id ? ' is-active' : ''}`,
          'aria-current': activeTab === tab.id ? 'page' : undefined,
          onClick: () => onSelectTab(tab.id),
        }, tab.label),
      ),
    ),
    h('div', { className: 'nr-topbar-right' },
      h('div', { className: 'nr-search-wrap' },
        h('input', {
          type: 'search',
          className: 'nr-search-box',
          placeholder: '全局快搜：标的 / 叙事 / 知识库…',
          value: searchText,
          onFocus: () => setFocused(true),
          onBlur: () => setTimeout(() => setFocused(false), 180),
          onChange: (e) => onSearchChange(e.target.value),
          'aria-label': '全局快搜跳转',
        }),
        focused && q.length >= 1
          ? h('div', { className: 'nr-search-dropdown', role: 'listbox', 'aria-label': '全局搜索结果' },
              groupedHits.length === 0
                ? h('div', { className: 'nr-quiet', style: { padding: '8px' } }, `未找到匹配「${searchText}」的本地资料（仅检索当前页与本机已存索引）。`)
                : groupedHits.map((g) =>
                    h('div', { key: g.group },
                      h('div', { className: 'nr-search-group-title' }, g.group),
                      ...g.items.map((item) =>
                        h('button', {
                          key: `${item.kind}-${item.id}`,
                          type: 'button',
                          className: 'nr-search-hit',
                          onMouseDown: (e) => {
                            e.preventDefault()
                            setFocused(false)
                            onJumpGlobalHit?.(item)
                          },
                        },
                          h('span', null, item.label),
                          h('span', { className: 'nr-badge' }, item.badge),
                        ),
                      ),
                    ),
                  ),
            )
          : null,
      ),
      Array.isArray(quotes) && quotes.length > 0
        ? h('div', { className: 'nr-ticker-strip', 'aria-label': '自选 ETF 摘要' },
            ...quotes.slice(0, 2).map((qItem) => {
              const chg = Number(qItem.change_pct)
              const cls = Number.isNaN(chg) ? '' : chg > 0 ? 'nr-up' : chg < 0 ? 'nr-down' : ''
              return h('button', {
                key: qItem.symbol,
                type: 'button',
                className: 'nr-ticker-item',
                title: `${qItem.name || qItem.symbol} · 观测时点 ${qItem.quote_at || '未知'}`,
                onClick: () => onSelectEtfSymbol(qItem.symbol),
              },
                h('span', null, shortSymbol(qItem.symbol)),
                h('span', { className: 'nr-num' }, fmtNum(qItem.last, 3)),
                h('span', { className: `nr-num ${cls}` }, fmtPct(qItem.change_pct, 2)),
              )
            }),
          )
        : null,
      h('button', {
        type: 'button',
        className: `nr-copilot-toggle${copilotOpen ? ' is-open' : ''}`,
        'aria-pressed': copilotOpen,
        onClick: onToggleCopilot,
      }, '✦ DeepSeek'),
    ),
  )
}
