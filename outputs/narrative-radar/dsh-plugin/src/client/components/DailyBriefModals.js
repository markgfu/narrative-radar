import { apiGet, apiPost, createRequestId, fmtTime, truncate, zhLabel } from '../api.js'

export function createEtfDailyModal(React) {
  const h = React.createElement
  const { useState, useEffect } = React

  return function EtfDailyModal(props) {
    const {
      profiles,
      initialTab = 'generate',
      onClose,
      onGenerated,
      onSettingsSaved,
    } = props

    const profileList = Array.isArray(profiles) && profiles.length > 0
      ? profiles
      : [{ sector_id: 'semiconductor', symbol: '159995.SZ', label: '芯片ETF华夏' }]

    const [tab, setTab] = useState(initialTab)
    const [sectorId, setSectorId] = useState(profileList[0].sector_id)
    const [statusData, setStatusData] = useState(null)
    const [settingsData, setSettingsData] = useState(null)
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState('')

    // Generation state
    const [confirmArmed, setConfirmArmed] = useState(false)
    const [genBusy, setGenBusy] = useState(false)
    const [genJob, setGenJob] = useState(null)
    const [genMsg, setGenMsg] = useState('')

    // Channel materials viewer
    const [chanData, setChanData] = useState(null)
    const [chanLoading, setChanLoading] = useState(false)

    // Settings editor state
    const [queriesDraft, setQueriesDraft] = useState([])
    const [newQueryText, setNewQueryText] = useState('')
    const [newQueryLang, setNewQueryLang] = useState('zh')
    const [methodsDraft, setMethodsDraft] = useState([])
    const [saveBusy, setSaveBusy] = useState(false)
    const [saveMsg, setSaveMsg] = useState('')

    async function loadSector(sid) {
      setLoading(true)
      setError('')
      setChanData(null)
      setConfirmArmed(false)
      try {
        const [st, cfg] = await Promise.all([
          apiGet(`/api/sector-news/online/status?sector_id=${encodeURIComponent(sid)}`),
          apiGet(`/api/sector-news/settings?sector_id=${encodeURIComponent(sid)}`),
        ])
        setStatusData(st)
        const s = cfg?.settings || null
        setSettingsData(s)
        setQueriesDraft(Array.isArray(s?.queries) ? s.queries.map((q) => (typeof q === 'string' ? { query: q, language: 'zh', enabled: true } : { ...q })) : [])
        const rawChannels = Array.isArray(s?.collection_channels?.methods) ? s.collection_channels.methods : []
        setMethodsDraft(Array.isArray(s?.method_ids) ? [...s.method_ids] : rawChannels.filter((c) => c?.default_selected === true).map((c) => c.id))
        setGenJob(st?.latest_job || null)
      } catch (err) {
        setError(err?.message || '读取 ETF 日报状态与配置失败')
      } finally {
        setLoading(false)
      }
    }

    useEffect(() => {
      if (sectorId) void loadSector(sectorId)
    }, [sectorId])

    async function handleStartDaily() {
      if (genBusy) return
      setGenBusy(true)
      setGenMsg('正在提交本机 ETF 日报生成任务…')
      setConfirmArmed(false)
      try {
        const payload = {
          sector_id: sectorId,
          request_id: createRequestId('daily'),
        }
        const hash = settingsData?.settings_hash || statusData?.news_setup?.settings_hash
        if (hash) payload.settings_hash = hash
        const res = await apiPost('/api/sector-news/online/start', payload, { timeoutMs: 30000 })
        let job = res?.job || null
        setGenJob(job)
        const jobId = job?.job_id
        if (jobId) {
          const deadline = Date.now() + 240000
          while (Date.now() < deadline) {
            const polled = await apiPost('/api/sector-news/online/job', { job_id: jobId }, { timeoutMs: 15000 })
            job = polled?.job || job
            setGenJob(job)
            setGenMsg(`任务进度：${job?.stage || job?.status || '执行中'}${job?.message ? ` · ${job.message}` : ''}`)
            if (['completed', 'done', 'failed', 'error'].includes(job?.status)) break
            await new Promise((r) => setTimeout(r, 2000))
          }
        }
        if (job?.status === 'failed' || job?.status === 'error') {
          throw new Error(job?.error || job?.message || '日报生成未完成')
        }
        setGenMsg('今日 ETF 日报已生成并入库，可立即查看最新批次。')
        await onGenerated?.(job?.run_id)
      } catch (err) {
        setGenMsg(`生成中止：${err?.message || '请先确认信源与检索词配置'}`)
      } finally {
        setGenBusy(false)
      }
    }

    async function handleLoadChannelMaterials() {
      const jid = genJob?.job_id || statusData?.latest_job?.job_id
      if (!jid || chanLoading) return
      setChanLoading(true)
      try {
        const res = await apiGet(`/api/sector-news/channel-materials?job_id=${encodeURIComponent(jid)}`)
        setChanData(res?.collection || res)
      } catch (err) {
        setChanData({ error: err?.message || '暂无可回读的补充渠道材料' })
      } finally {
        setChanLoading(false)
      }
    }

    async function handleSaveSettings() {
      if (saveBusy || !settingsData) return
      setSaveBusy(true)
      setSaveMsg('')
      try {
        const res = await apiPost('/api/sector-news/settings/save', {
          sector_id: sectorId,
          expected_revision: settingsData.revision ?? 0,
          source_list_id: settingsData.source_list_id,
          source_list_revision: settingsData.source_list_revision,
          profile_hash: settingsData.profile_hash,
          queries: queriesDraft,
          method_ids: methodsDraft,
        })
        setSettingsData(res?.settings || settingsData)
        setSaveMsg('已保存并冻结新版日报检索词与补充渠道配置（未触发外部采集）。')
        await loadSector(sectorId)
        await onSettingsSaved?.()
      } catch (err) {
        setSaveMsg(`保存配置失败：${err?.message || '请检查版本冲突或检索词上限'}`)
      } finally {
        setSaveBusy(false)
      }
    }

    const activeList = Array.isArray(settingsData?.source_lists) ? settingsData.source_lists[0] : null
    const allSources = Array.isArray(activeList?.sources) ? activeList.sources : []
    const enabledCount = allSources.filter((s) => s.enabled).length
    const channels = Array.isArray(settingsData?.collection_channels?.methods)
      ? settingsData.collection_channels.methods
      : (Array.isArray(settingsData?.collection_channels) ? settingsData.collection_channels : [])
    const legacyChannels = channels.filter((ch) => !String(ch?.id || '').endsWith('_opencli'))
    const opencliChannels = channels.filter((ch) => String(ch?.id || '').endsWith('_opencli'))

    return h('div', { className: 'nr-modal-backdrop', onClick: onClose },
      h('div', { className: 'nr-modal', style: { width: 'min(820px, 100%)' }, onClick: (e) => e.stopPropagation() },
        h('div', { className: 'nr-card-head', style: { flexWrap: 'wrap' } },
          h('div', { style: { display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' } },
            h('h3', { className: 'nr-card-title' }, 'ETF 资讯日报中心'),
            h('select', { className: 'nr-select', value: sectorId, onChange: (e) => setSectorId(e.target.value) },
              ...profileList.map((p) => h('option', { key: p.sector_id, value: p.sector_id }, `${p.label || p.symbol} (${p.symbol || p.sector_id})`)),
            ),
          ),
          h('button', { type: 'button', className: 'nr-btn', onClick: onClose }, '关闭'),
        ),

        h('div', { className: 'nr-pills', style: { borderBottom: '1px solid var(--nr-border)', paddingBottom: '8px' } },
          h('button', { type: 'button', className: `nr-pill${tab === 'generate' ? ' is-active' : ''}`, onClick: () => setTab('generate') }, '手动生成今日日报'),
          h('button', { type: 'button', className: `nr-pill${tab === 'settings' ? ' is-active' : ''}`, onClick: () => setTab('settings') }, `检索词与渠道配置（${queriesDraft.length}）`),
        ),

        loading
          ? h('div', { className: 'nr-empty' }, '正在读取当前标的日报状态与冻结配置…')
          : error
            ? h('div', { className: 'nr-empty' }, error)
            : tab === 'generate'
              ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
                  h('div', { className: 'nr-kv-grid' },
                    h('div', { className: 'nr-kv' }, h('small', null, '模型与搜索通道'), h('strong', null, `${statusData?.model || 'deepseek-flash'} · ${statusData?.configured ? '已配置' : '未配置'}`)),
                    h('div', { className: 'nr-kv' }, h('small', null, '信源清单与检索词'), h('strong', null, `${enabledCount}/${allSources.length} 信源 · ${queriesDraft.filter((q) => q.enabled !== false).length} 条启用词`)),
                    h('div', { className: 'nr-kv' }, h('small', null, '配置确认状态'), h('strong', null, statusData?.news_setup?.needs_confirmation ? '需先保存确认配置' : `已就绪 (v${settingsData?.revision ?? '—'})`)),
                    h('div', { className: 'nr-kv' }, h('small', null, '最近一次任务'), h('strong', null, genJob ? `${zhLabel(genJob.status, genJob.status)} · ${fmtTime(genJob.updated_at || genJob.created_at)}` : '暂无记录')),
                  ),
                  h('div', { className: 'nr-quiet' }, '边界说明：打开本弹窗不会发起任何抓取或模型调用；点击下方确认后，按冻结的信源清单与双语检索词执行受控抓取，并在独立回执中保留原文与覆盖缺口。'),
                  !confirmArmed
                    ? h('div', { style: { display: 'flex', gap: '8px', flexWrap: 'wrap' } },
                        h('button', {
                          type: 'button',
                          className: 'nr-btn is-primary',
                          disabled: genBusy || !statusData?.configured,
                          onClick: () => setConfirmArmed(true),
                        }, '生成今日 ETF 日报…'),
                        genJob?.job_id
                          ? h('button', { type: 'button', className: 'nr-btn', disabled: chanLoading, onClick: () => void handleLoadChannelMaterials() },
                              chanLoading ? '读取中…' : '查看最近任务补充渠道材料',
                            )
                          : null,
                      )
                    : h('div', { className: 'nr-preview-card' },
                        h('strong', null, '请二次确认：立即生成今日 ETF 日报？'),
                        h('div', { className: 'nr-quiet' }, `标的：${statusData?.profile_label || sectorId} · 模型：${statusData?.model || 'deepseek-flash'} · 启用检索词 ${queriesDraft.filter((q) => q.enabled !== false).length} 条。此操作将消耗官方搜索/模型额度。`),
                        h('div', { style: { display: 'flex', gap: '8px', justifyContent: 'flex-end' } },
                          h('button', { type: 'button', className: 'nr-btn', onClick: () => setConfirmArmed(false) }, '取消'),
                          h('button', { type: 'button', className: 'nr-btn is-primary', disabled: genBusy, onClick: () => void handleStartDaily() }, '确认发起生成'),
                        ),
                      ),
                  genMsg ? h('div', { className: 'nr-banner', style: { marginBottom: 0 } }, h('span', null, genMsg)) : null,
                  chanData
                    ? h('div', { className: 'nr-card', style: { background: 'var(--nr-surface-2)' } },
                        h('strong', { style: { fontSize: '12px' } }, '最近任务补充渠道回执'),
                        chanData.error
                          ? h('div', { className: 'nr-quiet' }, chanData.error)
                          : h('div', { className: 'nr-quiet' },
                              `补充渠道方法：${(chanData.methods || []).map((m) => {
                                const name = m.label || zhLabel(m.method_id || m.id, m.method_id || m.id || '补充渠道')
                                const statusText = zhLabel(m.status, m.status || '已记录')
                                const gapText = Array.isArray(m.gaps) && m.gaps.length > 0
                                  ? `（缺口：${m.gaps.map((g) => (typeof g === 'string' ? g : (g?.message || zhLabel(g?.code, g?.code)))).join('；')}）`
                                  : ''
                                return `${name}（${statusText}）${gapText}`
                              }).join(' · ') || '已读取回执'}`,
                            ),
                      )
                    : null,
                )
              : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
                  legacyChannels.length > 0
                    ? h('div', { className: 'nr-card', style: { background: 'var(--nr-surface-2)' } },
                        h('strong', { style: { fontSize: '12px' } }, '补充采集渠道（按标的勾选，保存后生效）'),
                        h('div', { className: 'nr-pills' },
                          ...legacyChannels.map((ch) => {
                            const checked = methodsDraft.includes(ch.id)
                            return h('label', { key: ch.id, className: `nr-pill${checked ? ' is-active' : ''}`, style: { cursor: 'pointer' } },
                              h('input', {
                                type: 'checkbox',
                                checked,
                                style: { marginRight: '4px' },
                                onChange: () => setMethodsDraft((prev) => (prev.includes(ch.id) ? prev.filter((x) => x !== ch.id) : [...prev, ch.id])),
                              }),
                              ch.label || zhLabel(ch.id, ch.id),
                            )
                          }),
                        ),
                      )
                    : null,
                  opencliChannels.length > 0
                    ? h('div', { className: 'nr-card', style: { background: 'var(--nr-surface-2)', borderColor: 'var(--nr-accent-border)' } },
                        h('div', { className: 'nr-card-head' },
                          h('strong', { style: { fontSize: '12px' } }, 'OpenCLI 公众号与社交检索'),
                          h('span', { className: 'nr-badge is-green' }, `共 ${opencliChannels.length} 个只读平台`),
                        ),
                        h('div', { className: 'nr-quiet' }, '需本机 OpenCLI 守护进程与 Chrome 扩展在线；仅使用只读命令，遇登录、验证码或限流立即停止且不自动重试。'),
                        h('div', { className: 'nr-list' },
                          ...opencliChannels.map((ch) => {
                            const checked = methodsDraft.includes(ch.id)
                            const opencliWarnStatuses = [
                              'opencli_unavailable',
                              'opencli_browser_unavailable',
                              'auth_required',
                              'access_denied',
                              'rate_limited',
                              'timeout',
                              'response_too_large',
                              'schema_error',
                              'opencli_error',
                              'skipped_after_previous_refusal',
                            ]
                            return h('label', { key: ch.id, className: `nr-row${checked ? ' is-selected' : ''}`, style: { cursor: 'pointer', padding: '6px 9px' } },
                              h('div', { className: 'nr-row-top' },
                                h('span', { style: { display: 'inline-flex', alignItems: 'center', gap: '6px', fontWeight: 600 } },
                                  h('input', {
                                    type: 'checkbox',
                                    checked,
                                    onChange: () => setMethodsDraft((prev) => (prev.includes(ch.id) ? prev.filter((x) => x !== ch.id) : [...prev, ch.id])),
                                  }),
                                  ch.label || zhLabel(ch.id, ch.id),
                                ),
                                h('span', { className: `nr-badge ${opencliWarnStatuses.includes(ch.status) ? 'is-amber' : 'is-green'}` },
                                  zhLabel(ch.status, ch.status || '待核'),
                                ),
                              ),
                              ch.description ? h('span', { className: 'nr-quiet' }, ch.description) : null,
                            )
                          }),
                        ),
                      )
                    : null,
                  h('div', { className: 'nr-card', style: { background: 'var(--nr-surface-2)' } },
                    h('div', { className: 'nr-card-head' },
                      h('strong', { style: { fontSize: '12px' } }, `双语检索词（${queriesDraft.length} / 30）`),
                      h('span', { className: 'nr-quiet' }, `已绑定信源清单：${activeList?.name || '默认'}（${enabledCount}/${allSources.length} 启用）`),
                    ),
                    h('div', { style: { display: 'flex', gap: '6px' } },
                      h('select', { className: 'nr-select', value: newQueryLang, onChange: (e) => setNewQueryLang(e.target.value) },
                        h('option', { value: 'zh' }, '中文'),
                        h('option', { value: 'en' }, '英文'),
                      ),
                      h('input', {
                        className: 'nr-input',
                        style: { flex: 1 },
                        placeholder: '添加新检索词（上限 30 条，完整字面保留不截断）…',
                        value: newQueryText,
                        onChange: (e) => setNewQueryText(e.target.value),
                      }),
                      h('button', {
                        type: 'button',
                        className: 'nr-btn',
                        disabled: !newQueryText.trim() || queriesDraft.length >= 30,
                        onClick: () => {
                          setQueriesDraft((prev) => [...prev, { query: newQueryText.trim(), language: newQueryLang, enabled: true, category: 'custom' }])
                          setNewQueryText('')
                        },
                      }, '添加'),
                    ),
                    h('div', { className: 'nr-pills', style: { maxHeight: '190px', overflowY: 'auto' } },
                      ...queriesDraft.map((qItem, idx) =>
                        h('span', { key: idx, className: `nr-badge ${qItem.enabled !== false ? 'is-green' : ''}` },
                          h('input', {
                            type: 'checkbox',
                            checked: qItem.enabled !== false,
                            onChange: () => setQueriesDraft((prev) => prev.map((x, i) => (i === idx ? { ...x, enabled: x.enabled === false } : x))),
                          }),
                          h('span', null, `[${qItem.language || 'zh'}] ${truncate(qItem.query || qItem.text || '', 28)}`),
                          h('button', {
                            type: 'button',
                            style: { background: 'none', border: 'none', color: 'inherit', cursor: 'pointer', padding: '0 2px' },
                            'aria-label': '删除检索词',
                            onClick: () => setQueriesDraft((prev) => prev.filter((_, i) => i !== idx)),
                          }, '×'),
                        ),
                      ),
                    ),
                  ),
                  saveMsg ? h('div', { className: 'nr-quiet' }, saveMsg) : null,
                  h('div', { style: { display: 'flex', justifyContent: 'flex-end', gap: '8px' } },
                    h('button', { type: 'button', className: 'nr-btn', onClick: () => setTab('generate') }, '返回生成页'),
                    h('button', { type: 'button', className: 'nr-btn is-primary', disabled: saveBusy, onClick: () => void handleSaveSettings() },
                      saveBusy ? '保存中…' : '保存日报配置',
                    ),
                  ),
                ),
      ),
    )
  }
}

