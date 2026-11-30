// Interactive cross-narrative relationship graph for DeepSeek Harness & Public Web.
// Preserves exact evidence-backed nodes, edges, statuses, and original source links.

export const CROSS_NARRATIVE_NETWORK = {
  sources: {
    google: {
      label: 'Google · 德州 AI 基础设施投资公告',
      date: '2025-11-14',
      url: 'https://blog.google/company-news/inside-google/company-announcements/google-american-innovation-texas/',
      summary: 'Google 公布了在德州扩建云和 AI 基础设施的投资计划。',
    },
    ercot: {
      label: 'ERCOT · 数据中心影响征询',
      date: '2026-09-14',
      url: 'https://www.ercot.com/about/legal/data-center-impact-rfi',
      summary: 'ERCOT 征询数据中心项目的用电和用水信息。',
    },
    fortWorth: {
      label: '沃思堡市 · 数据中心听证与拟议暂停令',
      date: '2026-11-10 首次听证',
      url: 'https://www.fortworthtexas.gov/departments/city-manager/datacenters',
      summary: '市政府记录了拟议暂停令的首次公开听证和后续审议日程。',
      excerpt: 'First public hearing of the legal process to enact a moratorium on data center development held',
    },
    election: {
      label: '德州州务卿 · 2026 州长选举票数',
      date: '2026-11-03 投票',
      url: 'https://electionresults.sos.state.tx.us/results.html',
      summary: '州务卿公布州长选举的计票结果。',
    },
    poll: {
      label: 'CBS News · 中期选举出口民调',
      date: '2026-11-06',
      url: 'https://www.cbsnews.com/news/exit-polls-data-centers-2026-election/',
      summary: '全国出口民调比较了选民对数据中心的态度与投票选择。',
      excerpt: 'most who opposed data centers backed Democrats',
    },
    abbott: {
      label: '德州州长办公室 · 暂停数据中心相关许可',
      date: '2026-09-21',
      url: 'https://gov.texas.gov/news/post/governor-abbott-directs-tceq-to-halt-data-center-permits',
      summary: '州长办公室发布选前指令，要求暂停相关许可直至 ERCOT 完成审核。',
      excerpt: 'halt all permits sought by data centers until the Electric Reliability Council of Texas (ERCOT) completes its audit',
    },
    hinojosa: {
      label: 'Hinojosa 竞选网站 · 数据中心政策主张',
      date: '竞选材料',
      url: 'https://ginafortexas.com/priority/data-centers/',
      summary: '竞选网站列出 Hinojosa 对数据中心审批的政策主张。',
    },
    memory: {
      label: 'TrendForce · AI 服务器需求与存储合约价',
      date: '2026-09-30',
      url: 'https://www.trendforce.com/presscenter/news/20260930-13258.html',
      summary: '行业研究讨论服务器需求、内存产能配置与 DRAM 合约价。',
    },
    montage: {
      label: '澜起科技三季报 · 内存配套出货与 ETF 持股',
      date: '2026-09-30 持仓截面',
      url: 'https://vip.stock.finance.sina.com.cn/corp/view/vCB_AllBulletinDetail.php?CompanyCode=81585146&gather=1&id=12678366',
      summary: '公司季报披露内存配套业务表现，股东表列有 159995。',
    },
    labor: {
      label: 'The Washington Post · 编码任务与初级岗位变化',
      date: '2026-11-11',
      url: 'https://www.washingtonpost.com/technology/2026/11/11/middle-aged-workers-are-doing-better-than-young-people-job-market/',
      summary: '报道讨论编码任务使用 AI 与初级岗位的变化。',
    },
  },
  nodes: [
    {
      id: 'compute', label: 'AI 算力需求', group: 'infrastructure', kind: '产业需求', x: 178, y: 206,
      note: '训练、推理和 AI 应用扩大服务器与计算资源需求。', sources: ['google', 'memory'],
    },
    {
      id: 'centers', label: '德州数据中心', group: 'infrastructure', kind: '建设活动', x: 394, y: 263,
      note: 'Google 公告列出在德州建设新的云和 AI 基础设施。具体项目仍有许可、并网、开工和投运时点。', sources: ['google'],
    },
    {
      id: 'community', label: '电力与用水争议', group: 'public', kind: '社区议题', x: 518, y: 121,
      note: '德州电网管理方征询项目的用电、用水等信息。沃思堡市于 11 月 10 日举行首次公开听证。', sources: ['ercot', 'fortWorth', 'poll'],
    },
    {
      id: 'election', label: '德州州长选举', group: 'public', kind: '选举事件', x: 734, y: 130,
      note: '州务卿公布的票数显示民主党候选人 Gina Hinojosa 领先并击败共和党州长 Greg Abbott。', sources: ['election'],
    },
    {
      id: 'policy', label: '许可与并网', group: 'public', kind: '政策节点', x: 584, y: 299,
      note: 'Abbott 于选前要求暂停相关许可。Hinojosa 在竞选中也主张暂停审批。两者分别保留各自的时间与政策阶段。', sources: ['abbott', 'hinojosa', 'ercot'],
    },
    {
      id: 'projects', label: '项目投运与采购', group: 'infrastructure', kind: '可核实环节', x: 570, y: 454,
      note: '逐项目核对并网、开工、迁址、投运和采购变更。沃思堡已举行听证，拟议暂停令仍待审议表决。', sources: ['fortWorth', 'ercot'],
    },
    {
      id: 'memory', label: 'AI 服务器与存储供需', group: 'market', kind: '连续采样叙事', x: 118, y: 350,
      note: '观察服务器采购、DRAM/HBM 产能、交付与合约价，也保留消费端需求和产能扩张等限制条件。', sources: ['memory', 'montage'],
    },
    {
      id: 'labor', label: 'AI 工作任务替代', group: 'labor', kind: '连续采样叙事', x: 320, y: 493,
      note: '观察具体人类任务转交 AI、招聘或岗位缩减，以及质疑和限制条件。', sources: ['labor'],
    },
    {
      id: 'etf', label: '159995 相对 510300', group: 'market', kind: 'ETF 观察', x: 100, y: 510,
      note: '用半导体 ETF 相对沪深 300 ETF 的收益进行后续比较。澜起科技三季报提供持仓与业务传导的一个可查环节。', sources: ['montage'],
    },
  ],
  edges: [
    {
      id: 'demand-centers', from: 'compute', to: 'centers', status: 'documented', caption: '规划建设', label: '算力需求进入建设计划',
      note: 'Google 在德州投资公告中明确将新建数据中心用于云和 AI 基础设施。', sources: ['google'],
    },
    {
      id: 'centers-community', from: 'centers', to: 'community', status: 'documented', caption: '资源审查', label: '扩建进入社区资源审查',
      note: 'ERCOT 就数据中心接入征询电力、用水等信息，沃思堡市将资源和邻里影响列入研究及听证。', sources: ['ercot', 'fortWorth'],
    },
    {
      id: 'community-election', from: 'community', to: 'election', status: 'association', caption: '投票倾向', label: '反对建站与投票倾向相关',
      note: '全国出口民调中，反对在社区新建数据中心的选民更倾向于投民主党。该议题对德州州长选举结果的独立影响仍待核实。', sources: ['poll', 'election'],
    },
    {
      id: 'election-policy', from: 'election', to: 'policy', status: 'pending', caption: '政策延续？', label: '胜选后政策是否延续',
      note: 'Hinojosa 的暂停审批是竞选主张。后续可核查正式命令、立法与许可记录。Abbott 的暂停命令发生在选前。', sources: ['election', 'hinojosa', 'abbott'],
    },
    {
      id: 'centers-policy', from: 'centers', to: 'policy', status: 'documented', caption: '暂停许可', label: '德州已下达暂停许可指令',
      note: '2026 年 9 月 21 日，州长要求暂停相关许可，等待有关资源和并网情况的审核。', sources: ['abbott', 'ercot'],
    },
    {
      id: 'policy-projects', from: 'policy', to: 'projects', status: 'pending', caption: '项目节奏？', label: '审批变化会否改变项目节奏',
      note: '沿同一项目核查许可证、并网日、开工与投运日是否变化，再区分延期、缩减和迁址。', sources: ['abbott', 'fortWorth'],
    },
    {
      id: 'demand-memory', from: 'compute', to: 'memory', status: 'documented', caption: '内存供需', label: 'AI 服务器需求与内存供应',
      note: '集邦的行业研究将服务器需求和原厂产能分配与 DRAM 合约价联系，并指出消费端需求偏弱。', sources: ['memory'],
    },
    {
      id: 'projects-memory', from: 'projects', to: 'memory', status: 'pending', caption: '芯片订单？', label: '项目变动会否传到芯片订单',
      note: '核对同一云厂商的服务器采购和交付是否后移、缩减或改在别处交付，再判断存储需求的变化。', sources: ['memory', 'fortWorth'],
    },
    {
      id: 'projects-labor', from: 'projects', to: 'labor', status: 'pending', caption: '任务部署？', label: '算力延迟会否影响任务部署',
      note: '需要核对企业计划上线的 AI 工具、所依赖的算力以及实际任务交接时间。现有就业报道提供具体工作案例。', sources: ['labor'],
    },
    {
      id: 'labor-community', from: 'labor', to: 'community', status: 'pending', caption: '就业担忧？', label: '就业担忧会否影响社区态度',
      note: '民调已观察到整体 AI 看法与数据中心态度相关。就业担忧的独立作用需要有对应问题的调查。', sources: ['poll', 'labor'],
    },
    {
      id: 'memory-etf', from: 'memory', to: 'etf', status: 'documented', caption: '持仓公司', label: '通过 ETF 持仓公司的业务观察',
      note: '澜起科技披露服务器需求带动内存接口、模组配套出货。该季报的股东表列出 159995。后续以相对收益检验整体传导。', sources: ['montage'],
    },
  ],
}

