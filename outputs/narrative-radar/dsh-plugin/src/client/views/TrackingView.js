import { apiPost, fmtTime, truncate, zhLabel } from '../api.js'
import { NarrativeNetworkPanel } from '../components/NarrativeNetworkPanel.js'

export function TrackingView(React, props) {
  const h = React.createElement
  const { useState, useEffect, useMemo } = React
  const NetworkComp = useMemo(() => function NarrativeRadarNetwork(p) { return NarrativeNetworkPanel(React, p) }, [])
  const {
    trackingList,
    initialWatchId,
    searchText,
    onContextChange,
    onAskCopilot,
    onOpenEtf,
  } = props

  const items = Array.isArray(trackingList?.items) ? trackingList.items : []
  const [selectedId, setSelectedId] = useState(() => initialWatchId || items[0]?.id || '')
  const [subTab, setSubTab] = useState('overview')
  const [networkCollapsed, setNetworkCollapsed] = useState(false)
  const [detail, setDetail] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [openedDoc, setOpenedDoc] = useState(null)
  const [docLoading, setDocLoading] = useState(false)

  // Explicit evidence relation review state
  const [reviewingEvId, setReviewingEvId] = useState('')
  const [reviewRel, setReviewRel] = useState('same_claim')
  const [reviewReason, setReviewReason] = useState('')
  const [reviewBusy, setReviewBusy] = useState(false)
  const [reviewMsg, setReviewMsg] = useState('')

  // Cross-platform comparison state (/api/comparison/view)
  const [compData, setCompData] = useState(null)
  const [compLoading, setCompLoading] = useState(false)
  const [compError, setCompError] = useState('')
  const [freezeBusy, setFreezeBusy] = useState(false)
  const [freezeMsg, setFreezeMsg] = useState('')

  useEffect(() => {
    if (initialWatchId && initialWatchId !== selectedId) {
      setSelectedId(initialWatchId)
    } else if (!selectedId && items[0]?.id) {
      setSelectedId(items[0].id)
    }
  }, [initialWatchId, items.length])

  function reloadDetail(idToLoad) {
    if (!idToLoad) return
    setLoading(true)
    setError('')
    apiPost('/api/tracking/view', { id: idToLoad })
      .then((res) => {
        setDetail(res)
        if (res?.watch) {
          onContextChange?.({
            watchId: res.watch.id,
            watchTitle: res.watch.title,
            selection: { kind: 'tracking', watch_id: res.watch.id },
          })
        }
      })
      .catch((err) => setError(err?.message || '读取叙事档案失败'))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    setCompData(null)
    setReviewMsg('')
    setFreezeMsg('')
    if (selectedId) reloadDetail(selectedId)
  }, [selectedId])

  useEffect(() => {
    if (subTab !== 'comparison' || !selectedId) return
    let cancelled = false
    setCompLoading(true)
    setCompError('')
    apiPost('/api/comparison/view', { id: selectedId })
      .then((res) => { if (!cancelled) setCompData(res) })
      .catch((err) => { if (!cancelled) setCompError(err?.message || '读取跨平台对照失败') })
      .finally(() => { if (!cancelled) setCompLoading(false) })
    return () => { cancelled = true }
  }, [subTab, selectedId])

  async function openEvidenceDoc(ev) {
    setDocLoading(true)
    setOpenedDoc({ title: ev.title, loading: true })
    try {
      const res = await apiPost('/api/tracking/document', {
        id: selectedId,
        evidence_id: ev.id,
        ...(detail?.scan?.id ? { scan_id: detail.scan.id } : {}),
      })
      setOpenedDoc(res?.document || res || ev)
    } catch (err) {
      setOpenedDoc({ title: ev.title, error: err?.message || '无法读取原文' })
    } finally {
      setDocLoading(false)
    }
  }

  async function submitEvidenceReview(ev) {
    if (reviewBusy || !detail?.scan?.id) return
    setReviewBusy(true)
    setReviewMsg('')
    try {
      await apiPost('/api/tracking/review', {
        id: selectedId,
        scan_id: detail.scan.id,
        evidence_id: ev.id,
        relation: reviewRel,
        reason: reviewReason.trim() || '人工阅读原文后标注证据关系',
      })
      setReviewMsg(`已保存「${truncate(ev.title, 24)}」的复核判定：${zhLabel(reviewRel)}。`)
      setReviewingEvId('')
      setReviewReason('')
      reloadDetail(selectedId)
    } catch (err) {
      setReviewMsg(`保存复核失败：${err?.message || '未知错误'}`)
    } finally {
      setReviewBusy(false)
    }
  }

  async function handleFreezeComparison() {
    if (freezeBusy || !compData?.token) return
    setFreezeBusy(true)
    setFreezeMsg('')
    try {
      const res = await apiPost('/api/comparison/freeze', {
        id: selectedId,
        expected_token: compData.token,
      })
      setFreezeMsg(`已保存跨平台观察快照（版本 ${res?.snapshot?.snapshot_id || '新快照'}），旧快照完整保留可回看。`)
      const refreshed = await apiPost('/api/comparison/view', { id: selectedId })
      setCompData(refreshed)
    } catch (err) {
      setFreezeMsg(`保存快照失败：${err?.message || '未知错误'}`)
    } finally {
      setFreezeBusy(false)
    }
  }

  const q = String(searchText || '').trim().toLowerCase()
  const filteredItems = items.filter((w) => !q || `${w.title || ''} ${w.proposition || ''}`.toLowerCase().includes(q))

  const watch = detail?.watch || null
  const evidence = Array.isArray(detail?.evidence) ? detail.evidence : []
  const spread = detail?.spread || {}
  const stanceCounts = spread.adoption_stance_counts || {}
  const supportN = Number(stanceCounts.support || 0)
  const opposeN = Number(stanceCounts.oppose || stanceCounts.counter || 0)
  const paraphraseN = Number(stanceCounts.paraphrase || 0)
  const dirDenom = supportN + opposeN
  const supportShare = dirDenom > 0 ? `${((supportN / dirDenom) * 100).toFixed(1)}%` : '暂不计算'
  const gaps = Array.isArray(detail?.gaps) ? detail.gaps : []

  function scrollToNetwork() {
    setNetworkCollapsed(false)
    setTimeout(() => {
      document.getElementById('nr-tracking-network-section')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }, 30)
  }

  return h('div', { className: 'nr-tracking-stack' },
    // Dedicated full-width section: Cross-narrative Relationship Graph (directly visible on entering Tracking)
    h('section', { id: 'nr-tracking-network-section', className: 'nr-card nr-net-section', 'aria-label': '关系图谱' },
      networkCollapsed
        ? h('div', { className: 'nr-card-head' },
            h('div', { style: { display: 'flex', alignItems: 'center', gap: '8px' } },
              h('h2', { className: 'nr-card-title' }, '跨叙事关系图谱'),
              h('span', { className: 'nr-badge is-green' }, '已收起'),
            ),
            h('button', { type: 'button', className: 'nr-btn is-primary', onClick: () => setNetworkCollapsed(false) }, '展开关系图谱'),
          )
        : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '6px' } },
            h('div', { style: { display: 'flex', justifyContent: 'flex-end' } },
              h('button', { type: 'button', className: 'nr-btn', style: { height: '24px', fontSize: '11.5px' }, onClick: () => setNetworkCollapsed(true) }, '收起图谱'),
            ),
            h(NetworkComp, { onAskCopilot, onOpenEtf }),
          ),
    ),

    // Split section: Watched narratives list + selected narrative dossier
    h('div', { className: 'nr-split nr-tracking-split' },
    h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
      h('div', { className: 'nr-card-head' },
        h('h2', { className: 'nr-card-title' }, `在跟踪叙事（${filteredItems.length}）`),
        h('button', {
          type: 'button',
          className: 'nr-pill',
          onClick: scrollToNetwork,
        }, '关系图谱 ↑'),
      ),
      filteredItems.length === 0
        ? h('div', { className: 'nr-empty' }, '暂无匹配叙事。')
        : h('div', { className: 'nr-list' },
            ...filteredItems.map((w) =>
              h('button', {
                key: w.id,
                type: 'button',
                className: `nr-row${selectedId === w.id ? ' is-selected' : ''}`,
                onClick: () => setSelectedId(w.id),
              },
                h('div', { className: 'nr-row-top' },
                  h('span', { className: 'nr-row-title' }, w.title),
                  h('span', { className: 'nr-badge is-green' }, `v${w.revision ?? 1}`),
                ),
                w.proposition ? h('div', { className: 'nr-quiet' }, truncate(w.proposition, 60)) : null,
              ),
            ),
          ),
    ),

    h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
      loading
        ? h('div', { className: 'nr-empty' }, '正在加载叙事档案与证据快照…')
        : error
          ? h('div', { className: 'nr-empty' }, error)
          : !watch
            ? h('div', { className: 'nr-empty' }, '请选择一条叙事档案。')
            : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '11px' } },
                h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
                  h('div', null,
                    h('h2', { className: 'nr-card-title', style: { fontSize: '16px' } }, watch.title),
                    h('div', { className: 'nr-muted', style: { marginTop: '2px' } },
                      watch.proposition || `${watch.cause || '—'} → ${watch.effect || '—'}`,
                    ),
                  ),
                  h('button', {
                    type: 'button',
                    className: 'nr-btn',
                    onClick: () => onAskCopilot(`请梳理「${watch.title}」当前的支持、反驳、转述材料及研究缺口。`, { watchId: watch.id, watchTitle: watch.title }),
                  }, '✦ 协同分析'),
                ),
                h('div', { className: 'nr-pills' },
                  h('span', { className: 'nr-badge is-green' }, `档案版本 v${watch.revision ?? 1}`),
                  h('span', { className: 'nr-badge' }, `状态：${zhLabel(watch.status, '观察中')}`),
                  h('span', { className: 'nr-badge is-amber' }, '正式 A/S/G 指标禁用（待固定面板与独立金标）'),
                  ...(watch.symbols || []).map((sym) =>
                    h('button', { key: sym, type: 'button', className: 'nr-pill', onClick: () => onOpenEtf?.(sym) }, `关联标的 ${sym} →`),
                  ),
                ),
                h('div', { className: 'nr-pills', style: { borderBottom: '1px solid var(--nr-border)', paddingBottom: '8px' } },
                  ...[
                    { id: 'overview', label: '概览与口径' },
                    { id: 'evidence', label: `证据原文与复核（${evidence.length}）` },
                    { id: 'comparison', label: '跨平台主张对照' },
                    { id: 'spread', label: `缺口披露（${gaps.length}）` },
                  ].map((t) =>
                    h('button', {
                      key: t.id,
                      type: 'button',
                      className: `nr-pill${subTab === t.id ? ' is-active' : ''}`,
                      onClick: () => setSubTab(t.id),
                    }, t.label),
                  ),
                ),

                // Sub-tab 1: Overview
                subTab === 'overview'
                  ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
                      h('div', { className: 'nr-kpi-row' },
                        h('div', { className: 'nr-kpi' },
                          h('div', { className: 'nr-kpi-label' }, '支持份额（支持 ÷ 支持+反对）'),
                          h('div', { className: 'nr-kpi-val' }, supportShare),
                          h('div', { className: 'nr-quiet' }, `方向分母 ${dirDenom}（支持 ${supportN} / 反对 ${opposeN}）`),
                        ),
                        h('div', { className: 'nr-kpi' },
                          h('div', { className: 'nr-kpi-label' }, '转述材料（不计入作者支持）'),
                          h('div', { className: 'nr-kpi-val' }, String(paraphraseN)),
                          h('div', { className: 'nr-quiet' }, '转述他人观点不等于作者立场'),
                        ),
                        h('div', { className: 'nr-kpi' },
                          h('div', { className: 'nr-kpi-label' }, '来源文档数'),
                          h('div', { className: 'nr-kpi-val' }, String(spread.source_documents ?? evidence.length)),
                          h('div', { className: 'nr-quiet' }, `扫描截点 ${fmtTime(detail?.scan?.evidence_cutoff)}`),
                        ),
                      ),
                      h('div', { className: 'nr-card', style: { background: 'var(--nr-surface-2)' } },
                        h('strong', null, '最早观测时间（不等于全球诞生）'),
                        h('div', { className: 'nr-quiet' }, `最早可见发表：${fmtTime(detail?.earliest_observed?.publication)} · 最早项目可得：${fmtTime(detail?.earliest_observed?.availability)}`),
                        h('div', { className: 'nr-quiet' }, `检索依据：${watch.reason || '按当前观察定义扫描本机已存正文'}`),
                      ),
                    )
                  : null,

                // Sub-tab 2: Evidence with Chinese labels + explicit review form
                subTab === 'evidence'
                  ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: '8px' } },
                      reviewMsg ? h('div', { className: 'nr-banner', style: { marginBottom: 0 } }, h('span', null, reviewMsg)) : null,
                      evidence.length === 0
                        ? h('div', { className: 'nr-empty' }, '当前扫描范围内尚无匹配证据。')
                        : h('div', { className: 'nr-list' },
                            ...evidence.map((ev) => {
                              const rel = ev.review?.relation || ev.relation || 'pending_review'
                              const isRev = reviewingEvId === ev.id
                              return h('div', { key: ev.id, className: 'nr-row', style: { cursor: 'default' } },
                                h('div', { className: 'nr-row-top', style: { flexWrap: 'wrap' } },
                                  h('span', { className: 'nr-row-title', style: { cursor: 'pointer' }, onClick: () => void openEvidenceDoc(ev) }, ev.title || ev.doc_id),
                                  h('div', { style: { display: 'flex', gap: '5px', alignItems: 'center' } },
                                    h('span', { className: `nr-badge ${rel === 'support' || rel === 'same_claim' ? 'is-green' : rel === 'oppose' || rel === 'counter' || rel === 'counterargument' ? 'is-red' : 'is-amber'}` },
                                      zhLabel(rel, '待复核'),
                                    ),
                                    h('span', { className: 'nr-badge' }, ev.body_complete ? '完整正文' : '非完整正文'),
                                    h('button', { type: 'button', className: 'nr-btn', style: { height: '22px', fontSize: '11px' }, onClick: () => void openEvidenceDoc(ev) }, '原文'),
                                    h('button', {
                                      type: 'button',
                                      className: 'nr-btn',
                                      style: { height: '22px', fontSize: '11px' },
                                      onClick: () => {
                                        if (isRev) setReviewingEvId('')
                                        else {
                                          setReviewingEvId(ev.id)
                                          setReviewRel(ev.review?.relation || 'same_claim')
                                          setReviewReason(ev.review?.reason || '')
                                        }
                                      },
                                    }, isRev ? '收起复核' : '人工复核'),
                                  ),
                                ),
                                h('div', { className: 'nr-quiet' },
                                  `来源：${ev.source_name || ev.platform || '未知'} · 发表：${fmtTime(ev.published_at || ev.published_date)} · 项目可得：${fmtTime(ev.available_at)} · 采集：${fmtTime(ev.captured_at)}`,
                                ),
                                Array.isArray(ev.match_passages) && ev.match_passages[0]?.text
                                  ? h('div', { className: 'nr-muted', style: { fontSize: '12px' } }, `命中原句：${truncate(ev.match_passages[0].text, 120)}`)
                                  : null,
                                isRev
                                  ? h('div', { style: { marginTop: '6px', paddingTop: '8px', borderTop: '1px solid var(--nr-border)', display: 'flex', gap: '6px', flexWrap: 'wrap', alignItems: 'center' } },
                                      h('select', { className: 'nr-select', value: reviewRel, onChange: (e) => setReviewRel(e.target.value) },
                                        h('option', { value: 'same_claim' }, '同一解释（支持）'),
                                        h('option', { value: 'counterargument' }, '反例 / 反驳'),
                                        h('option', { value: 'related_context' }, '相关背景'),
                                        h('option', { value: 'undetermined' }, '待定'),
                                        h('option', { value: 'unrelated' }, '无关排除'),
                                      ),
                                      h('input', { className: 'nr-input', style: { flex: 1, minWidth: '160px' }, placeholder: '填写复核依据（留痕可回查）…', value: reviewReason, onChange: (e) => setReviewReason(e.target.value) }),
                                      h('button', { type: 'button', className: 'nr-btn is-primary', disabled: reviewBusy, onClick: () => void submitEvidenceReview(ev) }, reviewBusy ? '保存中…' : '确认保存复核'),
                                    )
                                  : null,
                              )
                            }),
                          ),
                    )
                  : null,

                // Sub-tab 3: Cross-platform Claim Comparison (/api/comparison/view)
                subTab === 'comparison'
                  ? (compLoading
                      ? h('div', { className: 'nr-empty' }, '正在加载跨平台主张对照数据…')
                      : compError
                        ? h('div', { className: 'nr-empty' }, compError)
                        : !compData
                          ? h('div', { className: 'nr-empty' }, '暂无跨平台对照数据。')
                          : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
                              h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
                                h('div', { className: 'nr-pills' },
                                  h('span', { className: 'nr-badge is-amber' }, zhLabel(compData.divergence_status, '可比覆盖检查')),
                                  h('span', { className: 'nr-badge' }, `已保存快照 ${(compData.history || []).length} 份`),
                                  h('span', { className: 'nr-badge' }, `规则 ${compData.rule_version || 'v2'}`),
                                ),
                                h('button', { type: 'button', className: 'nr-btn is-primary', disabled: freezeBusy || !compData.token, onClick: () => void handleFreezeComparison() },
                                  freezeBusy ? '保存中…' : '保存当前观察快照',
                                ),
                              ),
                              freezeMsg ? h('div', { className: 'nr-quiet' }, freezeMsg) : null,
                              h('div', { className: 'nr-table-wrap' },
                                h('table', { className: 'nr-table' },
                                  h('thead', null,
                                    h('tr', null,
                                      h('th', null, '平台'),
                                      h('th', null, '已存 / 去重正文'),
                                      h('th', null, '已复核 / 待复核'),
                                      h('th', null, '支持份额（方向分母）'),
                                      h('th', null, '覆盖状态'),
                                    ),
                                  ),
                                  h('tbody', null,
                                    ...(Array.isArray(compData.platforms) ? compData.platforms : []).map((p) =>
                                      h('tr', { key: p.platform },
                                        h('td', null, h('strong', null, p.label || p.platform)),
                                        h('td', { className: 'nr-num' }, `${p.saved_records ?? 0} / ${p.unique_bodies ?? 0}`),
                                        h('td', { className: 'nr-num' }, `${p.reviewed_bodies ?? 0} / ${p.pending_bodies ?? 0}`),
                                        h('td', { className: 'nr-num' },
                                          p.support_share !== null && p.support_share !== undefined
                                            ? `${(Number(p.support_share) * 100).toFixed(1)}% (N=${p.directional_denominator ?? 0})`
                                            : `暂不展示 (分母 ${p.directional_denominator ?? 0})`,
                                        ),
                                        h('td', null, h('span', { className: 'nr-badge' }, zhLabel(p.coverage_status, p.coverage_status || '未采集'))),
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                              h('div', { className: 'nr-quiet' }, '口径边界：转述他人观点不计入作者支持份额；个人收藏与未复核线索严格排除在跨平台统计分母之外。'),
                            ))
                  : null,

                // Sub-tab 4: Gaps disclosure
                subTab === 'spread'
                  ? h('div', { className: 'nr-card', style: { background: 'var(--nr-surface-2)' } },
                      h('strong', null, '覆盖与样本缺口披露'),
                      gaps.length === 0
                        ? h('div', { className: 'nr-quiet' }, '无额外缺口记录。')
                        : h('ul', { style: { margin: '4px 0 0 18px', padding: 0 } },
                            ...gaps.map((g, i) => h('li', { key: i, className: 'nr-muted', style: { marginBottom: '4px' } }, String(g))),
                          ),
                    )
                  : null,
              ),
    ),
    ),

    // Source reader modal for evidence drilldown
    openedDoc
      ? h('div', { className: 'nr-modal-backdrop', onClick: () => setOpenedDoc(null) },
          h('div', { className: 'nr-modal', onClick: (e) => e.stopPropagation() },
            h('div', { className: 'nr-card-head' },
              h('h3', { className: 'nr-card-title' }, openedDoc.title || '原文回读'),
              h('button', { type: 'button', className: 'nr-btn', onClick: () => setOpenedDoc(null) }, '关闭'),
            ),
            docLoading
              ? h('div', { className: 'nr-empty' }, '正在校验并加载原文…')
              : openedDoc.error
                ? h('div', { className: 'nr-empty' }, openedDoc.error)
                : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '8px' } },
                    h('div', { className: 'nr-quiet' }, `来源：${openedDoc.source_name || '未知'} · 发表：${fmtTime(openedDoc.published_at || openedDoc.published_date)} · 采集：${fmtTime(openedDoc.captured_at)}`),
                    h('div', { className: 'nr-reader-body' }, openedDoc.body || openedDoc.text || openedDoc.content || '（无保存正文）'),
                  ),
          ),
        )
      : null,
  )
}
