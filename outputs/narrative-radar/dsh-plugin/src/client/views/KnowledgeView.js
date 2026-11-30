import { apiPost, fmtTime, truncate } from '../api.js'

export function KnowledgeView(React, props) {
  const h = React.createElement
  const { useState, useEffect } = React
  const {
    knowledgeList,
    knowledgeState,
    searchText,
    onReloadKnowledge,
    onContextChange,
    onAskCopilot,
  } = props

  const items = Array.isArray(knowledgeList?.items) ? knowledgeList.items : []
  const [filterMode, setFilterMode] = useState('all')
  const [selectedId, setSelectedId] = useState(() => items[0]?.id || '')
  const [doc, setDoc] = useState(null)
  const [docLoading, setDocLoading] = useState(false)
  const [updating, setUpdating] = useState(false)
  const [msg, setMsg] = useState('')

  useEffect(() => {
    if (!selectedId && items[0]?.id) setSelectedId(items[0].id)
  }, [items.length])

  useEffect(() => {
    if (!selectedId) return
    let cancelled = false
    setDocLoading(true)
    setMsg('')
    apiPost('/api/knowledge/document', { id: selectedId })
      .then((res) => {
        if (cancelled) return
        const d = res?.document || res || null
        setDoc(d)
        if (d) {
          onContextChange?.({
            articleTitle: d.title,
            selection: { kind: 'knowledge', id: selectedId },
          })
        }
      })
      .catch(() => { if (!cancelled) setDoc(null) })
      .finally(() => { if (!cancelled) setDocLoading(false) })
    return () => { cancelled = true }
  }, [selectedId])

  async function toggleUseAgent(item) {
    if (updating) return
    setUpdating(true)
    setMsg('')
    try {
      await apiPost('/api/knowledge/update', {
        id: item.id,
        changes: { use_agent: !item.use_agent },
        expected_revision: item.settings_revision ?? knowledgeState?.revision,
      })
      setMsg(!item.use_agent ? '已开启助手检索权限（后续协同问答可引用此条）。' : '已设为「仅供我阅读」（后续协同检索将严格排除此条）。')
      await onReloadKnowledge?.()
    } catch (err) {
      setMsg(`更新权限失败：${err?.message || '版本冲突或网络错误'}`)
    } finally {
      setUpdating(false)
    }
  }

  const q = String(searchText || '').trim().toLowerCase()
  const filtered = items.filter((it) => {
    if (filterMode === 'agent' && !it.use_agent) return false
    if (filterMode === 'private' && it.use_agent) return false
    if (!q) return true
    return `${it.title || ''} ${it.source_name || ''} ${(it.tags || []).join(' ')}`.toLowerCase().includes(q)
  })

  const selectedMeta = items.find((it) => it.id === selectedId) || null

  return h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px', height: '100%' } },
    h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
      h('div', { className: 'nr-pills' },
        h('span', { className: 'nr-badge is-green' }, `${knowledgeState?.count ?? items.length} 份在库资料`),
        h('span', { className: 'nr-badge is-blue' }, `${knowledgeState?.agent_enabled_count ?? 0} 份允许助手检索`),
        h('span', { className: 'nr-badge' }, `权限版本 v${knowledgeState?.revision ?? '—'}`),
      ),
      h('div', { className: 'nr-pills' },
        ...[
          { id: 'all', label: '全部' },
          { id: 'agent', label: '助手可检索' },
          { id: 'private', label: '仅供我阅读' },
        ].map((f) =>
          h('button', {
            key: f.id,
            type: 'button',
            className: `nr-pill${filterMode === f.id ? ' is-active' : ''}`,
            onClick: () => setFilterMode(f.id),
          }, f.label),
        ),
      ),
    ),

    h('div', { className: 'nr-split' },
      h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
        filtered.length === 0
          ? h('div', { className: 'nr-empty' }, '当前筛选下没有知识库条目。')
          : h('div', { className: 'nr-list' },
              ...filtered.map((it) =>
                h('button', {
                  key: it.id,
                  type: 'button',
                  className: `nr-row${selectedId === it.id ? ' is-selected' : ''}`,
                  onClick: () => setSelectedId(it.id),
                },
                  h('div', { className: 'nr-row-top' },
                    h('span', { className: 'nr-row-title' }, truncate(it.title, 42)),
                    h('span', { className: `nr-badge ${it.use_agent ? 'is-green' : 'is-amber'}` }, it.use_agent ? '助手可检索' : '仅供我阅读'),
                  ),
                  h('div', { className: 'nr-quiet' }, `${it.source_name || '个人收藏'} · ${fmtTime(it.saved_at || it.created_at)}`),
                ),
              ),
            ),
      ),
      h('section', { className: 'nr-card', style: { overflowY: 'auto' } },
        docLoading
          ? h('div', { className: 'nr-empty' }, '正在加载知识库原文…')
          : !selectedMeta
            ? h('div', { className: 'nr-empty' }, '在左侧选择一条收藏查看内容与助手引用权限。')
            : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
                h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
                  h('h2', { className: 'nr-card-title', style: { fontSize: '16px' } }, selectedMeta.title),
                  h('div', { style: { display: 'flex', gap: '6px' } },
                    h('button', {
                      type: 'button',
                      className: `nr-btn ${selectedMeta.use_agent ? '' : 'is-primary'}`,
                      disabled: updating,
                      onClick: () => void toggleUseAgent(selectedMeta),
                    }, updating ? '更新中…' : selectedMeta.use_agent ? '改为仅供我阅读' : '允许助手检索'),
                    h('button', {
                      type: 'button',
                      className: 'nr-btn',
                      onClick: () => onAskCopilot(`请仅在已授权范围内参考「${selectedMeta.title}」回答我的问题。`, { articleTitle: selectedMeta.title }),
                    }, '问协同'),
                  ),
                ),
                h('div', { className: 'nr-pills' },
                  h('span', { className: `nr-badge ${selectedMeta.use_agent ? 'is-green' : 'is-amber'}` }, selectedMeta.use_agent ? '助手可检索' : '仅供我阅读（检索排除）'),
                  h('span', { className: 'nr-badge' }, `来源：${selectedMeta.source_name || '个人资料'}`),
                  h('span', { className: 'nr-badge' }, `收藏于：${fmtTime(selectedMeta.saved_at)}`),
                  ...(selectedMeta.tags || []).map((tag) => h('span', { key: tag, className: 'nr-badge is-blue' }, `#${tag}`)),
                ),
                msg ? h('div', { className: 'nr-quiet' }, msg) : null,
                h('div', { className: 'nr-reader-body' }, doc?.body || doc?.text || selectedMeta.preview || '（无正文预览）'),
              ),
      ),
    ),
  )
}