const NET_STATUS_LABELS = {
  documented: '有公开记录',
  association: '观察关联',
  pending: '待验证',
}

const NET_GROUP_LABELS = {
  infrastructure: '基础设施',
  public: '社区与政策',
  market: '芯片与市场',
  labor: 'AI 就业',
}

const NET_SYMBOLS = {
  infrastructure: 'M-10 9V-9H1V9M1-3H10V9M-13 9H13M-6-5h3m-3 5h3m8 1h2m-2 4h2',
  public: 'M-12-4 0-11 12-4ZM-9-4V7M-3-4V7M3-4V7M9-4V7M-12 7H12M-14 11H14',
  market: 'M-7-7H7V7H-7ZM-3-3H3V3H-3ZM-3-7v-4M3-7v-4M-3 7v4M3 7v4M-7-3h-4m4 6h-4M7-3h4m-4 6h4',
  labor: 'M4-5a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM-8 10V7a8 8 0 0 1 16 0v3M9-8a3 3 0 0 1 0 6m2 3a5 5 0 0 1 3 5',
}

const NET_START = 'centers'
const NET_NODES_BY_ID = new Map(CROSS_NARRATIVE_NETWORK.nodes.map((n) => [n.id, n]))

function netNeighbors(id) {
  return CROSS_NARRATIVE_NETWORK.edges.filter((e) => e.from === id || e.to === id)
}

