import { apiGet, apiPost, shortSymbol } from './api.js'
import { ensureStylesInjected } from './styles.js'
import { TopBar } from './components/TopBar.js'
import { CopilotPanel } from './components/CopilotPanel.js'
import { HomeView } from './views/HomeView.js'
import { createDiscoveryView } from './views/DiscoveryView.js'
import { TrackingView } from './views/TrackingView.js'
import { createEtfView } from './views/EtfView.js'
import { KnowledgeView } from './views/KnowledgeView.js'
import { SettingsView } from './views/SettingsView.js'

export function createWorkbenchComponent(React) {
  const h = React.createElement
  const { useState, useEffect, useCallback } = React

  const TopBarComp = function NarrativeRadarTopBar(p) { return TopBar(React, p) }
  const CopilotComp = function NarrativeRadarCopilot(p) { return CopilotPanel(React, p) }
  const HomeComp = function NarrativeRadarHome(p) { return HomeView(React, p) }
  const DiscoveryComp = createDiscoveryView(React)
  const TrackingComp = function NarrativeRadarTracking(p) { return TrackingView(React, p) }
  const EtfComp = createEtfView(React)
  const KnowledgeComp = function NarrativeRadarKnowledge(p) { return KnowledgeView(React, p) }
  const SettingsComp = function NarrativeRadarSettings(p) { return SettingsView(React, p) }

  return function NarrativeRadarWorkbench(props) {
    const openMainSession = props?.openMainSession

    const [activeTab, setActiveTab] = useState('overview')
    const [searchText, setSearchText] = useState('')
    const [copilotOpen, setCopilotOpen] = useState(true)
    const [copilotDraft, setCopilotDraft] = useState('')
    const [dismissedCtx, setDismissedCtx] = useState({})

    const [hostStatus, setHostStatus] = useState(null)
    const [loadError, setLoadError] = useState('')
    const [loading, setLoading] = useState(true)
    const [reconnecting, setReconnecting] = useState(false)

    const [etfState, setEtfState] = useState(null)
    const [headlines, setHeadlines] = useState(null)
    const [trackingList, setTrackingList] = useState(null)
    const [subscriptions, setSubscriptions] = useState(null)
    const [sectorCatalogue, setSectorCatalogue] = useState(null)
    const [sectorSettings, setSectorSettings] = useState(null)
    const [notesList, setNotesList] = useState(null)
    const [forecastList, setForecastList] = useState(null)
    const [forecastLatest, setForecastLatest] = useState(null)
    const [knowledgeList, setKnowledgeList] = useState(null)
    const [knowledgeState, setKnowledgeState] = useState(null)
    const [opencliStatus, setOpencliStatus] = useState(undefined)

    const [activeWatchId, setActiveWatchId] = useState('')
    const [activeEtfSymbol, setActiveEtfSymbol] = useState('')
    const [activeEtfSubTab, setActiveEtfSubTab] = useState('performance')
    const [activeForecastParams, setActiveForecastParams] = useState(null)
    const [discoveryJumpTarget, setDiscoveryJumpTarget] = useState(null)

    const [copilotCtx, setCopilotCtx] = useState({
      page: 'overview',
      etfSymbol: '',
      etfLabel: '',
      watchId: '',
      watchTitle: '',
      articleTitle: '',
      excerpt: '',
      forecastDay: '',
      selection: null,
      readingSelection: null,
    })

    useEffect(() => {
      ensureStylesInjected()
    }, [])

    useEffect(() => {
      setCopilotCtx((prev) => ({ ...prev, page: activeTab }))
    }, [activeTab])

    const mergeContext = useCallback((patch) => {
      if (!patch || typeof patch !== 'object') return
      setCopilotCtx((prev) => ({ ...prev, ...patch }))
    }, [])

    const loadKnowledge = useCallback(async () => {
      const [kl, ks] = await Promise.allSettled([
        apiGet('/api/knowledge/list'),
        apiGet('/api/knowledge/state'),
      ])
      if (kl.status === 'fulfilled') setKnowledgeList(kl.value)
      if (ks.status === 'fulfilled') setKnowledgeState(ks.value)
    }, [])

    const loadNotes = useCallback(async () => {
      try {
        const res = await apiGet('/api/notes/list')
        setNotesList(res)
      } catch { /* ignore */ }
    }, [])

    const loadTracking = useCallback(async () => {
      try {
        const res = await apiGet('/api/tracking/list')
        setTrackingList(res)
      } catch { /* ignore */ }
    }, [])

    const loadCatalogue = useCallback(async () => {
      try {
        const res = await apiGet('/api/sector-news/catalogue')
        setSectorCatalogue(res)
      } catch { /* ignore */ }
    }, [])

    const loadSectorSettings = useCallback(async () => {
      try {
        const res = await apiGet('/api/sector-news/settings?sector_id=semiconductor')
        setSectorSettings(res)
      } catch { /* ignore */ }
    }, [])

    const loadAll = useCallback(async () => {
      setLoading(true)
      setLoadError('')
      try {
        const hs = await apiGet('/_host/status', { timeoutMs: 8000 })
        setHostStatus(hs?.host || null)
      } catch (err) {
        setLoadError(err?.message || '无法连接叙事雷达本地插件代理')
      }

      const settled = await Promise.allSettled([
        apiGet('/api/etf/state', { timeoutMs: 35000 }),
        apiPost('/api/headlines/list', {}, { timeoutMs: 35000 }),
        apiGet('/api/tracking/list', { timeoutMs: 35000 }),
        apiGet('/api/subscriptions', { timeoutMs: 35000 }),
        apiGet('/api/sector-news/catalogue', { timeoutMs: 35000 }),
        apiPost('/api/etf/forecast-replay/list', {}, { timeoutMs: 35000 }),
        apiPost('/api/etf/forecast-replay/latest', {}, { timeoutMs: 35000 }),
        apiGet('/api/knowledge/list', { timeoutMs: 35000 }),
        apiGet('/api/knowledge/state', { timeoutMs: 35000 }),
        apiGet('/api/notes/list', { timeoutMs: 35000 }),
        apiGet('/api/sector-news/settings?sector_id=semiconductor', { timeoutMs: 35000 }),
        apiGet('/api/opencli/status', { timeoutMs: 10000 }),
      ])

      const setters = [
        setEtfState,
        setHeadlines,
        setTrackingList,
        setSubscriptions,
        setSectorCatalogue,
        setForecastList,
        setForecastLatest,
        setKnowledgeList,
        setKnowledgeState,
        setNotesList,
        setSectorSettings,
        setOpencliStatus,
      ]
      let anySuccess = false
      const errors = []
      settled.forEach((res, i) => {
        if (res.status === 'fulfilled') {
          setters[i](res.value)
          anySuccess = true
        } else if (res.reason?.message) {
          errors.push(res.reason.message)
        }
      })

      if (settled[0].status === 'fulfilled') {
        const firstQuote = settled[0].value?.quotes?.[0]
        if (firstQuote) {
          setCopilotCtx((prev) => prev.etfSymbol ? prev : ({
            ...prev,
            etfSymbol: firstQuote.symbol,
            etfLabel: `${firstQuote.name || shortSymbol(firstQuote.symbol)} ${shortSymbol(firstQuote.symbol)}`,
          }))
        }
      }

      apiGet('/_host/status', { timeoutMs: 5000 }).then((hs) => {
        if (hs?.host) setHostStatus(hs.host)
      }).catch(() => {})

      if (!anySuccess && errors.length > 0) {
        setLoadError(errors[0])
      }
      setLoading(false)
    }, [])

    useEffect(() => {
      void loadAll()
    }, [loadAll])

    const handleRetryConnection = useCallback(async () => {
      if (reconnecting) return
      setReconnecting(true)
      setLoadError('')
      try {
        let ready = Boolean(hostStatus?.ready)
        try {
          const hs = await apiGet('/_host/status', { timeoutMs: 5000 })
          if (hs?.host) {
            setHostStatus(hs.host)
            ready = Boolean(hs.host.ready)
          }
        } catch {
          ready = false
        }
        if (!ready) {
          const res = await apiPost('/_host/restart', {}, { timeoutMs: 35000 })
          if (res?.host) setHostStatus(res.host)
        }
      } catch (err) {
        setLoadError(err?.message || '重启本地后端失败')
        setReconnecting(false)
        return
      }
      try {
        await loadAll()
      } finally {
        setReconnecting(false)
      }
    }, [reconnecting, hostStatus, loadAll])

    function handleAskCopilot(prefillText, ctxPatch) {
      if (ctxPatch) mergeContext(ctxPatch)
      setCopilotOpen(true)
      setCopilotDraft(prefillText || '')
    }

    function handleOpenEtf(symbol, subTab = 'performance') {
      if (symbol) setActiveEtfSymbol(symbol)
      setActiveEtfSubTab(subTab)
      setActiveTab('etfs')
    }

    function handleOpenForecast(params) {
      if (params) setActiveForecastParams(params)
      setActiveEtfSubTab('forecast')
      setActiveTab('etfs')
    }

    function handleOpenTracking(watchId) {
      if (watchId) setActiveWatchId(watchId)
      setActiveTab('tracking')
    }

    function handleOpenDiscovery(target) {
      if (target?.title) mergeContext({ articleTitle: target.title })
      if (target?.kind === 'subscription') {
        setDiscoveryJumpTarget({ mode: 'sources' })
      } else if (target?.run_id || target?.document_id || target?.quote) {
        setDiscoveryJumpTarget({ mode: 'etf-news', run_id: target.run_id, document_id: target.document_id, quote: target.quote })
      }
      setActiveTab('discovery')
    }

    function handleJumpGlobalHit(hit) {
      setSearchText('')
      if (hit.kind === 'etf') handleOpenEtf(hit.id, 'performance')
      else if (hit.kind === 'tracking') handleOpenTracking(hit.id)
      else if (hit.kind === 'knowledge') setActiveTab('knowledge')
      else if (hit.kind === 'headline') {
        if (hit.payload?.kind === 'narrative') handleOpenTracking(hit.id)
        else handleOpenDiscovery({ kind: hit.payload?.kind, id: hit.id, title: hit.payload?.title })
      }
    }

    function handleJumpCitation(citation) {
      if (!citation) {
        setActiveTab('discovery')
        return
      }
      if (citation.watch_id) {
        handleOpenTracking(citation.watch_id)
        return
      }
      handleOpenDiscovery({
        run_id: citation.run_id,
        document_id: citation.document_id || citation.doc_id,
        quote: citation.quote || citation.excerpt || '',
        title: citation.title,
      })
    }

    async function handleAfterCopilotWrite(kind) {
      if (kind === 'save_knowledge') await loadKnowledge()
      else if (kind === 'save_note') await loadNotes()
    }

    const quotes = Array.isArray(etfState?.quotes) ? etfState.quotes : []
    const searchIndex = {
      etfs: Array.isArray(etfState?.watchlist) ? etfState.watchlist : [],
      narratives: Array.isArray(trackingList?.items) ? trackingList.items : [],
      knowledge: Array.isArray(knowledgeList?.items) ? knowledgeList.items : [],
      headlines: Array.isArray(headlines?.items) ? headlines.items : [],
    }

    return h('div', { className: 'nr-shell', 'data-workbench': 'narrative-radar' },
      h(TopBarComp, {
        activeTab,
        onSelectTab: setActiveTab,
        searchText,
        onSearchChange: setSearchText,
        searchIndex,
        onJumpGlobalHit: handleJumpGlobalHit,
        quotes,
        onSelectEtfSymbol: (sym) => handleOpenEtf(sym, 'performance'),
        copilotOpen,
        onToggleCopilot: () => setCopilotOpen((v) => !v),
        hostReady: Boolean(hostStatus?.ready || quotes.length > 0),
      }),

      h('div', { className: 'nr-body' },
        h('main', { className: 'nr-main' },
          loadError
            ? h('div', { className: 'nr-banner', style: { borderColor: 'var(--nr-up)' } },
                h('span', { className: 'nr-badge is-red' }, '后端连接异常'),
                h('div', { style: { flex: 1 } }, loadError),
                h('button', { type: 'button', className: 'nr-btn is-primary', disabled: reconnecting, onClick: () => void handleRetryConnection() },
                  reconnecting ? '正在重连…' : '重试连接',
                ),
              )
            : null,
          loading && !etfState && !headlines && !trackingList
            ? h('div', { className: 'nr-empty' }, '正在启动并连接本地叙事雷达后端（首次启动约需 1–3 秒）…')
            : activeTab === 'overview'
              ? h(HomeComp, {
                  data: { headlines, tracking: trackingList, etfState, forecastLatest, subscriptions, knowledgeState, notesList },
                  searchText,
                  onOpenTracking: handleOpenTracking,
                  onOpenDiscovery: handleOpenDiscovery,
                  onOpenEtf: (sym) => handleOpenEtf(sym, 'performance'),
                  onOpenForecast: handleOpenForecast,
                  onAskCopilot: handleAskCopilot,
                  onRefresh: () => void loadAll(),
                })
              : activeTab === 'discovery'
                ? h(DiscoveryComp, {
                    sectorCatalogue,
                    subscriptions,
                    notesList,
                    trackingList,
                    searchText,
                    jumpTarget: discoveryJumpTarget,
                    onClearJumpTarget: () => setDiscoveryJumpTarget(null),
                    onContextChange: mergeContext,
                    onAskCopilot: handleAskCopilot,
                    onReloadNotes: loadNotes,
                    onReloadTracking: loadTracking,
                    onReloadKnowledge: loadKnowledge,
                    onReloadCatalogue: loadCatalogue,
                    onReloadSettings: loadSectorSettings,
                    onOpenTracking: handleOpenTracking,
                  })
                : activeTab === 'tracking'
                  ? h(TrackingComp, {
                      trackingList,
                      initialWatchId: activeWatchId,
                      searchText,
                      onContextChange: mergeContext,
                      onAskCopilot: handleAskCopilot,
                      onOpenEtf: (sym) => handleOpenEtf(sym, 'mentions'),
                    })
                  : activeTab === 'etfs'
                    ? h(EtfComp, {
                        etfState,
                        forecastList,
                        initialSymbol: activeEtfSymbol,
                        initialSubTab: activeEtfSubTab,
                        initialForecastParams: activeForecastParams,
                        searchText,
                        onContextChange: mergeContext,
                        onAskCopilot: handleAskCopilot,
                      })
                    : activeTab === 'knowledge'
                      ? h(KnowledgeComp, {
                          knowledgeList,
                          knowledgeState,
                          searchText,
                          onReloadKnowledge: loadKnowledge,
                          onContextChange: mergeContext,
                          onAskCopilot: handleAskCopilot,
                        })
                      : h(SettingsComp, {
                          hostStatus,
                          subscriptions,
                          etfState,
                          sectorSettings,
                          trackingList,
                          knowledgeState,
                          opencliStatus,
                          onRefreshAll: () => void loadAll(),
                        }),
        ),

        copilotOpen
          ? h(CopilotComp, {
              context: copilotCtx,
              dismissedKeys: dismissedCtx,
              onDismissContextKey: (k) => setDismissedCtx((prev) => ({ ...prev, [k]: true })),
              onRestoreContextKeys: () => setDismissedCtx({}),
              draft: copilotDraft,
              onDraftChange: setCopilotDraft,
              onClose: () => setCopilotOpen(false),
              openMainSession,
              onJumpCitation: handleJumpCitation,
              onAfterWrite: handleAfterCopilotWrite,
            })
          : null,
      ),
    )
  }
}
