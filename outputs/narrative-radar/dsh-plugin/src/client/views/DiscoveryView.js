import { apiGet, apiPost, createRequestId, fmtTime, truncate, zhLabel } from '../api.js'
import { createEtfDailyModal, createSubscriptionBriefModal } from '../components/DailyBriefModals.js'

function renderHighlightedBody(React, text, highlightQuote) {
  const h = React.createElement
  if (!text) return '（本条记录未保存完整正文，仅保留标题与来源元数据。）'
  const q = String(highlightQuote || '').trim()
  if (!q || q.length < 4) return text
  const idx = text.indexOf(q)
  if (idx < 0) return text
  return [
    text.slice(0, idx),
    h('mark', { key: 'hl', className: 'nr-highlight-quote' }, text.slice(idx, idx + q.length)),
    text.slice(idx + q.length),
  ]
}

export function createDiscoveryView(React) {
  const h = React.createElement
  const { useState, useEffect, useRef } = React
  const EtfDailyModal = createEtfDailyModal(React)
  const SubscriptionBriefModal = createSubscriptionBriefModal(React)

  return function DiscoveryView(props) {
  const {
    sectorCatalogue,
    subscriptions,
    notesList,
    trackingList,
    searchText,
    jumpTarget,
    onClearJumpTarget,
    onContextChange,
    onAskCopilot,
    onReloadNotes,
    onReloadTracking,
    onReloadKnowledge,
    onReloadCatalogue,
    onReloadSettings,
    onOpenTracking,
  } = props

  const [mode, setMode] = useState('etf-news')
  const runs = Array.isArray(sectorCatalogue?.recent_runs) ? sectorCatalogue.recent_runs : []
  const sources = Array.isArray(subscriptions?.sources) ? subscriptions.sources : []
  const notes = Array.isArray(notesList?.items) ? notesList.items : []
  const watches = Array.isArray(trackingList?.items) ? trackingList.items : []

  // ETF News state
  const [selectedRunId, setSelectedRunId] = useState(() => runs[0]?.run_id || '')
  const [runData, setRunData] = useState(null)
  const [runLoading, setRunLoading] = useState(false)
  const [runError, setRunError] = useState('')
  const [selectedDocId, setSelectedDocId] = useState('')
  const [docDetail, setDocDetail] = useState(null)
  const [docLoading, setDocLoading] = useState(false)
  const [highlightQuote, setHighlightQuote] = useState('')

  // Column Daily state
  const [columnsData, setColumnsData] = useState(null)
  const [columnsLoading, setColumnsLoading] = useState(false)
  const [selectedReportId, setSelectedReportId] = useState('')
  const [colSectorId, setColSectorId] = useState('semiconductor')
  const [colDay, setColDay] = useState('')
  const [colBuildArmed, setColBuildArmed] = useState(false)
  const [colBuildBusy, setColBuildBusy] = useState(false)
  const [colBuildMsg, setColBuildMsg] = useState('')

  // Daily Brief Modals state
  const [etfDailyModalTab, setEtfDailyModalTab] = useState(null) // 'generate' | 'settings' | null
  const [subBriefModalOpen, setSubBriefModalOpen] = useState(false)

  // Subscriptions state
  const [selectedSourceId, setSelectedSourceId] = useState(() => sources[0]?.source_id || '')
  const [sourceItems, setSourceItems] = useState([])
  const [sourceLoading, setSourceLoading] = useState(false)
  const [selectedSubItem, setSelectedSubItem] = useState(null)

  // Notes -> Extract -> Review -> Confirm/Attach loop state
  const [selectedNoteId, setSelectedNoteId] = useState(() => notes[0]?.id || '')
  const [noteBusy, setNoteBusy] = useState(false)
  const [noteStatus, setNoteStatus] = useState('')
  const [attachWatchId, setAttachWatchId] = useState(() => watches[0]?.id || '')
  const [attachTag, setAttachTag] = useState('support')
  const [attachReason, setAttachReason] = useState('')
  const [reviewCause, setReviewCause] = useState('')
  const [reviewEffect, setReviewEffect] = useState('')
  const [reviewCondition, setReviewCondition] = useState('')
  const [reviewReason, setReviewReason] = useState('')
  const [confirmReason, setConfirmReason] = useState('')
  const [confirmSymbol, setConfirmSymbol] = useState('159995.SZ')

  // Selection & Record / Save-to-KB explicit preview modals
  const [selectedSpan, setSelectedSpan] = useState(null)
  const [recordOpen, setRecordOpen] = useState(false)
  const [recordComment, setRecordComment] = useState('')
  const [recordBusy, setRecordBusy] = useState(false)
  const [recordMsg, setRecordMsg] = useState('')
  const [kbPreviewOpen, setKbPreviewOpen] = useState(false)
  const [kbUseAgent, setKbUseAgent] = useState(true)
  const [kbTags, setKbTags] = useState('')
  const [kbBusy, setKbBusy] = useState(false)
  const readerRef = useRef(null)

  useEffect(() => {
    if (!selectedRunId && runs[0]?.run_id) setSelectedRunId(runs[0].run_id)
  }, [runs.length])

  useEffect(() => {
    if (!selectedNoteId && notes[0]?.id) setSelectedNoteId(notes[0].id)
  }, [notes.length])

  useEffect(() => {
    if (!attachWatchId && watches[0]?.id) setAttachWatchId(watches[0].id)
  }, [watches.length])

  // Handle exact citation jump from DeepSeek Copilot or global search
  useEffect(() => {
    if (!jumpTarget) return
    if (jumpTarget.mode) setMode(jumpTarget.mode)
    if (jumpTarget.run_id) setSelectedRunId(jumpTarget.run_id)
    if (jumpTarget.document_id) setSelectedDocId(jumpTarget.document_id)
    if (jumpTarget.quote) setHighlightQuote(jumpTarget.quote)
    onClearJumpTarget?.()
  }, [jumpTarget])

  // Load ETF news batch
  useEffect(() => {
    if (mode !== 'etf-news' || !selectedRunId) return
    let cancelled = false
    setRunLoading(true)
    setRunError('')
    apiPost('/api/sector-news/view', { run_id: selectedRunId })
      .then((res) => {
        if (cancelled) return
        setRunData(res)
        const docs = Array.isArray(res?.documents) ? res.documents : []
        if (docs.length > 0 && !docs.some((d) => d.document_id === selectedDocId)) {
          setSelectedDocId(docs[0].document_id)
        } else if (docs.length === 0) {
          setSelectedDocId('')
          setDocDetail(null)
        }
      })
      .catch((err) => { if (!cancelled) setRunError(err?.message || '读取资讯批次失败') })
      .finally(() => { if (!cancelled) setRunLoading(false) })
    return () => { cancelled = true }
  }, [mode, selectedRunId])

  // Load selected ETF news document
  useEffect(() => {
    if (mode !== 'etf-news' || !selectedRunId || !selectedDocId) return
    let cancelled = false
    setDocLoading(true)
    setSelectedSpan(null)
    apiPost('/api/sector-news/document', { run_id: selectedRunId, document_id: selectedDocId })
      .then((res) => {
        if (cancelled) return
        const doc = res?.document || null
        setDocDetail(doc)
        if (doc) {
          onContextChange?.({
            articleTitle: doc.title,
            excerpt: null,
            readingSelection: null,
            selection: { kind: 'sector_news', run_id: selectedRunId, document_id: selectedDocId },
          })
        }
      })
      .catch(() => { if (!cancelled) setDocDetail(null) })
      .finally(() => { if (!cancelled) setDocLoading(false) })
    return () => { cancelled = true }
  }, [mode, selectedRunId, selectedDocId])

  // Load saved Column Dailies
  async function reloadColumns() {
    setColumnsLoading(true)
    try {
      const res = await apiPost('/api/sector-news/columns/search', {})
      setColumnsData(res)
      if (!colDay && res?.day_default) setColDay(res.day_default)
      const reports = Array.isArray(res?.reports) ? res.reports : []
      if (reports.length > 0 && !reports.some((r) => r.id === selectedReportId)) {
        setSelectedReportId(reports[0].id)
      }
    } catch {
      setColumnsData({ reports: [] })
    } finally {
      setColumnsLoading(false)
    }
  }

  useEffect(() => {
    if (mode !== 'columns' || columnsData) return
    void reloadColumns()
  }, [mode])

  async function handleBuildColumnDaily() {
    if (colBuildBusy || !colSectorId || !colDay) return
    setColBuildBusy(true)
    setColBuildArmed(false)
    setColBuildMsg('正在从本机共享资料库构建该日栏目日报…')
    try {
      const res = await apiPost('/api/sector-news/columns/build', { sector_id: colSectorId, day: colDay })
      setColBuildMsg(`栏目日报构建完成（${res?.report?.day || colDay}）。`)
      await reloadColumns()
      if (res?.report?.id) setSelectedReportId(res.report.id)
    } catch (err) {
      setColBuildMsg(`构建失败：${err?.message || '该日暂无足够已保存资料'}`)
    } finally {
      setColBuildBusy(false)
    }
  }

  // Load selected RSS/Podcast source
  useEffect(() => {
    if (mode !== 'sources' || !selectedSourceId) return
    let cancelled = false
    setSourceLoading(true)
    apiPost('/api/subscriptions/source', { source_id: selectedSourceId })
      .then((res) => {
        if (cancelled) return
        const items = Array.isArray(res?.items) ? res.items : []
        setSourceItems(items)
        setSelectedSubItem(items[0] || null)
        if (items[0]) {
          onContextChange?.({
            articleTitle: items[0].title,
            excerpt: null,
            readingSelection: null,
            selection: { kind: 'subscription', source_id: selectedSourceId, item_id: items[0].item_id, version_id: items[0].version_id },
          })
        }
      })
      .catch(() => { if (!cancelled) setSourceItems([]) })
      .finally(() => { if (!cancelled) setSourceLoading(false) })
    return () => { cancelled = true }
  }, [mode, selectedSourceId])

  // Pre-fill candidate review form when switching active note
  const activeNote = notes.find((n) => n.id === selectedNoteId) || null
  const firstCandidate = activeNote?.latest_extraction?.candidates?.[0] || null
  useEffect(() => {
    if (firstCandidate) {
      setReviewCause(firstCandidate.cause || '')
      setReviewEffect(firstCandidate.effect || '')
      setReviewCondition(firstCandidate.condition || '')
    } else {
      setReviewCause('')
      setReviewEffect('')
      setReviewCondition('')
    }
    setNoteStatus('')
  }, [selectedNoteId, activeNote?.latest_extraction?.id])

  function captureBodySelection(fullText) {
    if (typeof window === 'undefined' || !readerRef.current) return
    const sel = window.getSelection()
    if (!sel || sel.isCollapsed) return
    const text = sel.toString()
    if (!text || text.trim().length < 2) return
    if (!readerRef.current.contains(sel.anchorNode) || !readerRef.current.contains(sel.focusNode)) return
    const start = fullText.indexOf(text)
    if (start < 0) return
    const span = { text, start, end: start + text.length }
    setSelectedSpan(span)
    onContextChange?.({ excerpt: text })
  }

  function currentSelectionTarget() {
    if (mode === 'etf-news' && selectedRunId && selectedDocId) {
      return { kind: 'sector_news', run_id: selectedRunId, document_id: selectedDocId }
    }
    if (mode === 'sources' && selectedSourceId && selectedSubItem) {
      return { kind: 'subscription', source_id: selectedSourceId, item_id: selectedSubItem.item_id, version_id: selectedSubItem.version_id }
    }
    return null
  }

  async function handleConfirmRecord() {
    if (!selectedSpan || recordBusy) return
    setRecordBusy(true)
    setRecordMsg('')
    try {
      await apiPost('/api/notes/create', {
        kind: 'excerpt',
        text: selectedSpan.text,
        comment: recordComment.trim(),
        selection: currentSelectionTarget(),
        source_start: selectedSpan.start,
        source_end: selectedSpan.end,
        playback_seconds: null,
      })
      setRecordMsg('已保存原文选段为待复核线索（可在「我的线索与建档」中继续整理或建档）。')
      setRecordComment('')
      setRecordOpen(false)
      await onReloadNotes?.()
    } catch (err) {
      setRecordMsg(`保存失败：${err?.message || '未知错误'}`)
    } finally {
      setRecordBusy(false)
    }
  }

  async function handleSaveToKnowledge() {
    const sel = currentSelectionTarget()
    if (!sel || kbBusy) return
    setKbBusy(true)
    setRecordMsg('')
    try {
      const tags = kbTags.split(/[,，\s]+/).map((x) => x.trim()).filter(Boolean)
      await apiPost('/api/knowledge/save', { selection: sel, tags, use_agent: kbUseAgent })
      setRecordMsg(kbUseAgent ? '已收藏到知识库并开启助手检索权限。' : '已收藏到知识库（仅供我阅读，助手检索排除）。')
      setKbPreviewOpen(false)
      setKbTags('')
      await onReloadKnowledge?.()
    } catch (err) {
      setRecordMsg(`收藏失败：${err?.message || '未知错误'}`)
    } finally {
      setKbBusy(false)
    }
  }

  async function handleExtractNote(note) {
    if (noteBusy) return
    setNoteBusy(true)
    setNoteStatus('正在通过受控 Harness 整理候选命题…')
    try {
      const reqId = createRequestId('ext')
      const res = await apiPost('/api/notes/extract', { note_id: note.id, request_id: reqId }, { timeoutMs: 30000 })
      const jobId = res?.job?.job_id || res?.job_id
      if (jobId) {
        const deadline = Date.now() + 90000
        while (Date.now() < deadline) {
          const j = await apiPost('/api/notes/job', { job_id: jobId }, { timeoutMs: 15000 })
          const st = j?.job?.status || j?.status
          if (st === 'completed' || st === 'done' || st === 'failed' || st === 'error') {
            if (st === 'failed' || st === 'error') throw new Error(j?.job?.error || '候选整理失败')
            break
          }
          await new Promise((r) => setTimeout(r, 1200))
        }
      }
      setNoteStatus('候选命题已整理完成，请逐项核对原因、结果、适用条件与期限。')
      await onReloadNotes?.()
    } catch (err) {
      setNoteStatus(`整理失败：${err?.message || '未知错误'}`)
    } finally {
      setNoteBusy(false)
    }
  }

  async function handleSaveCandidateReview(note) {
    if (noteBusy || !note.latest_extraction) return
    setNoteBusy(true)
    setNoteStatus('')
    try {
      const baseCand = note.latest_extraction.candidates?.[0] || {}
      await apiPost('/api/notes/review', {
        note_id: note.id,
        extraction_id: note.latest_extraction.id,
        candidate_index: 0,
        candidate: {
          ...baseCand,
          cause: reviewCause.trim(),
          effect: reviewEffect.trim(),
          condition: reviewCondition.trim(),
        },
        status: 'accepted',
        reason: reviewReason.trim() || '人工核对原文后确认候选表述',
        expected_revision: note.candidate_review_count ?? 0,
      })
      setNoteStatus('复核修订已以 append-only 版本写入，现可确认建档。')
      setReviewReason('')
      await onReloadNotes?.()
    } catch (err) {
      setNoteStatus(`保存复核失败：${err?.message || '未知错误'}`)
    } finally {
      setNoteBusy(false)
    }
  }

  async function handleConfirmNoteToArchive(note) {
    if (noteBusy || !note.latest_extraction) return
    setNoteBusy(true)
    setNoteStatus('')
    try {
      const syms = confirmSymbol.split(/[,，\s]+/).map((x) => x.trim()).filter(Boolean)
      const latestRev = Array.isArray(note.candidate_review_summary) ? note.candidate_review_summary[0] : null
      const payload = {
        note_id: note.id,
        extraction_id: note.latest_extraction.id,
        candidate_index: 0,
        symbols: syms,
        reason: confirmReason.trim() || '人工核对原文与限定条件后确认建档',
      }
      if (latestRev?.id) payload.review_id = latestRev.id
      const res = await apiPost('/api/notes/confirm', payload)
      setNoteStatus('已确认建档并保留首条原文证据与当时定义。')
      await onReloadNotes?.()
      await onReloadTracking?.()
      if (res?.watch?.id) onOpenTracking?.(res.watch.id)
    } catch (err) {
      setNoteStatus(`确认建档失败：${err?.message || '请先完成候选复核'}`)
    } finally {
      setNoteBusy(false)
    }
  }

  async function handleAttachToWatch(note) {
    const targetWatch = watches.find((w) => w.id === attachWatchId)
    if (!targetWatch || noteBusy) return
    setNoteBusy(true)
    setNoteStatus('')
    try {
      await apiPost('/api/notes/attach-material', {
        note_id: note.id,
        watch_id: targetWatch.id,
        expected_revision: targetWatch.revision,
        relationship_tag: attachTag,
        relationship_reason: attachReason.trim() || '人工阅读原文后补充到该叙事档案',
      })
      setNoteStatus(`已将本条线索以「${zhLabel(attachTag)}」挂载到「${targetWatch.title}」（个人标签与作者立场分离留存）。`)
      setAttachReason('')
      await onReloadTracking?.()
    } catch (err) {
      setNoteStatus(`挂载失败：${err?.message || '未知错误'}`)
    } finally {
      setNoteBusy(false)
    }
  }

  const q = String(searchText || '').trim().toLowerCase()
  const etfDocs = (Array.isArray(runData?.documents) ? runData.documents : []).filter((d) =>
    !q || `${d.title || ''} ${d.original_publisher || ''} ${d.publisher_reported || ''}`.toLowerCase().includes(q),
  )
  const reports = (Array.isArray(columnsData?.reports) ? columnsData.reports : []).filter((r) =>
    !q || `${r.title || ''} ${r.headline || ''} ${r.label || ''} ${r.day || ''}`.toLowerCase().includes(q),
  )
  const activeReport = reports.find((r) => r.id === selectedReportId) || reports[0] || null
  const filteredSubItems = sourceItems.filter((it) => !q || `${it.title || ''} ${it.summary || ''}`.toLowerCase().includes(q))
  const filteredNotes = notes.filter((n) => !q || `${n.text || ''} ${n.comment || ''} ${n.source?.title || ''}`.toLowerCase().includes(q))

  const activeBodyText = mode === 'etf-news'
    ? (docDetail?.body_text || docDetail?.body || docDetail?.search_excerpt || '')
    : (selectedSubItem?.body || selectedSubItem?.content || selectedSubItem?.summary || '')

  return h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px', height: '100%' } },
    h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
      h('div', { className: 'nr-pills' },
        h('button', { type: 'button', className: `nr-pill${mode === 'etf-news' ? ' is-active' : ''}`, onClick: () => setMode('etf-news') }, `ETF 资讯（${runs.length}）`),
        h('button', { type: 'button', className: `nr-pill${mode === 'columns' ? ' is-active' : ''}`, onClick: () => setMode('columns') }, `栏目日报${columnsData?.reports ? `（${columnsData.reports.length}）` : ''}`),
        h('button', { type: 'button', className: `nr-pill${mode === 'sources' ? ' is-active' : ''}`, onClick: () => setMode('sources') }, `我的信源（${sources.length}）`),
        h('button', { type: 'button', className: `nr-pill${mode === 'notes' ? ' is-active' : ''}`, onClick: () => setMode('notes') }, `我的线索与建档（${notes.length}）`),
      ),
      h('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', alignItems: 'center' } },
        mode === 'etf-news'
          ? [
              h('button', { key: 'cfg', type: 'button', className: 'nr-btn', onClick: () => setEtfDailyModalTab('settings') }, '日报信源与检索词'),
              h('button', { key: 'gen', type: 'button', className: 'nr-btn is-primary', onClick: () => setEtfDailyModalTab('generate') }, '✦ 生成今日 ETF 日报'),
            ]
          : mode === 'sources'
            ? h('button', { type: 'button', className: 'nr-btn is-primary', onClick: () => setSubBriefModalOpen(true) }, '✦ 个人订阅日报 / 周报')
            : h('span', { className: 'nr-quiet' }, '划选正文原句可同步到右侧协同，或显式确认记为线索'),
      ),
    ),

    // Mode 1: ETF News
    mode === 'etf-news'
      ? h('div', { className: 'nr-split' },
          h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
            h('div', { className: 'nr-card-head' },
              h('strong', null, '采集批次'),
              h('select', { className: 'nr-select', value: selectedRunId, onChange: (e) => setSelectedRunId(e.target.value), style: { maxWidth: '175px' } },
                ...runs.map((r) => h('option', { key: r.run_id, value: r.run_id }, `${r.profile?.label || r.profile?.symbol || '批次'} · ${fmtTime(r.finished_at || r.started_at).slice(0, 10)}`)),
              ),
            ),
            runLoading ? h('div', { className: 'nr-empty' }, '正在读取该批次已存正文…') : null,
            runError ? h('div', { className: 'nr-empty' }, runError) : null,
            !runLoading && !runError && etfDocs.length === 0
              ? h('div', { className: 'nr-empty' }, '该批次暂无匹配正文。')
              : h('div', { className: 'nr-list' },
                  ...etfDocs.map((d) =>
                    h('button', {
                      key: d.document_id,
                      type: 'button',
                      className: `nr-row${selectedDocId === d.document_id ? ' is-selected' : ''}`,
                      onClick: () => { setHighlightQuote(''); setSelectedDocId(d.document_id) },
                    },
                      h('div', { className: 'nr-row-title' }, truncate(d.title, 44)),
                      h('div', { className: 'nr-quiet' }, `${d.original_publisher || d.publisher_reported || '来源待核'} · ${fmtTime(d.published_at || d.published_date)}`),
                    ),
                  ),
                ),
          ),
          h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
            docLoading
              ? h('div', { className: 'nr-empty' }, '正在校验原文版本与哈希…')
              : !docDetail
                ? h('div', { className: 'nr-empty' }, '在左侧选择一篇已存报道查看原文与出处核验。')
                : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '9px' } },
                    h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
                      h('h2', { className: 'nr-card-title', style: { fontSize: '15.5px' } }, docDetail.title),
                      h('div', { style: { display: 'flex', gap: '6px' } },
                        h('span', { className: `nr-badge ${docDetail.body_complete ? 'is-green' : 'is-amber'}` }, docDetail.body_complete ? '完整正文' : '摘读/不完整'),
                        h('button', { type: 'button', className: 'nr-btn', onClick: () => setKbPreviewOpen(true) }, '收藏到知识库'),
                      ),
                    ),
                    h('div', { className: 'nr-pills' },
                      h('span', { className: 'nr-badge' }, `出处：${docDetail.original_publisher || docDetail.publisher_reported || '未知'}`),
                      h('span', { className: 'nr-badge is-blue' }, `发表时间：${docDetail.page_publication_display || fmtTime(docDetail.published_at || docDetail.published_date)}`),
                      h('span', { className: 'nr-badge' }, `采集时间：${fmtTime(docDetail.captured_at)}`),
                    ),
                    selectedSpan
                      ? h('div', { className: 'nr-banner', style: { marginBottom: 0 } },
                          h('span', { className: 'nr-badge is-green' }, `已选 ${selectedSpan.text.length} 字`),
                          h('span', { className: 'nr-muted', style: { flex: 1, fontSize: '12px' } }, `「${truncate(selectedSpan.text, 54)}」`),
                          h('button', { type: 'button', className: 'nr-btn', onClick: () => onAskCopilot(`请结合当前选中原句核对原因、结果、说话人和适用条件：\n「${selectedSpan.text}」`, { excerpt: selectedSpan.text }) }, '问协同'),
                          h('button', { type: 'button', className: 'nr-btn is-primary', onClick: () => setRecordOpen(true) }, '记为线索'),
                        )
                      : null,
                    recordMsg ? h('div', { className: 'nr-quiet' }, recordMsg) : null,
                    h('div', {
                      ref: readerRef,
                      className: 'nr-reader-body',
                      onMouseUp: () => captureBodySelection(activeBodyText),
                    }, renderHighlightedBody(React, activeBodyText, highlightQuote)),
                    docDetail.url ? h('div', { className: 'nr-quiet' }, `原始链接：${docDetail.url}`) : null,
                  ),
          ),
        )
      : null,

    // Mode 2: Column Daily Reports (栏目日报 + 手动构建)
    mode === 'columns'
      ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px', flex: 1, minHeight: 0 } },
          h('div', { className: 'nr-banner', style: { marginBottom: 0, flexWrap: 'wrap' } },
            h('span', { className: 'nr-badge is-green' }, '构建栏目日报'),
            h('select', { className: 'nr-select', value: colSectorId, onChange: (e) => setColSectorId(e.target.value) },
              ...(Array.isArray(columnsData?.profiles) && columnsData.profiles.length > 0
                ? columnsData.profiles
                : [{ sector_id: 'semiconductor', label: '芯片ETF华夏 (159995.SZ)' }]).map((p) =>
                h('option', { key: p.sector_id, value: p.sector_id }, p.label || p.sector_id),
              ),
            ),
            h('input', {
              type: 'date',
              className: 'nr-input',
              value: colDay,
              onChange: (e) => setColDay(e.target.value),
              'aria-label': '栏目日报日期',
            }),
            !colBuildArmed
              ? h('button', { type: 'button', className: 'nr-btn is-primary', disabled: colBuildBusy || !colDay, onClick: () => setColBuildArmed(true) }, '构建该日栏目日报…')
              : [
                  h('span', { key: 'tip', className: 'nr-quiet' }, '确认从本机共享资料库构建该日栏目日报？'),
                  h('button', { key: 'no', type: 'button', className: 'nr-btn', onClick: () => setColBuildArmed(false) }, '取消'),
                  h('button', { key: 'ok', type: 'button', className: 'nr-btn is-primary', disabled: colBuildBusy, onClick: () => void handleBuildColumnDaily() }, colBuildBusy ? '构建中…' : '确认构建'),
                ],
            colBuildMsg ? h('span', { className: 'nr-quiet' }, colBuildMsg) : null,
          ),
          h('div', { className: 'nr-split', style: { flex: 1, minHeight: 0 } },
            h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
              h('strong', null, `已保存栏目日报（${reports.length}）`),
              columnsLoading
                ? h('div', { className: 'nr-empty' }, '正在读取已保存栏目日报…')
                : reports.length === 0
                  ? h('div', { className: 'nr-empty' }, '暂无已保存栏目日报。')
                  : h('div', { className: 'nr-list' },
                      ...reports.map((r) =>
                        h('button', {
                          key: r.id,
                          type: 'button',
                          className: `nr-row${activeReport?.id === r.id ? ' is-selected' : ''}`,
                          onClick: () => {
                            setSelectedReportId(r.id)
                            onContextChange?.({ articleTitle: r.headline || r.title })
                          },
                        },
                          h('div', { className: 'nr-row-top' },
                            h('span', { className: 'nr-row-title' }, truncate(r.headline || r.title || r.label, 34)),
                            h('span', { className: 'nr-badge is-blue nr-num' }, r.day || '—'),
                          ),
                          h('div', { className: 'nr-quiet' }, `${r.label || r.sector_id} · ${(r.items || []).length} 条要点`),
                        ),
                      ),
                    ),
            ),
            h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
              !activeReport
                ? h('div', { className: 'nr-empty' }, '在左侧选择一期栏目日报查看摘要与出处。')
                : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
                    h('div', { className: 'nr-card-head' },
                      h('h2', { className: 'nr-card-title', style: { fontSize: '15.5px' } }, activeReport.headline || activeReport.title),
                      h('span', { className: 'nr-badge is-green' }, `${activeReport.label || activeReport.sector_id} · ${activeReport.day}`),
                    ),
                    activeReport.overview ? h('div', { className: 'nr-reader-body' }, activeReport.overview) : null,
                    ...(Array.isArray(activeReport.items) ? activeReport.items : []).map((it, idx) =>
                      h('div', { key: idx, className: 'nr-row', style: { cursor: 'default' } },
                        h('div', { className: 'nr-row-top' },
                          h('strong', null, it.title || it.headline || `要点 ${idx + 1}`),
                          it.source_name || it.publisher ? h('span', { className: 'nr-badge' }, it.source_name || it.publisher) : null,
                        ),
                        it.summary || it.text ? h('div', { className: 'nr-muted', style: { fontSize: '12px' } }, it.summary || it.text) : null,
                        it.published_at || it.day ? h('div', { className: 'nr-quiet' }, `发表：${fmtTime(it.published_at || it.day)}`) : null,
                      ),
                    ),
                  ),
            ),
          ),
        )
      : null,

    // Mode 3: Personal RSS/Podcast Sources
    mode === 'sources'
      ? h('div', { className: 'nr-split' },
          h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
            h('div', { className: 'nr-card-head' },
              h('strong', null, '我的信源'),
              h('select', { className: 'nr-select', value: selectedSourceId, onChange: (e) => setSelectedSourceId(e.target.value), style: { maxWidth: '175px' } },
                ...sources.map((s) => h('option', { key: s.source_id, value: s.source_id }, s.name)),
              ),
            ),
            sourceLoading
              ? h('div', { className: 'nr-empty' }, '正在读取已保存订阅条目…')
              : filteredSubItems.length === 0
                ? h('div', { className: 'nr-empty' }, '该信源暂无可展示条目。')
                : h('div', { className: 'nr-list' },
                    ...filteredSubItems.slice(0, 60).map((it) =>
                      h('button', {
                        key: `${it.item_id}-${it.version_id}`,
                        type: 'button',
                        className: `nr-row${selectedSubItem?.item_id === it.item_id ? ' is-selected' : ''}`,
                        onClick: () => {
                          setSelectedSubItem(it)
                          setSelectedSpan(null)
                          onContextChange?.({
                            articleTitle: it.title,
                            excerpt: null,
                            selection: { kind: 'subscription', source_id: selectedSourceId, item_id: it.item_id, version_id: it.version_id },
                          })
                        },
                      },
                        h('div', { className: 'nr-row-title' }, truncate(it.title, 44)),
                        h('div', { className: 'nr-quiet' }, fmtTime(it.published_at || it.captured_at)),
                      ),
                    ),
                  ),
          ),
          h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
            !selectedSubItem
              ? h('div', { className: 'nr-empty' }, '在左侧选择一条已保存订阅内容阅读。')
              : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '9px' } },
                  h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
                    h('h2', { className: 'nr-card-title', style: { fontSize: '15.5px' } }, selectedSubItem.title),
                    h('div', { style: { display: 'flex', gap: '6px' } },
                      h('span', { className: 'nr-badge is-amber' }, selectedSubItem.feed_kind === 'podcast' ? '播客介绍（非逐字稿）' : '已保存 RSS 正文'),
                      h('button', { type: 'button', className: 'nr-btn', onClick: () => setKbPreviewOpen(true) }, '收藏到知识库'),
                    ),
                  ),
                  h('div', { className: 'nr-pills' },
                    h('span', { className: 'nr-badge is-blue' }, `发表时间：${fmtTime(selectedSubItem.published_at)}`),
                    h('span', { className: 'nr-badge' }, `采集时间：${fmtTime(selectedSubItem.captured_at)}`),
                  ),
                  selectedSpan
                    ? h('div', { className: 'nr-banner', style: { marginBottom: 0 } },
                        h('span', { className: 'nr-badge is-green' }, `已选 ${selectedSpan.text.length} 字`),
                        h('button', { type: 'button', className: 'nr-btn', onClick: () => onAskCopilot(`请核对这段订阅选段：\n「${selectedSpan.text}」`, { excerpt: selectedSpan.text }) }, '问协同'),
                        h('button', { type: 'button', className: 'nr-btn is-primary', onClick: () => setRecordOpen(true) }, '记为线索'),
                      )
                    : null,
                  recordMsg ? h('div', { className: 'nr-quiet' }, recordMsg) : null,
                  h('div', {
                    ref: readerRef,
                    className: 'nr-reader-body',
                    onMouseUp: () => captureBodySelection(activeBodyText),
                  }, activeBodyText || '（本条仅保存摘要或元数据。）'),
                ),
          ),
        )
      : null,

    // Mode 4: Full 6-step Notes -> Candidate -> Review -> Confirm / Attach loop
    mode === 'notes'
      ? h('div', { className: 'nr-split' },
          h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
            h('strong', null, `已保存线索（${filteredNotes.length}）`),
            filteredNotes.length === 0
              ? h('div', { className: 'nr-empty' }, '暂无已保存线索。在「ETF 资讯」或「我的信源」划选原句即可记为线索。')
              : h('div', { className: 'nr-list' },
                  ...filteredNotes.map((n) =>
                    h('button', {
                      key: n.id,
                      type: 'button',
                      className: `nr-row${selectedNoteId === n.id ? ' is-selected' : ''}`,
                      onClick: () => setSelectedNoteId(n.id),
                    },
                      h('div', { className: 'nr-row-top' },
                        h('span', { className: 'nr-row-title' }, truncate(n.source?.title || n.text, 34)),
                        h('span', { className: `nr-badge ${n.confirmation ? 'is-green' : n.latest_extraction ? 'is-blue' : 'is-amber'}` },
                          n.confirmation ? '已建档' : n.latest_extraction ? '已整理候选' : '待整理',
                        ),
                      ),
                      h('div', { className: 'nr-quiet' }, `${fmtTime(n.created_at)} · ${n.source_start != null ? `字符 [${n.source_start}, ${n.source_end})` : '随记'}`),
                    ),
                  ),
                ),
          ),
          h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
            !activeNote
              ? h('div', { className: 'nr-empty' }, '在左侧选择一条线索查看原文、整理候选或确认建档。')
              : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
                  h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
                    h('h2', { className: 'nr-card-title', style: { fontSize: '15px' } }, activeNote.source?.title || '个人原文线索'),
                    h('div', { style: { display: 'flex', gap: '6px' } },
                      h('span', { className: 'nr-badge is-amber' }, '个人线索不自动进入研究分母 N'),
                      h('button', { type: 'button', className: 'nr-btn is-primary', disabled: noteBusy, onClick: () => void handleExtractNote(activeNote) },
                        noteBusy ? '处理中…' : activeNote.latest_extraction ? '重新整理候选' : '✦ AI 整理候选',
                      ),
                    ),
                  ),
                  noteStatus ? h('div', { className: 'nr-banner', style: { marginBottom: 0 } }, h('span', null, noteStatus)) : null,
                  h('div', { className: 'nr-reader-body' }, activeNote.text),
                  activeNote.comment ? h('div', { className: 'nr-quiet' }, `个人随记（与原文分离）：${activeNote.comment}`) : null,

                  // Step 3 & 4: Candidate Review + Confirm to Archive
                  activeNote.latest_extraction
                    ? h('div', { className: 'nr-card', style: { background: 'var(--nr-surface-2)' } },
                        h('div', { className: 'nr-card-head' },
                          h('strong', null, `候选核对与修订（已复核 ${activeNote.candidate_review_count ?? 0} 次）`),
                          h('span', { className: 'nr-badge is-blue' }, '原句偏移锁定，修订 append-only'),
                        ),
                        h('div', { className: 'nr-kv-grid' },
                          h('div', null,
                            h('div', { className: 'nr-quiet' }, '原因 / 驱动因素'),
                            h('input', { className: 'nr-input', style: { width: '100%' }, value: reviewCause, onChange: (e) => setReviewCause(e.target.value) }),
                          ),
                          h('div', null,
                            h('div', { className: 'nr-quiet' }, '结果 / 影响变量'),
                            h('input', { className: 'nr-input', style: { width: '100%' }, value: reviewEffect, onChange: (e) => setReviewEffect(e.target.value) }),
                          ),
                          h('div', null,
                            h('div', { className: 'nr-quiet' }, '适用条件与期限限定'),
                            h('input', { className: 'nr-input', style: { width: '100%' }, value: reviewCondition, onChange: (e) => setReviewCondition(e.target.value) }),
                          ),
                        ),
                        h('div', { style: { display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' } },
                          h('input', { className: 'nr-input', style: { flex: 1, minWidth: '180px' }, placeholder: '填写复核依据（如核对原文未提裁员，保留扩张期限定）…', value: reviewReason, onChange: (e) => setReviewReason(e.target.value) }),
                          h('button', { type: 'button', className: 'nr-btn', disabled: noteBusy, onClick: () => void handleSaveCandidateReview(activeNote) }, '保存复核修订'),
                        ),
                        h('div', { style: { borderTop: '1px solid var(--nr-border)', paddingTop: '8px', display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' } },
                          h('input', { className: 'nr-input', style: { width: '130px' }, placeholder: '关联ETF如159995.SZ', value: confirmSymbol, onChange: (e) => setConfirmSymbol(e.target.value) }),
                          h('input', { className: 'nr-input', style: { flex: 1, minWidth: '160px' }, placeholder: '建档理由…', value: confirmReason, onChange: (e) => setConfirmReason(e.target.value) }),
                          h('button', { type: 'button', className: 'nr-btn is-primary', disabled: noteBusy, onClick: () => void handleConfirmNoteToArchive(activeNote) }, '确认建立叙事档案'),
                        ),
                      )
                    : null,

                  // Direct attach to existing tracked narrative (no extra model call needed)
                  watches.length > 0
                    ? h('div', { className: 'nr-card', style: { background: 'var(--nr-surface-2)' } },
                        h('strong', { style: { fontSize: '12.5px' } }, '直接补充到已有叙事档案（无需再次调用模型）'),
                        h('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', alignItems: 'center' } },
                          h('select', { className: 'nr-select', value: attachWatchId, onChange: (e) => setAttachWatchId(e.target.value), style: { maxWidth: '220px' } },
                            ...watches.map((w) => h('option', { key: w.id, value: w.id }, `${w.title} (v${w.revision})`)),
                          ),
                          h('select', { className: 'nr-select', value: attachTag, onChange: (e) => setAttachTag(e.target.value) },
                            h('option', { value: 'support' }, '个人标签：支持'),
                            h('option', { value: 'counterargument' }, '个人标签：反例'),
                            h('option', { value: 'conditional' }, '个人标签：条件限定'),
                            h('option', { value: 'related' }, '个人标签：相关背景'),
                            h('option', { value: 'undetermined' }, '个人标签：待定'),
                          ),
                          h('input', { className: 'nr-input', style: { flex: 1, minWidth: '140px' }, placeholder: '补充判断依据…', value: attachReason, onChange: (e) => setAttachReason(e.target.value) }),
                          h('button', { type: 'button', className: 'nr-btn', disabled: noteBusy, onClick: () => void handleAttachToWatch(activeNote) }, '确认挂载'),
                        ),
                      )
                    : null,
                ),
          ),
        )
      : null,

    // Explicit confirmation modal for recording a selected passage
    recordOpen && selectedSpan
      ? h('div', { className: 'nr-modal-backdrop', onClick: () => setRecordOpen(false) },
          h('div', { className: 'nr-modal', onClick: (e) => e.stopPropagation() },
            h('div', { className: 'nr-card-head' },
              h('h3', { className: 'nr-card-title' }, '确认保存原文选段为线索'),
              h('button', { type: 'button', className: 'nr-btn', onClick: () => setRecordOpen(false) }, '取消'),
            ),
            h('div', { className: 'nr-quiet' }, `Unicode 字符偏移：[${selectedSpan.start}, ${selectedSpan.end}) · 个人随记与原文选段分开留存，不自动计入正式研究分母 N。`),
            h('div', { className: 'nr-reader-body', style: { maxHeight: '160px', overflowY: 'auto' } }, selectedSpan.text),
            h('textarea', { className: 'nr-textarea', placeholder: '可选：补充你的个人解释或待复核备注…', value: recordComment, onChange: (e) => setRecordComment(e.target.value) }),
            h('div', { style: { display: 'flex', justifyContent: 'flex-end', gap: '8px' } },
              h('button', { type: 'button', className: 'nr-btn', onClick: () => setRecordOpen(false) }, '取消'),
              h('button', { type: 'button', className: 'nr-btn is-primary', disabled: recordBusy, onClick: () => void handleConfirmRecord() }, recordBusy ? '保存中…' : '确认保存线索'),
            ),
          ),
        )
      : null,

    // Explicit preview & confirmation modal for saving current article to Knowledge Base
    kbPreviewOpen
      ? h('div', { className: 'nr-modal-backdrop', onClick: () => setKbPreviewOpen(false) },
          h('div', { className: 'nr-modal', onClick: (e) => e.stopPropagation() },
            h('div', { className: 'nr-card-head' },
              h('h3', { className: 'nr-card-title' }, '预览并确认收藏到知识库'),
              h('button', { type: 'button', className: 'nr-btn', onClick: () => setKbPreviewOpen(false) }, '取消'),
            ),
            h('div', { className: 'nr-muted' }, `将保存当前已校验原文：「${mode === 'etf-news' ? docDetail?.title : selectedSubItem?.title}」`),
            h('label', { style: { display: 'flex', alignItems: 'center', gap: '8px', cursor: 'pointer' } },
              h('input', { type: 'checkbox', checked: kbUseAgent, onChange: (e) => setKbUseAgent(e.target.checked) }),
              h('span', null, '允许 DeepSeek 协同在后续问答中检索此条（取消勾选则「仅供我阅读」）'),
            ),
            h('input', { className: 'nr-input', style: { width: '100%' }, placeholder: '可选标签（用逗号或空格分隔，如 半导体, 供需）…', value: kbTags, onChange: (e) => setKbTags(e.target.value) }),
            h('div', { style: { display: 'flex', justifyContent: 'flex-end', gap: '8px' } },
              h('button', { type: 'button', className: 'nr-btn', onClick: () => setKbPreviewOpen(false) }, '取消'),
              h('button', { type: 'button', className: 'nr-btn is-primary', disabled: kbBusy, onClick: () => void handleSaveToKnowledge() }, kbBusy ? '收藏中…' : '确认收藏'),
            ),
          ),
        )
      : null,

    // ETF Daily Generation & Settings Modal
    etfDailyModalTab
      ? h(EtfDailyModal, {
          profiles: sectorCatalogue?.watch_profiles || sectorCatalogue?.profiles || [],
          initialTab: etfDailyModalTab,
          onClose: () => setEtfDailyModalTab(null),
          onGenerated: async (newRunId) => {
            await onReloadCatalogue?.()
            if (newRunId) setSelectedRunId(newRunId)
          },
          onSettingsSaved: async () => {
            await onReloadSettings?.()
          },
        })
      : null,

    // Personal Subscription Daily/Weekly Brief Modal
    subBriefModalOpen
      ? h(SubscriptionBriefModal, { onClose: () => setSubBriefModalOpen(false) })
      : null,
  )
  }
}