function netOtherEnd(edge, id) {
  return edge.from === id ? edge.to : edge.from
}

function netInitialVisible() {
  const s = new Set([NET_START])
  for (const edge of netNeighbors(NET_START)) s.add(netOtherEnd(edge, NET_START))
  return s
}

function netRadius(id) {
  return id === NET_START ? 31 : 25
}

function netCurve(edge) {
  const from = NET_NODES_BY_ID.get(edge.from)
  const to = NET_NODES_BY_ID.get(edge.to)
  const dx = to.x - from.x
  const dy = to.y - from.y
  const length = Math.hypot(dx, dy) || 1
  const bend = ({ 'labor-community': 112, 'projects-memory': 44 })[edge.id] || 0
  const cx = (from.x + to.x) / 2 - (dy / length) * bend
  const cy = (from.y + to.y) / 2 + (dx / length) * bend
  const trim = (node) => {
    const d = Math.hypot(cx - node.x, cy - node.y) || 1
    const scale = (netRadius(node.id) + 5) / d
    return [node.x + (cx - node.x) * scale, node.y + (cy - node.y) * scale]
  }
  const start = trim(from)
  const end = trim(to)
  return {
    path: `M${start[0].toFixed(1)} ${start[1].toFixed(1)} Q${cx.toFixed(1)} ${cy.toFixed(1)} ${end[0].toFixed(1)} ${end[1].toFixed(1)}`,
    x: (start[0] + 2 * cx + end[0]) / 4,
    y: (start[1] + 2 * cy + end[1]) / 4 - 9,
  }
}

