import { apiPost, fmtTime } from '../api.js'

export function SettingsView(React, props) {
  const h = React.createElement
  const { useState } = React
  const {
    hostStatus,
    subscriptions,
    etfState,
    sectorSettings,
    trackingList,
    knowledgeState,
    onRefreshAll,
  } = props

  const [restarting, setRestarting] = useState(false)
  const [restartMsg, setRestartMsg] = useState('')

  async function handleRestartBackend() {
    if (restarting) return
    setRestarting(true)
    setRestartMsg('')
    try {
      const res = await apiPost('/_host/restart', {}, { timeoutMs: 25000 })
      setRestartMsg(`本地后端已重新就绪（端口 127.0.0.1:${res?.host?.port ?? '—'}）。`)
      await onRefreshAll?.()
    } catch (err) {
      setRestartMsg(`重启失败：${err?.message || '未知错误'}`)
    } finally {
      setRestarting(false)
    }
  }

  const subSources = Array.isArray(subscriptions?.sources) ? subscriptions.sources : []
  const watchlist = Array.isArray(etfState?.watchlist) ? etfState.watchlist : []
  const activeSettings = sectorSettings?.settings || {}
  const activeList = Array.isArray(activeSettings.source_lists) ? activeSettings.source_lists[0] : null
  const allSources = Array.isArray(activeList?.sources) ? activeList.sources : []
  const enabledNewsSources = allSources.filter((s) => s.enabled)
  const queries = Array.isArray(activeSettings.queries) ? activeSettings.queries : []
  const trackingItems = Array.isArray(trackingList?.items) ? trackingList.items : []

  return h('div', { className: 'nr-grid-2' },
    // Host managed backend status card
    h('section', { className: 'nr-card' },
      h('div', { className: 'nr-card-head' },
        h('h2', { className: 'nr-card-title' }, 'DeepSeek Harness 插件托管后端'),
        h('span', { className: `nr-badge ${hostStatus?.ready ? 'is-green' : 'is-amber'}` }, hostStatus?.ready ? '已连接' : '检查中'),
      ),
      h('div', { className: 'nr-list', style: { fontSize: '12.5px' } },
        h('div', null, `托管模式：${hostStatus?.managed ? '由插件自动拉起本地 radar_server.py（关闭时自动回收）' : '连接指定本地端口'}`),
        h('div', { className: 'nr-num' }, `本地端口：127.0.0.1:${hostStatus?.port ?? '未分配'}`),
        h('div', { className: 'nr-quiet' }, `项目目录：${hostStatus?.projectRoot || '—'}`),
        h('div', { className: 'nr-quiet' }, `启动时间：${fmtTime(hostStatus?.startedAt)}`),
        hostStatus?.lastError ? h('div', { className: 'nr-up' }, `最近错误：${hostStatus.lastError}`) : null,
      ),
      h('div', { style: { display: 'flex', gap: '8px', alignItems: 'center' } },
        h('button', { type: 'button', className: 'nr-btn is-primary', disabled: restarting, onClick: () => void handleRestartBackend() },
          restarting ? '正在重启…' : '重启托管后端',
        ),
        h('button', { type: 'button', className: 'nr-btn', onClick: onRefreshAll }, '重新读取全部数据'),
      ),
      restartMsg ? h('div', { className: 'nr-quiet' }, restartMsg) : null,
    ),

    // Subscriptions & ETF Watchlist summary
    h('section', { className: 'nr-card' },
      h('div', { className: 'nr-card-head' },
        h('h2', { className: 'nr-card-title' }, '订阅信源与 ETF 自选规则'),
        h('span', { className: 'nr-badge' }, `规则 v${etfState?.rules?.version ?? '—'}`),
      ),
      h('div', { className: 'nr-quiet' },
        `异动阈值：日涨跌 ${etfState?.rules?.day_change_pct ?? '—'}% · 分钟变动 ${etfState?.rules?.minute_change_pct ?? '—'}% · 仅页面可见监测，不建后台 cron`,
      ),
      h('div', { className: 'nr-list' },
        ...watchlist.map((w) =>
          h('div', { key: w.symbol, className: 'nr-row-top', style: { fontSize: '12.5px' } },
            h('span', null, `${w.name}（${w.symbol}）`),
            h('span', { className: 'nr-badge is-green' }, w.exchange || '自选'),
          ),
        ),
      ),
      h('div', { style: { borderTop: '1px solid var(--nr-border)', paddingTop: '8px' } },
        h('strong', { style: { fontSize: '12px' } }, `已配置订阅信源（${subSources.length}）`),
        ...subSources.map((s) =>
          h('div', { key: s.source_id, className: 'nr-row-top', style: { fontSize: '12px', marginTop: '4px' } },
            h('span', null, `${s.name} · 简报:${s.use_brief ? '开' : '关'} · 叙事:${s.use_narrative ? '开' : '关'}`),
            h('span', { className: `nr-badge ${s.active ? 'is-green' : ''}` }, s.active ? '启用' : '停用'),
          ),
        ),
      ),
    ),

    // Accurate News Sources & Bilingual Queries from /api/sector-news/settings
    h('section', { className: 'nr-card' },
      h('div', { className: 'nr-card-head' },
        h('h2', { className: 'nr-card-title' }, '日报采集源与双语检索词'),
        h('span', { className: 'nr-badge is-blue' }, `${enabledNewsSources.length} / ${allSources.length} 已启用 · ${queries.length} 条检索词`),
      ),
      h('div', { className: 'nr-quiet' },
        `当前清单：${activeList?.name || '默认清单'}（v${activeList?.revision ?? '—'}）· 日报、订阅与公开来源通过共享资料库复用，未获显式操作不触发外部采集。`,
      ),
      h('div', { className: 'nr-pills' },
        ...enabledNewsSources.slice(0, 14).map((s) =>
          h('span', { key: s.id || s.domain || s.label, className: 'nr-badge' }, s.label || s.domain),
        ),
        enabledNewsSources.length > 14 ? h('span', { className: 'nr-quiet' }, `等共 ${enabledNewsSources.length} 个已启用来源`) : null,
      ),
      queries.length > 0
        ? h('div', { style: { borderTop: '1px solid var(--nr-border)', paddingTop: '7px' } },
            h('div', { className: 'nr-quiet', style: { marginBottom: '4px' } }, `已准备双语检索词（前 8 条预览）：`),
            h('div', { className: 'nr-pills' },
              ...queries.slice(0, 8).map((qItem, i) =>
                h('span', { key: i, className: 'nr-badge is-green' }, typeof qItem === 'string' ? qItem : (qItem.query || qItem.text || qItem.label || '')),
              ),
            ),
          )
        : null,
    ),

    // Tracking & Knowledge permissions summary
    h('section', { className: 'nr-card' },
      h('div', { className: 'nr-card-head' },
        h('h2', { className: 'nr-card-title' }, '叙事观察定义与知识库授权'),
        h('span', { className: 'nr-badge is-green' }, `知识库 v${knowledgeState?.revision ?? '—'}`),
      ),
      h('div', { className: 'nr-quiet' },
        `已建档叙事 ${trackingItems.length} 条；个人知识库 ${knowledgeState?.count ?? 0} 份在库，${knowledgeState?.agent_enabled_count ?? 0} 份允许 DeepSeek 协同检索，其余严格排除。`,
      ),
      h('div', { className: 'nr-quiet' }, '提示：两端工作台（DeepSeek Harness 插件与独立浏览器工作台）实时共享同一份本地私有数据库与权限规则。'),
    ),
  )
}
