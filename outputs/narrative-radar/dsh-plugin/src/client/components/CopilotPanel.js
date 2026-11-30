import { apiGet, apiPost, createRequestId, truncate } from '../api.js'

const PAGE_LABELS = {
  overview: '今日首页',
  discovery: '叙事发现',
  tracking: '叙事跟踪',
  etfs: '我的ETF',
  knowledge: '知识库',
  settings: '设置',
}

const WELCOME_MSG = {
  id: 'welcome',
  role: 'assistant',
  text: '我能看到你当前的页面、原文选段、叙事档案和 ETF 观察。回答严格基于本机已保存资料与知识库授权范围；凡是写入线索、收藏知识库或修改权限的操作，都会先给出预览卡片，等你确认后才执行。',
}

function buildQuickPrompts(context) {
  switch (context.page) {
    case 'discovery':
      return [
        '提炼当前文章里的核心因果解释与适用条件',
        '把当前文章收藏到知识库（先预览）',
        context.excerpt ? '把当前选段保存为待复核线索（先预览）' : '检查当前材料是否存在转述与作者立场混淆',
      ]
    case 'tracking':
      return [
        '梳理当前叙事的支持材料、反例与缺口',
        '对照不同平台对这条命题的立场与覆盖差异',
        '检查当前证据是否存在时间口径或样本边界限制',
      ]
    case 'etfs':
      return [
        `核对 ${context.etfLabel || '当前标的'} 持仓公司在原文中的真实语境`,
        '解读当前五日预测实验的历史回放误差与基线对照',
        '说明当前行情窗口与叙事时间轴的先后关系',
      ]
    case 'knowledge':
      return [
        '基于当前允许助手检索的知识库条目总结核心观点',
        '列出已收藏但尚未允许助手引用的条目范围',
      ]
    default:
      return [
        '总结今日叙事动态中最值得核对的变化',
        '对照已跟踪叙事与自选 ETF 的近期观察缺口',
        '说明历史回放与前瞻冻结在预测实验中的边界',
      ]
  }
}

function detectPreviewAction(question, context, dismissedKeys) {
  const q = question.trim()
  const activeSel = dismissedKeys.article ? null : context.selection
  if ((q.includes('收藏到知识库') || q.includes('加入知识库')) && activeSel && (activeSel.kind === 'sector_news' || activeSel.kind === 'subscription')) {
    return {
      kind: 'save_knowledge',
      title: '预览：将当前已校验文章收藏到知识库',
      detail: `文章：「${context.articleTitle || '当前阅读条目'}」\n权限默认：允许助手检索（可随时在知识库改为仅供我阅读）`,
      payload: { selection: activeSel, tags: [], use_agent: true },
    }
  }
  if ((q.includes('保存为待复核线索') || q.startsWith('/record')) && !dismissedKeys.excerpt && context.excerpt && activeSel) {
    return {
      kind: 'save_note',
      title: '预览：保存当前选段为个人待复核线索',
      detail: `原文选段（${context.excerpt.length} 字）：「${truncate(context.excerpt, 120)}」\n边界：不自动进入正式研究分母 N。`,
      payload: {
        kind: 'excerpt',
        text: context.excerpt,
        comment: '',
        selection: activeSel,
        source_start: 0,
        source_end: context.excerpt.length,
        playback_seconds: null,
      },
    }
  }
  return null
}