export function createSubscriptionBriefModal(React) {
  const h = React.createElement
  const { useState, useEffect } = React

  return function SubscriptionBriefModal({ onClose }) {
    const [cadence, setCadence] = useState('daily')
    const [latest, setLatest] = useState(null)
    const [preview, setPreview] = useState(null)
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState('')
    const [confirmArmed, setConfirmArmed] = useState(false)
    const [runBusy, setRunBusy] = useState(false)
    const [runMsg, setRunMsg] = useState('')

    async function loadBrief(cad) {
      setLoading(true)
      setError('')
      setConfirmArmed(false)
      try {
        const [lat, pre] = await Promise.all([
          apiPost('/api/subscriptions/brief-latest', { cadence: cad }),
          apiPost('/api/subscriptions/brief-preview', { cadence: cad }),
        ])
        setLatest(lat)
        setPreview(pre)
      } catch (err) {
        setError(err?.message || '读取个人订阅简报状态失败')
      } finally {
        setLoading(false)
      }
    }

    useEffect(() => {
      void loadBrief(cadence)
    }, [cadence])

    async function handleRunBrief() {
      if (runBusy || !preview?.snapshot_id) return
      setRunBusy(true)
      setConfirmArmed(false)
      setRunMsg('正在通过受控 Harness 生成个人订阅简报…')
      try {
        const res = await apiPost('/api/subscriptions/brief-run', { snapshot_id: preview.snapshot_id }, { timeoutMs: 30000 })
        const jobId = res?.job?.job_id || res?.job_id
        if (jobId) {
          const deadline = Date.now() + 120000
          while (Date.now() < deadline) {
            const j = await apiPost('/api/subscriptions/brief-job', { job_id: jobId }, { timeoutMs: 15000 })
            const st = j?.job?.status || j?.status
            setRunMsg(`生成中（状态：${st || '运行中'}）…`)
            if (['completed', 'done', 'failed', 'error'].includes(st)) {
              if (st === 'failed' || st === 'error') throw new Error(j?.job?.error || '简报生成失败')
              break
            }
            await new Promise((r) => setTimeout(r, 1500))
          }
        }
        const finalRes = await apiPost('/api/subscriptions/brief-result', { snapshot_id: preview.snapshot_id })
        setLatest(finalRes)
        setRunMsg('个人订阅简报已生成并存档。')
      } catch (err) {
        setRunMsg(`生成失败：${err?.message || '未知错误'}`)
      } finally {
        setRunBusy(false)
      }
    }

    const answerText = latest?.answer?.summary || latest?.answer?.text || latest?.answer?.answer_raw || ''

    return h('div', { className: 'nr-modal-backdrop', onClick: onClose },
      h('div', { className: 'nr-modal', style: { width: 'min(780px, 100%)' }, onClick: (e) => e.stopPropagation() },
        h('div', { className: 'nr-card-head' },
          h('div', { style: { display: 'flex', alignItems: 'center', gap: '8px' } },
            h('h3', { className: 'nr-card-title' }, '个人订阅日报 / 周报'),
            h('div', { className: 'nr-pills' },
              h('button', { type: 'button', className: `nr-pill${cadence === 'daily' ? ' is-active' : ''}`, onClick: () => setCadence('daily') }, '日报'),
              h('button', { type: 'button', className: `nr-pill${cadence === 'weekly' ? ' is-active' : ''}`, onClick: () => setCadence('weekly') }, '周报'),
            ),
          ),
          h('button', { type: 'button', className: 'nr-btn', onClick: onClose }, '关闭'),
        ),
        loading
          ? h('div', { className: 'nr-empty' }, '正在核查本窗口内已保存的新增订阅条目（0 模型调用）…')
          : error
            ? h('div', { className: 'nr-empty' }, error)
            : h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
                h('div', { className: 'nr-kv-grid' },
                  h('div', { className: 'nr-kv' }, h('small', null, '统计窗口起点'), h('strong', { className: 'nr-num' }, fmtTime(preview?.window_start))),
                  h('div', { className: 'nr-kv' }, h('small', null, '窗口内可用更新'), h('strong', { className: 'nr-num' }, `${preview?.eligible_item_count ?? 0} 条（${preview?.selected_body_characters ?? 0} 字）`)),
                  h('div', { className: 'nr-kv' }, h('small', null, '来源边界'), h('strong', null, '仅已启用 use_brief 订阅 · 不抓取音频')),
                ),
                !confirmArmed
                  ? h('div', { style: { display: 'flex', gap: '8px', alignItems: 'center' } },
                      h('button', {
                        type: 'button',
                        className: 'nr-btn is-primary',
                        disabled: runBusy || !preview?.can_generate,
                        onClick: () => setConfirmArmed(true),
                      }, preview?.can_generate ? `生成${cadence === 'daily' ? '今日订阅日报' : '本周订阅周报'}…` : '当前窗口暂无可汇总的新增更新'),
                      h('span', { className: 'nr-quiet' }, '播客节目介绍仅作导览，不冒充逐字稿'),
                    )
                  : h('div', { className: 'nr-preview-card' },
                      h('strong', null, `确认生成个人订阅${cadence === 'daily' ? '日报' : '周报'}？`),
                      h('div', { className: 'nr-quiet' }, `将基于已冻结快照 ${preview?.snapshot_id} 中的 ${preview?.eligible_item_count ?? 0} 条已保存更新调用模型生成摘要。`),
                      h('div', { style: { display: 'flex', gap: '8px', justifyContent: 'flex-end' } },
                        h('button', { type: 'button', className: 'nr-btn', onClick: () => setConfirmArmed(false) }, '取消'),
                        h('button', { type: 'button', className: 'nr-btn is-primary', disabled: runBusy, onClick: () => void handleRunBrief() }, '确认生成'),
                      ),
                    ),
                runMsg ? h('div', { className: 'nr-banner', style: { marginBottom: 0 } }, h('span', null, runMsg)) : null,
                answerText
                  ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: '6px' } },
                      h('strong', { style: { fontSize: '12.5px' } }, `最近已保存的${cadence === 'daily' ? '日报' : '周报'}内容`),
                      h('div', { className: 'nr-reader-body' }, answerText),
                    )
                  : h('div', { className: 'nr-empty' }, `暂无已保存的个人订阅${cadence === 'daily' ? '日报' : '周报'}。`),
              ),
      ),
    )
  }
}