export function NarrativeNetworkPanel(React, props) {
  const h = React.createElement
  const { useState } = React
  const { onAskCopilot, onOpenEtf } = props || {}

  const [visibleIds, setVisibleIds] = useState(() => Array.from(netInitialVisible()))
  const [selection, setSelection] = useState(() => ({ type: 'node', id: NET_START }))

  const visibleSet = new Set(visibleIds)
  const visibleNodes = CROSS_NARRATIVE_NETWORK.nodes.filter((n) => visibleSet.has(n.id))
  const visibleEdges = CROSS_NARRATIVE_NETWORK.edges.filter((e) => visibleSet.has(e.from) && visibleSet.has(e.to))

  const xs = visibleNodes.map((n) => n.x)
  const ys = visibleNodes.map((n) => n.y)
  const minX = Math.min(...xs)
  const maxX = Math.max(...xs)
  const minY = Math.min(...ys)
  const maxY = Math.max(...ys)
  const width = Math.max(600, maxX - minX + 190)
  const height = Math.max(350, maxY - minY + 160)
  const viewBox = `${((minX + maxX - width) / 2).toFixed(1)} ${((minY + maxY - height) / 2 + 14).toFixed(1)} ${width.toFixed(1)} ${height.toFixed(1)}`

  function handleSelectNode(id) {
    const next = new Set(visibleIds)
    next.add(id)
    for (const edge of netNeighbors(id)) next.add(netOtherEnd(edge, id))
    setVisibleIds(Array.from(next))
    setSelection({ type: 'node', id })
  }

  function handleSelectEdge(id) {
    const edge = CROSS_NARRATIVE_NETWORK.edges.find((e) => e.id === id)
    if (!edge) return
    const next = new Set(visibleIds)
    next.add(edge.from)
    next.add(edge.to)
    setVisibleIds(Array.from(next))
    setSelection({ type: 'edge', id })
  }

  function handleExpandAll() {
    setVisibleIds(CROSS_NARRATIVE_NETWORK.nodes.map((n) => n.id))
  }

  function handleReset() {
    setVisibleIds(Array.from(netInitialVisible()))
    setSelection({ type: 'node', id: NET_START })
  }

  const isEdge = selection.type === 'edge'
  const currentItem = isEdge
    ? CROSS_NARRATIVE_NETWORK.edges.find((e) => e.id === selection.id)
    : NET_NODES_BY_ID.get(selection.id)

  const statusLabel = isEdge ? NET_STATUS_LABELS[currentItem?.status] : currentItem?.kind
  const statusClass = isEdge
    ? (currentItem?.status === 'documented' ? 'is-green' : currentItem?.status === 'association' ? 'is-blue' : 'is-amber')
    : 'is-green'
  const contextText = isEdge && currentItem
    ? `${NET_NODES_BY_ID.get(currentItem.from)?.label || ''}${currentItem.status === 'association' ? ' · ' : ' → '}${NET_NODES_BY_ID.get(currentItem.to)?.label || ''}`
    : (NET_GROUP_LABELS[currentItem?.group] || '')
  const directEdges = !isEdge && currentItem ? netNeighbors(currentItem.id) : []
  const allExpanded = visibleIds.length >= CROSS_NARRATIVE_NETWORK.nodes.length

  return h('div', { className: 'nr-net-wrap', 'data-narrative-network': '1' },
    h('div', { className: 'nr-net-toolbar' },
      h('div', null,
        h('div', { style: { display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' } },
          h('strong', { style: { fontSize: '14px' } }, '跨叙事传导关系图谱 · 德州数据中心案例'),
          h('span', { className: 'nr-badge is-green' }, `已展开 ${visibleNodes.length}/${CROSS_NARRATIVE_NETWORK.nodes.length} 节点 · ${visibleEdges.length}/${CROSS_NARRATIVE_NETWORK.edges.length} 关系`),
        ),
        h('div', { className: 'nr-quiet', style: { marginTop: '2px' } }, '点击节点展开直接关系，点击连线核查证据边界；实线代表有公开记录，蓝线代表观察关联，虚线代表待验证。'),
      ),
      h('div', { style: { display: 'flex', gap: '6px', flexShrink: 0 } },
        !allExpanded
          ? h('button', { type: 'button', className: 'nr-btn is-primary', onClick: handleExpandAll }, '展开全部')
          : null,
        h('button', { type: 'button', className: 'nr-btn', onClick: handleReset }, '回到起点'),
      ),
    ),

    h('div', { className: 'nr-net-layout' },
      // Left: interactive SVG stage + legend
      h('div', { className: 'nr-net-stage' },
        h('div', { className: 'nr-net-canvas' },
          h('svg', {
            className: `nr-net-svg${visibleEdges.length > 6 ? ' is-dense' : ''}`,
            viewBox,
            role: 'group',
            'aria-label': '德州数据中心关系图谱',
          },
            h('defs', null,
              ...['documented', 'pending'].map((key) =>
                h('marker', {
                  key,
                  id: `nr-net-arrow-${key}`,
                  className: `nr-net-arrow is-${key}`,
                  markerUnits: 'userSpaceOnUse',
                  markerWidth: 9,
                  markerHeight: 9,
                  refX: 8,
                  refY: 4,
                  orient: 'auto',
                }, h('path', { d: 'M0 0L9 4L0 8Z' })),
              ),
            ),

            // Edges
            ...visibleEdges.map((edge) => {
              const { path, x, y } = netCurve(edge)
              const selected = selection.type === 'edge' && selection.id === edge.id
              const markerEnd = edge.status === 'association' ? undefined : `url(#nr-net-arrow-${edge.status})`
              return h('g', {
                key: edge.id,
                className: `nr-net-edge is-${edge.status}${selected ? ' is-selected' : ''}`,
                role: 'button',
                tabIndex: 0,
                'aria-pressed': selected,
                'aria-label': `${edge.label}，${NET_STATUS_LABELS[edge.status]}`,
                onClick: () => handleSelectEdge(edge.id),
                onKeyDown: (e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    handleSelectEdge(edge.id)
                  }
                },
              },
                h('title', null, `${edge.label} · ${NET_STATUS_LABELS[edge.status]}`),
                h('path', { className: 'nr-net-hit', d: path }),
                h('path', { className: 'nr-net-line', d: path, markerEnd }),
                h('text', { className: 'nr-net-caption', x, y }, edge.caption),
              )
            }),

            // Nodes
            ...visibleNodes.map((node) => {
              const radius = netRadius(node.id)
              const hiddenCount = netNeighbors(node.id).filter((e) => !visibleSet.has(netOtherEnd(e, node.id))).length
              const selected = selection.type === 'node' && selection.id === node.id
              return h('g', {
                key: node.id,
                className: `nr-net-node is-${node.group}${selected ? ' is-selected' : ''}`,
                role: 'button',
                tabIndex: 0,
                'aria-pressed': selected,
                'aria-label': `${node.label}${hiddenCount ? `，展开 ${hiddenCount} 个相关节点` : ''}`,
                transform: `translate(${node.x} ${node.y})`,
                onClick: () => handleSelectNode(node.id),
                onKeyDown: (e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    handleSelectNode(node.id)
                  }
                },
              },
                h('title', null, `${node.label}${hiddenCount ? `（点击展开 +${hiddenCount}）` : ''}`),
                h('circle', { className: 'nr-net-halo', r: radius + 5 }),
                h('circle', { className: 'nr-net-dot', r: radius }),
                h('path', { className: 'nr-net-symbol', d: NET_SYMBOLS[node.group] }),
                h('text', { className: 'nr-net-label', y: radius + 20 }, node.label),
                hiddenCount > 0
                  ? h('g', { className: 'nr-net-badge', transform: `translate(${radius - 1} ${-radius + 2})` },
                      h('circle', { r: 12 }),
                      h('text', { y: 4 }, `+${hiddenCount}`),
                    )
                  : null,
              )
            }),
          ),
        ),

        h('div', { className: 'nr-net-legend' },
          h('div', { className: 'nr-net-legend-group', 'aria-label': '节点类别' },
            ...Object.entries(NET_GROUP_LABELS).map(([k, label]) =>
              h('span', { key: k, className: `nr-net-key is-${k}` }, h('i', { 'aria-hidden': 'true' }), label),
            ),
          ),
          h('div', { className: 'nr-net-legend-group', 'aria-label': '连线证据状态' },
            ...Object.entries(NET_STATUS_LABELS).map(([k, label]) =>
              h('span', { key: k, className: `nr-net-status-key is-${k}` }, h('i', { 'aria-hidden': 'true' }), label),
            ),
          ),
        ),
      ),

      // Right: evidence & relation inspector
      currentItem
        ? h('aside', { className: 'nr-net-detail', 'aria-label': '所选节点或关系详情', 'aria-live': 'polite' },
            h('div', { className: 'nr-quiet' }, contextText),
            h('div', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap' } },
              h('h3', { className: 'nr-card-title', style: { fontSize: '14.5px', margin: 0 } }, currentItem.label),
              h('span', { className: `nr-badge ${statusClass}` }, statusLabel),
            ),
            h('p', { className: 'nr-muted', style: { margin: 0, fontSize: '12.5px', lineHeight: 1.6 } }, currentItem.note),

            h('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap' } },
              typeof onAskCopilot === 'function'
                ? h('button', {
                    type: 'button',
                    className: 'nr-btn',
                    style: { height: '24px', fontSize: '11.5px' },
                    onClick: () => onAskCopilot(
                      `请结合公开原文核对关系图谱中的「${currentItem.label}」（状态：${statusLabel}），梳理已有公开记录与尚待验证的传导环节。`,
                      { watchTitle: currentItem.label },
                    ),
                  }, '✦ 协同分析')
                : null,
              !isEdge && currentItem.id === 'etf' && typeof onOpenEtf === 'function'
                ? h('button', {
                    type: 'button',
                    className: 'nr-btn',
                    style: { height: '24px', fontSize: '11.5px' },
                    onClick: () => onOpenEtf('159995.SZ'),
                  }, '查看 159995 ETF →')
                : null,
            ),

            directEdges.length > 0
              ? h('div', null,
                  h('div', { className: 'nr-net-section-title' }, `直接关系（${directEdges.length}）`),
                  h('div', { className: 'nr-net-links' },
                    ...directEdges.map((edge) =>
                      h('button', {
                        key: edge.id,
                        type: 'button',
                        className: 'nr-net-link-btn',
                        onClick: () => handleSelectEdge(edge.id),
                      },
                        h('span', { className: `nr-net-dot-mini is-${edge.status}` }),
                        h('span', { style: { flex: 1, textAlign: 'left' } }, edge.label),
                        h('span', { className: 'nr-quiet', style: { fontSize: '10.5px' } }, NET_STATUS_LABELS[edge.status]),
                      ),
                    ),
                  ),
                )
              : null,

            h('div', null,
              h('div', { className: 'nr-net-section-title' }, isEdge && currentItem.status === 'pending' ? '背景资料' : '证据与原文'),
              h('div', { className: 'nr-net-sources' },
                ...(currentItem.sources || []).map((key) => {
                  const entry = CROSS_NARRATIVE_NETWORK.sources[key]
                  if (!entry) return null
                  return h('div', { key, className: 'nr-net-source-card' },
                    h('div', { style: { display: 'flex', justifyContent: 'space-between', gap: '6px', alignItems: 'baseline' } },
                      h('strong', { style: { fontSize: '12px' } }, entry.label),
                      h('span', { className: 'nr-quiet', style: { whiteSpace: 'nowrap', fontSize: '11px' } }, entry.date),
                    ),
                    h('div', { className: 'nr-muted', style: { fontSize: '12px', marginTop: '3px' } }, entry.summary),
                    isEdge && entry.excerpt
                      ? h('blockquote', { className: 'nr-net-quote', lang: 'en' }, entry.excerpt)
                      : null,
                    h('a', {
                      href: entry.url,
                      target: '_blank',
                      rel: 'noopener noreferrer',
                      className: 'nr-net-ext-link',
                    }, '打开原文 ↗'),
                  )
                }),
              ),
            ),
          )
        : null,
    ),
  )
}