export function CopilotPanel(React, props) {
  const h = React.createElement
  const { useState, useRef, useEffect } = React
  const {
    context,
    dismissedKeys,
    onDismissContextKey,
    onRestoreContextKeys,
    draft,
    onDraftChange,
    onClose,
    openMainSession,
    onJumpCitation,
    onAfterWrite,
  } = props

  const [messages, setMessages] = useState([WELCOME_MSG])
  const [busy, setBusy] = useState(false)
  const [statusText, setStatusText] = useState('')
  const [lastJobId, setLastJobId] = useState(null)
  const [lastSelectionKey, setLastSelectionKey] = useState('')
  const [confirmBusyId, setConfirmBusyId] = useState('')
  const listRef = useRef(null)

  useEffect(() => {
    if (listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight
    }
  }, [messages, busy])

  const pills = []
  if (!dismissedKeys.page) pills.push({ key: 'page', label: `页面 ${PAGE_LABELS[context.page] || context.page}` })
  if (context.etfSymbol && !dismissedKeys.etf) pills.push({ key: 'etf', label: `标的 ${context.etfLabel || context.etfSymbol}` })
  if (context.watchTitle && !dismissedKeys.watch) pills.push({ key: 'watch', label: `叙事 ${truncate(context.watchTitle, 16)}` })
  if (context.articleTitle && !dismissedKeys.article) pills.push({ key: 'article', label: `文章 ${truncate(context.articleTitle, 16)}` })
  if (context.excerpt && !dismissedKeys.excerpt) pills.push({ key: 'excerpt', label: `选段 ${context.excerpt.length} 字` })
  if (context.forecastDay && !dismissedKeys.forecastDay) pills.push({ key: 'forecastDay', label: `预测日 ${context.forecastDay}` })

  const quickPrompts = buildQuickPrompts(context)

  function handleResetTopic() {
    setMessages([WELCOME_MSG])
    setLastJobId(null)
    setLastSelectionKey('')
    setStatusText('')
  }

  async function handleConfirmPreview(msgId, preview) {
    if (confirmBusyId) return
    setConfirmBusyId(msgId)
    try {
      if (preview.kind === 'save_knowledge') {
        await apiPost('/api/knowledge/save', preview.payload)
      } else if (preview.kind === 'save_note') {
        await apiPost('/api/notes/create', preview.payload)
      }
      setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, previewState: 'confirmed' } : m)))
      await onAfterWrite?.(preview.kind)
    } catch (err) {
      setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, previewState: `error:${err?.message || '执行失败'}` } : m)))
    } finally {
      setConfirmBusyId('')
    }
  }

  function handleCancelPreview(msgId) {
    setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, previewState: 'cancelled' } : m)))
  }

  async function handleSend() {
    const question = String(draft || '').trim()
    if (!question || busy) return
    onDraftChange('')
    const userMsg = { id: createRequestId('u'), role: 'user', text: question }
    setMessages((prev) => [...prev, userMsg])

    // If user requested a data-mutating action, always show Preview + Confirm card first!
    const preview = detectPreviewAction(question, context, dismissedKeys)
    if (preview) {
      setMessages((prev) => [...prev, {
        id: createRequestId('p'),
        role: 'assistant',
        text: '该操作会修改你的本机研究资料，已为你生成操作预览，确认后才会执行：',
        preview,
        previewState: 'pending',
      }])
      return
    }

    setBusy(true)
    setStatusText('正在通过受控 Harness 检索并核对出处…')

    try {
      const actionContext = {
        page: context.page,
        symbol: dismissedKeys.etf ? null : context.etfSymbol || null,
        watch_id: dismissedKeys.watch ? null : context.watchId || null,
        selection: dismissedKeys.article ? null : context.selection || null,
      }

      if (question.startsWith('/record') || question.startsWith('记录')) {
        const actRes = await apiPost('/api/agent/act', {
          request_id: createRequestId('act'),
          message: question,
          context: actionContext,
        }, { timeoutMs: 25000 })
        const replyText = actRes?.message || actRes?.summary || JSON.stringify(actRes, null, 2)
        setMessages((prev) => [...prev, { id: createRequestId('a'), role: 'assistant', text: replyText }])
        setStatusText('')
        setBusy(false)
        return
      }

      const [summaryRes, kbStateRes] = await Promise.all([
        apiGet('/api/catalog/summary', { timeoutMs: 45000 }),
        apiGet('/api/knowledge/state', { timeoutMs: 45000 }).catch(() => null),
      ])
      const expectedRevision = summaryRes?.revision
      const expectedDatasetId = summaryRes?.scope?.dataset_id
      const kbRevision = kbStateRes?.revision
      const useKnowledge = Number.isInteger(kbRevision)

      // Strictly normalize selection to backend/product/chat.py validate_selection contract
      let selection = { kind: 'workspace', id: 'workspace' }
      const rawSel = dismissedKeys.article ? null : context.selection
      if (!dismissedKeys.etf && context.etfSymbol && (context.etfSymbol === '159995.SZ' || context.etfSymbol === '510300.SH') && context.page === 'etfs') {
        selection = { kind: 'etf', id: context.etfSymbol }
      } else if (rawSel && typeof rawSel === 'object' && rawSel.kind && rawSel.id) {
        if (rawSel.kind === 'workspace' && rawSel.id === 'workspace') {
          selection = { kind: 'workspace', id: 'workspace' }
        } else if (rawSel.kind === 'etf' && (rawSel.id === '159995.SZ' || rawSel.id === '510300.SH')) {
          selection = { kind: 'etf', id: rawSel.id }
        } else if (rawSel.kind === 'narrative' && Array.isArray(summaryRes?.records) && summaryRes.records.some((r) => r.narrative_id === rawSel.id)) {
          selection = { kind: 'narrative', id: rawSel.id }
        } else if (rawSel.kind === 'candidate' && Array.isArray(summaryRes?.candidates) && summaryRes.candidates.some((c) => c.candidate_id === rawSel.id)) {
          selection = { kind: 'candidate', id: rawSel.id }
        }
      }

      const selKey = `${selection.kind}:${selection.id}:rev${expectedRevision}:kb${useKnowledge ? kbRevision : 'off'}`
      const payload = {
        selection,
        action: 'research',
        question: question.slice(0, 1000),
        expected_revision: expectedRevision,
        expected_dataset_id: expectedDatasetId,
        use_knowledge: useKnowledge,
      }
      if (useKnowledge) payload.expected_knowledge_revision = kbRevision
      if (lastJobId && lastSelectionKey === selKey) payload.parent_job_id = lastJobId
      if (selection.kind === 'workspace' && !dismissedKeys.excerpt && context.readingSelection) {
        payload.reading_selection = context.readingSelection
      }

      const runRes = await apiPost('/api/chat/run', payload, { timeoutMs: 45000 })
      const jobId = runRes?.job?.job_id || runRes?.job_id
      if (!jobId) {
        const direct = runRes?.answer?.answer_chinese || runRes?.answer?.text || runRes?.message || '已收到响应，但未返回任务编号。'
        setMessages((prev) => [...prev, { id: createRequestId('a'), role: 'assistant', text: direct }])
        setStatusText('')
        setBusy(false)
        return
      }

      const deadline = Date.now() + 180000
      let finalJob = runRes?.job || null
      let pollErrors = 0
      while (Date.now() < deadline) {
        try {
          const polled = await apiPost('/api/chat/job', { job_id: jobId }, { timeoutMs: 45000 })
          pollErrors = 0
          finalJob = polled?.job || polled
          const st = finalJob?.status
          if (st === 'completed' || st === 'done' || st === 'failed' || st === 'error') break
          setStatusText(`模型检索与核对中（状态：${st === 'running' ? '分析中' : (st || '运行中')}）…`)
        } catch (pollErr) {
          pollErrors += 1
          if (pollErrors >= 4) throw pollErr
          setStatusText(`模型正在后台分析，等待状态回传（重试 ${pollErrors}/3）…`)
        }
        await new Promise((r) => setTimeout(r, 1800))
      }

      if (finalJob?.status === 'failed' || finalJob?.status === 'error') {
        const errCode = finalJob?.error_type ? `（${finalJob.error_type}）` : ''
        throw new Error(finalJob?.error || `研究助手执行失败${errCode}，请稍后重试。`)
      }
      if (finalJob?.status !== 'completed' && finalJob?.status !== 'done') {
        throw new Error('模型分析超时，请稍后再试或简化问题。')
      }

      setLastJobId(jobId)
      setLastSelectionKey(selKey)
      const answerObj = finalJob?.result?.answer || finalJob?.answer || finalJob?.result || {}
      const mainText = answerObj?.answer_chinese || answerObj?.summary || answerObj?.text || answerObj?.answer_raw || finalJob?.answer_text || '任务已完成，但未返回正文。'
      const limits = Array.isArray(answerObj?.limitations) && answerObj.limitations.length
        ? `\n\n【研究边界】\n${answerObj.limitations.map((item) => `• ${item}`).join('\n')}`
        : ''
      const text = mainText + limits
      const citations = Array.isArray(answerObj?.citations) ? answerObj.citations : []
      setMessages((prev) => [...prev, {
        id: createRequestId('a'),
        role: 'assistant',
        text,
        citations,
      }])
      setStatusText('')
    } catch (err) {
      setMessages((prev) => [...prev, {
        id: createRequestId('e'),
        role: 'assistant',
        text: `未能完成本次协同回答：${err?.message || '未知错误'}。\n提示：你也可以点击右上角「转主会话」，直接用 DeepSeek Harness 客户端当前模型继续分析。`,
      }])
      setStatusText('')
    } finally {
      setBusy(false)
    }
  }

  function handleHandoffToMainSession() {
    if (typeof openMainSession !== 'function') return
    const ctxLine = pills.map((p) => p.label).join(' | ')
    const q = String(draft || '').trim()
    const prompt = [
      `[来自叙事雷达工作台] ${ctxLine}`,
      context.excerpt && !dismissedKeys.excerpt ? `原文选段：${truncate(context.excerpt, 400)}` : '',
      q || '请结合上述工作台上下文协助分析，并严格区分原文事实、作者立场与研究边界。',
    ].filter(Boolean).join('\n')
    openMainSession(prompt)
  }

  return h('aside', { className: 'nr-copilot', 'aria-label': 'DeepSeek 协同面板' },
    h('div', { className: 'nr-copilot-head' },
      h('div', { style: { display: 'flex', alignItems: 'center', gap: '5px' } },
        h('strong', { style: { fontSize: '13px' } }, '✦ DeepSeek 协同'),
        h('span', { className: 'nr-badge is-amber' }, '协同'),
      ),
      h('div', { style: { display: 'flex', alignItems: 'center', gap: '4px' } },
        h('button', {
          type: 'button',
          className: 'nr-btn',
          style: { height: '23px', padding: '0 6px', fontSize: '11px' },
          title: '清空当前对话，开始新话题',
          onClick: handleResetTopic,
        }, '新话题'),
        typeof openMainSession === 'function'
          ? h('button', {
              type: 'button',
              className: 'nr-btn',
              style: { height: '23px', padding: '0 6px', fontSize: '11px' },
              title: '带着当前上下文切到 DeepSeek Harness 主会话',
              onClick: handleHandoffToMainSession,
            }, '转主会话')
          : null,
        h('button', {
          type: 'button',
          className: 'nr-btn',
          style: { height: '23px', width: '23px', padding: 0 },
          'aria-label': '关闭协同面板',
          onClick: onClose,
        }, '×'),
      ),
    ),
    h('div', { className: 'nr-copilot-ctx' },
      ...pills.map((p) =>
        h('span', { key: p.key, className: 'nr-ctx-pill' },
          h('span', null, p.label),
          h('button', { type: 'button', 'aria-label': `移除上下文 ${p.label}`, onClick: () => onDismissContextKey(p.key) }, '×'),
        ),
      ),
      Object.keys(dismissedKeys).length > 0
        ? h('button', { type: 'button', className: 'nr-btn', style: { height: '20px', padding: '0 6px', fontSize: '11px' }, onClick: onRestoreContextKeys }, '恢复上下文')
        : null,
    ),
    h('div', { className: 'nr-copilot-messages', ref: listRef },
      ...messages.map((m) =>
        h('div', { key: m.id, className: `nr-msg ${m.role === 'user' ? 'is-user' : 'is-assistant'}` },
          h('div', null, m.text),
          m.preview
            ? h('div', { className: 'nr-preview-card' },
                h('strong', { style: { fontSize: '12px' } }, m.preview.title),
                h('div', { className: 'nr-quiet' }, m.preview.detail),
                m.previewState === 'pending'
                  ? h('div', { style: { display: 'flex', gap: '6px', justifyContent: 'flex-end' } },
                      h('button', { type: 'button', className: 'nr-btn', onClick: () => handleCancelPreview(m.id) }, '取消'),
                      h('button', {
                        type: 'button',
                        className: 'nr-btn is-primary',
                        disabled: confirmBusyId === m.id,
                        onClick: () => void handleConfirmPreview(m.id, m.preview),
                      }, confirmBusyId === m.id ? '执行中…' : '确认执行'),
                    )
                  : m.previewState === 'confirmed'
                    ? h('span', { className: 'nr-badge is-green' }, '✓ 已按预览确认写入')
                    : m.previewState === 'cancelled'
                      ? h('span', { className: 'nr-badge' }, '已取消，未修改数据')
                      : h('span', { className: 'nr-badge is-red' }, String(m.previewState || '').replace(/^error:/, '')),
              )
            : null,
          Array.isArray(m.citations) && m.citations.length > 0
            ? h('div', { className: 'nr-pills', style: { marginTop: '8px' } },
                ...m.citations.slice(0, 6).map((c, i) =>
                  h('button', {
                    key: i,
                    type: 'button',
                    className: 'nr-pill',
                    onClick: () => onJumpCitation?.(c),
                  }, `出处 ${i + 1}：${truncate(c.title || c.source_name || c.doc_id || '定位原文', 20)}`),
                ),
              )
            : null,
        ),
      ),
      statusText ? h('div', { className: 'nr-quiet', style: { padding: '4px 2px' } }, statusText) : null,
    ),
    h('div', { className: 'nr-copilot-foot' },
      h('div', { className: 'nr-prompt-chips', 'aria-label': '推荐问题（点击仅预填输入框）' },
        ...quickPrompts.map((p, idx) =>
          h('button', {
            key: idx,
            type: 'button',
            className: 'nr-chip',
            title: '点击预填到输入框，由你决定是否发送',
            onClick: () => onDraftChange(p),
          }, p),
        ),
      ),
      h('div', { className: 'nr-composer' },
        h('textarea', {
          value: draft,
          placeholder: '说说你想核对什么，Enter 发送，Shift+Enter 换行',
          disabled: busy,
          onChange: (e) => onDraftChange(e.target.value),
          onKeyDown: (e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void handleSend()
            }
          },
        }),
        h('button', {
          type: 'button',
          className: 'nr-btn is-primary',
          style: { height: '34px', padding: '0 12px' },
          disabled: busy || !String(draft || '').trim(),
          onClick: () => void handleSend(),
        }, busy ? '…' : '↑'),
      ),
    ),
  )
}
