'use strict';

const crossNarrativeNetwork = {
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
    {id:'compute',label:'AI 算力需求',group:'infrastructure',kind:'产业需求',x:178,y:206,
      note:'训练、推理和 AI 应用扩大服务器与计算资源需求。',sources:['google','memory']},
    {id:'centers',label:'德州数据中心',group:'infrastructure',kind:'建设活动',x:394,y:263,
      note:'Google 公告列出在德州建设新的云和 AI 基础设施。具体项目仍有许可、并网、开工和投运时点。',sources:['google']},
    {id:'community',label:'电力与用水争议',group:'public',kind:'社区议题',x:518,y:121,
      note:'德州电网管理方征询项目的用电、用水等信息。沃思堡市于 11 月 10 日举行首次公开听证。',sources:['ercot','fortWorth','poll']},
    {id:'election',label:'德州州长选举',group:'public',kind:'选举事件',x:734,y:130,
      note:'州务卿公布的票数显示民主党候选人 Gina Hinojosa 领先并击败共和党州长 Greg Abbott。',sources:['election']},
    {id:'policy',label:'许可与并网',group:'public',kind:'政策节点',x:584,y:299,
      note:'Abbott 于选前要求暂停相关许可。Hinojosa 在竞选中也主张暂停审批。两者分别保留各自的时间与政策阶段。',sources:['abbott','hinojosa','ercot']},
    {id:'projects',label:'项目投运与采购',group:'infrastructure',kind:'可核实环节',x:570,y:454,
      note:'逐项目核对并网、开工、迁址、投运和采购变更。沃思堡已举行听证，拟议暂停令仍待审议表决。',sources:['fortWorth','ercot']},
    {id:'memory',label:'AI 服务器与存储供需',group:'market',kind:'连续采样叙事',x:118,y:350,
      note:'观察服务器采购、DRAM/HBM 产能、交付与合约价，也保留消费端需求和产能扩张等限制条件。',sources:['memory','montage']},
    {id:'labor',label:'AI 工作任务替代',group:'labor',kind:'连续采样叙事',x:320,y:493,
      note:'观察具体人类任务转交 AI、招聘或岗位缩减，以及质疑和限制条件。',sources:['labor']},
    {id:'etf',label:'159995 相对 510300',group:'market',kind:'ETF 观察',x:100,y:510,
      note:'用半导体 ETF 相对沪深 300 ETF 的收益进行后续比较。澜起科技三季报提供持仓与业务传导的一个可查环节。',sources:['montage']},
  ],
  edges: [
    {id:'demand-centers',from:'compute',to:'centers',status:'documented',caption:'规划建设',label:'算力需求进入建设计划',
      note:'Google 在德州投资公告中明确将新建数据中心用于云和 AI 基础设施。',sources:['google']},
    {id:'centers-community',from:'centers',to:'community',status:'documented',caption:'资源审查',label:'扩建进入社区资源审查',
      note:'ERCOT 就数据中心接入征询电力、用水等信息，沃思堡市将资源和邻里影响列入研究及听证。',sources:['ercot','fortWorth']},
    {id:'community-election',from:'community',to:'election',status:'association',caption:'投票倾向',label:'反对建站与投票倾向相关',
      note:'全国出口民调中，反对在社区新建数据中心的选民更倾向于投民主党。该议题对德州州长选举结果的独立影响仍待核实。',sources:['poll','election']},
    {id:'election-policy',from:'election',to:'policy',status:'pending',caption:'政策延续？',label:'胜选后政策是否延续',
      note:'Hinojosa 的暂停审批是竞选主张。后续可核查正式命令、立法与许可记录。Abbott 的暂停命令发生在选前。',sources:['election','hinojosa','abbott']},
    {id:'centers-policy',from:'centers',to:'policy',status:'documented',caption:'暂停许可',label:'德州已下达暂停许可指令',
      note:'2026 年 9 月 21 日，州长要求暂停相关许可，等待有关资源和并网情况的审核。',sources:['abbott','ercot']},
    {id:'policy-projects',from:'policy',to:'projects',status:'pending',caption:'项目节奏？',label:'审批变化会否改变项目节奏',
      note:'沿同一项目核查许可证、并网日、开工与投运日是否变化，再区分延期、缩减和迁址。',sources:['abbott','fortWorth']},
    {id:'demand-memory',from:'compute',to:'memory',status:'documented',caption:'内存供需',label:'AI 服务器需求与内存供应',
      note:'集邦的行业研究将服务器需求和原厂产能分配与 DRAM 合约价联系，并指出消费端需求偏弱。',sources:['memory']},
    {id:'projects-memory',from:'projects',to:'memory',status:'pending',caption:'芯片订单？',label:'项目变动会否传到芯片订单',
      note:'核对同一云厂商的服务器采购和交付是否后移、缩减或改在别处交付，再判断存储需求的变化。',sources:['memory','fortWorth']},
    {id:'projects-labor',from:'projects',to:'labor',status:'pending',caption:'任务部署？',label:'算力延迟会否影响任务部署',
      note:'需要核对企业计划上线的 AI 工具、所依赖的算力以及实际任务交接时间。现有就业报道提供具体工作案例。',sources:['labor']},
    {id:'labor-community',from:'labor',to:'community',status:'pending',caption:'就业担忧？',label:'就业担忧会否影响社区态度',
      note:'民调已观察到整体 AI 看法与数据中心态度相关。就业担忧的独立作用需要有对应问题的调查。',sources:['poll','labor']},
    {id:'memory-etf',from:'memory',to:'etf',status:'documented',caption:'持仓公司',label:'通过 ETF 持仓公司的业务观察',
      note:'澜起科技披露服务器需求带动内存接口、模组配套出货。该季报的股东表列出 159995。后续以相对收益检验整体传导。',sources:['montage']},
  ],
};

const narrativeNetworkStatus = {
  documented: '有公开记录',
  association: '观察关联',
  pending: '待验证',
};
const narrativeNetworkGroups = {
  infrastructure: '基础设施',
  public: '社区与政策',
  market: '芯片与市场',
  labor: 'AI 就业',
};
const narrativeNetworkSymbols = {
  infrastructure: 'M-10 9V-9H1V9M1-3H10V9M-13 9H13M-6-5h3m-3 5h3m8 1h2m-2 4h2',
  public: 'M-12-4 0-11 12-4ZM-9-4V7M-3-4V7M3-4V7M9-4V7M-12 7H12M-14 11H14',
  market: 'M-7-7H7V7H-7ZM-3-3H3V3H-3ZM-3-7v-4M3-7v-4M-3 7v4M3 7v4M-7-3h-4m4 6h-4M7-3h4m-4 6h4',
  labor: 'M4-5a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM-8 10V7a8 8 0 0 1 16 0v3M9-8a3 3 0 0 1 0 6m2 3a5 5 0 0 1 3 5',
};
const narrativeNetworkStart = 'centers';
const narrativeNetworkNodes = new Map(crossNarrativeNetwork.nodes.map(node => [node.id, node]));
const narrativeNetworkTerms = {
  compute: [['AI 算力'], ['算力需求'], ['AI compute'], ['AI 服务器'], ['AI servers']],
  centers: [['德州','数据中心'], ['德克萨斯','数据中心'], ['沃思堡','数据中心'], ['Texas','data cent'], ['Fort Worth','data cent']],
  community: [['数据中心','用水'], ['数据中心','电力'], ['数据中心','居民反对'], ['data cent','water use'], ['data cent','power grid'], ['data cent','community opposition']],
  election: [['德州','州长选举'], ['Texas','gubernatorial'], ['Gina Hinojosa']],
  policy: [['数据中心','许可'], ['数据中心','并网'], ['data cent','permit'], ['ERCOT','interconnection']],
  projects: [['数据中心','投运'], ['数据中心','采购'], ['data cent','procurement'], ['data cent','commissioning']],
  memory: [['存储芯片'], ['内存供需'], ['内存合约价'], ['HBM'], ['DRAM'], ['memory chip']],
  labor: [['AI','岗位替代'], ['AI','任务替代'], ['AI','就业'], ['人工智能','初级岗位'], ['AI','entry-level job'], ['AI','job displacement']],
  etf: [['159995','510300'], ['半导体ETF','沪深300']],
};
const narrativeNetworkVisible = new Set();
let narrativeNetworkSelection;
const narrativeNetworkCamera = new WeakMap();
let narrativeNetworkMotionLoad;

function narrativeNetworkMotionAllowed() {
  return !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}

function loadNarrativeNetworkMotion() {
  if (!narrativeNetworkMotionAllowed()) return Promise.resolve(null);
  if (window.Motion?.animate) return Promise.resolve(window.Motion.animate);
  if (!narrativeNetworkMotionLoad) narrativeNetworkMotionLoad = new Promise(resolve => {
    const script = document.createElement('script');
    script.src = '/motion-14.11.1.js';
    script.addEventListener('load', () => resolve(window.Motion?.animate || null), {once:true});
    script.addEventListener('error', () => resolve(null), {once:true});
    document.head.append(script);
  });
  return narrativeNetworkMotionLoad;
}

function narrativeNetworkNeighbors(id) {
  return crossNarrativeNetwork.edges.filter(edge => edge.from === id || edge.to === id);
}

function narrativeNetworkOtherEnd(edge, id) {
  return edge.from === id ? edge.to : edge.from;
}

function expandNarrativeNetwork(id) {
  narrativeNetworkVisible.add(id);
  for (const edge of narrativeNetworkNeighbors(id)) {
    narrativeNetworkVisible.add(narrativeNetworkOtherEnd(edge, id));
  }
  narrativeNetworkSelection = {type:'node', id};
}

function resetNarrativeNetwork() {
  narrativeNetworkVisible.clear();
  expandNarrativeNetwork(narrativeNetworkStart);
}

resetNarrativeNetwork();

function narrativeNetworkReferences(title, body) {
  const normalize = value => value.normalize('NFKC').toLowerCase().replace(/\s+/g,'');
  const text = normalize(title+' '+body);
  const hits = new Map();
  for (const node of narrativeNetworkNodes.values()) {
    const terms = narrativeNetworkTerms[node.id]?.find(group => group.every(term => text.includes(normalize(term))));
    if (terms) hits.set(node.id, {type:'node', id:node.id, label:node.label, basis:'匹配 '+terms.join('、')});
  }
  const edges = crossNarrativeNetwork.edges.filter(edge => hits.has(edge.from) && hits.has(edge.to)).slice(0,2);
  return [
    ...edges.map(edge => ({type:'edge', id:edge.id, label:edge.label,
      basis:'两端主题均匹配 · 图谱状态 '+narrativeNetworkStatus[edge.status]})),
    ...Array.from(hits.values()).slice(0,3),
  ];
}

async function openNarrativeNetworkReference(type, id) {
  if (type === 'node' && narrativeNetworkNodes.has(id)) {
    expandNarrativeNetwork(id);
  } else if (type === 'edge') {
    const edge = crossNarrativeNetwork.edges.find(item => item.id === id);
    if (!edge) return;
    expandNarrativeNetwork(edge.from);
    expandNarrativeNetwork(edge.to);
    narrativeNetworkSelection = {type, id};
  } else {
    return;
  }
  await navigateWorkspacePage('tracking');
  if (page !== 'tracking') return;
  const graph = document.querySelector('[data-narrative-network]');
  const disclosure = graph?.closest('details');
  if (disclosure) disclosure.open = true;
  graph?.scrollIntoView({block:'start'});
  graph?.querySelector('svg [data-network-'+type+'="'+id+'"]')?.focus({preventScroll:true});
}

function narrativeNetworkRadius(id) {
  return id === narrativeNetworkStart ? 32 : 25;
}

function narrativeNetworkCurve(edge) {
  const from = narrativeNetworkNodes.get(edge.from);
  const to = narrativeNetworkNodes.get(edge.to);
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy);
  const bend = ({'labor-community':112, 'projects-memory':44})[edge.id] || 0;
  const centerX = (from.x + to.x) / 2 - dy / length * bend;
  const centerY = (from.y + to.y) / 2 + dx / length * bend;
  const trim = node => {
    const scale = (narrativeNetworkRadius(node.id) + 4) / Math.hypot(centerX - node.x, centerY - node.y);
    return [node.x + (centerX - node.x) * scale, node.y + (centerY - node.y) * scale];
  };
  const start = trim(from);
  const end = trim(to);
  return {
    path: 'M'+start.join(' ')+' Q'+centerX+' '+centerY+' '+end.join(' '),
    x: (start[0] + 2 * centerX + end[0]) / 4,
    y: (start[1] + 2 * centerY + end[1]) / 4 - 9,
  };
}

function narrativeNetworkControl(type,id) {
  const selected=narrativeNetworkSelection.type===type&&narrativeNetworkSelection.id===id;
  return ' data-network-'+type+'="'+esc(id)+'" aria-pressed="'+selected+'"';
}

function narrativeNetworkDetail() {
  const {edges, sources} = crossNarrativeNetwork;
  const {type, id} = narrativeNetworkSelection;
  const isEdge = type === 'edge';
  const item = isEdge ? edges.find(edge => edge.id === id) : narrativeNetworkNodes.get(id);
  const status = isEdge ? narrativeNetworkStatus[item.status] : item.kind;
  const context = isEdge
    ? narrativeNetworkNodes.get(item.from).label + (item.status === 'association' ? ' · ' : ' → ') +
      narrativeNetworkNodes.get(item.to).label
    : narrativeNetworkGroups[item.group];
  const documents = item.sources.map(key => {
    const entry = sources[key];
    const excerpt = isEdge && entry.excerpt
      ? '<blockquote lang="en">'+esc(entry.excerpt)+'</blockquote>' : '';
    return '<li><b>'+esc(entry.label)+'</b><small>'+esc(entry.date)+'</small>'+
      '<p>'+esc(entry.summary)+'</p>'+excerpt+link(entry.url,'打开原文')+'</li>';
  }).join('');
  const connections = isEdge ? '' : narrativeNetworkNeighbors(id).map(edge =>
    '<li><button type="button"'+narrativeNetworkControl('edge',edge.id)+'>'+
    '<i class="'+edge.status+'" aria-hidden="true"></i>'+esc(edge.label)+'</button></li>'
  ).join('');
  const sourceHeading = isEdge && item.status === 'pending' ? '背景资料' : '证据与原文';
  return '<p class="narrative-network-context">'+esc(context)+'</p>'+
    '<div class="narrative-network-detail-head"><h4>'+esc(item.label)+'</h4>'+
    '<span class="narrative-network-status '+esc(item.status||'node')+'">'+esc(status)+'</span></div>'+
    '<p class="narrative-network-note">'+esc(item.note)+'</p>'+
    (connections?'<div><h5>直接关系</h5><ul class="narrative-network-links">'+connections+'</ul></div>':'')+
    '<div><h5>'+sourceHeading+'</h5><ul class="narrative-network-sources">'+documents+'</ul></div>';
}

function narrativeNetworkCanvas() {
  const nodes = crossNarrativeNetwork.nodes.filter(node => narrativeNetworkVisible.has(node.id));
  const edges = crossNarrativeNetwork.edges.filter(edge =>
    narrativeNetworkVisible.has(edge.from) && narrativeNetworkVisible.has(edge.to)
  );
  const xs = nodes.map(node => node.x), ys = nodes.map(node => node.y);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  const minY = Math.min(...ys), maxY = Math.max(...ys);
  const width = Math.max(600, maxX - minX + 190), height = Math.max(345, maxY - minY + 156);
  const viewBox = [(minX + maxX - width) / 2, (minY + maxY - height) / 2 + 16, width, height];
  const markers = ['documented', 'pending'].map(key =>
    '<marker class="narrative-network-arrow '+key+'" id="narrative-network-arrow-'+key+'" markerUnits="userSpaceOnUse" markerWidth="9" markerHeight="9" refX="8" refY="4" orient="auto"><path d="M0 0L9 4L0 8Z"/></marker>'
  ).join('');
  const lines = edges.map(edge => {
    const {path, x, y} = narrativeNetworkCurve(edge);
    const label = edge.label+'，'+narrativeNetworkStatus[edge.status];
    const marker = edge.status === 'association' ? '' : ' marker-end="url(#narrative-network-arrow-'+edge.status+')"';
    return '<g class="narrative-network-edge '+edge.status+'" role="button" tabindex="0"'+
      narrativeNetworkControl('edge',edge.id)+' aria-label="'+esc(label)+'">'+
      '<title>'+esc(label)+'</title>'+
      '<path class="narrative-network-hit" d="'+path+'"/>'+
      '<path class="narrative-network-line" d="'+path+'"'+marker+'/>'+
      '<text class="narrative-network-caption" x="'+x+'" y="'+y+'">'+esc(edge.caption)+'</text></g>';
  }).join('');
  const circles = nodes.map(node => {
    const radius = narrativeNetworkRadius(node.id);
    const hidden = narrativeNetworkNeighbors(node.id).filter(edge =>
      !narrativeNetworkVisible.has(narrativeNetworkOtherEnd(edge,node.id))
    ).length;
    const label = node.label+(hidden?'，展开 '+hidden+' 个相关节点':'');
    return '<g class="narrative-network-node '+node.group+'" role="button" tabindex="0"'+
      narrativeNetworkControl('node',node.id)+' aria-label="'+esc(label)+'" transform="translate('+node.x+' '+node.y+')">'+
      '<title>'+esc(label)+'</title><circle class="narrative-network-halo" r="'+(radius+5)+'"/>'+
      '<circle class="narrative-network-dot" r="'+radius+'"/>'+
      '<path class="narrative-network-symbol" d="'+narrativeNetworkSymbols[node.group]+'"/>'+
      '<text class="narrative-network-label" y="'+(radius+22)+'">'+esc(node.label)+'</text>'+
      (hidden?'<g class="narrative-network-badge" transform="translate('+(radius-1)+' '+(-radius+2)+')">'+
        '<circle r="13"/><text y="4">+'+hidden+'</text></g>':'')+'</g>';
  }).join('');
  return '<svg class="'+(edges.length>6?'is-dense':'')+'" viewBox="'+viewBox.join(' ')+'" role="group" aria-label="德州数据中心关系网络">'+
    '<defs>'+markers+'</defs>'+lines+circles+'</svg>';
}

function renderNarrativeNetwork() {
  loadNarrativeNetworkMotion();
  const groups = Object.entries(narrativeNetworkGroups).map(([key,label]) =>
    '<span class="'+key+'"><i aria-hidden="true"></i>'+esc(label)+'</span>'
  ).join('');
  const statuses = Object.entries(narrativeNetworkStatus).map(([key,label]) =>
    '<span class="'+key+'"><i aria-hidden="true"></i>'+esc(label)+'</span>'
  ).join('');
  return '<div class="narrative-network" data-narrative-network>'+
    '<div class="narrative-network-toolbar"><div><h3>德州数据中心关系网络</h3>'+
    '<p>点击节点展开直接关系，点击连线查看证据。</p></div>'+
    '<button type="button" class="subtle" data-network-reset>回到起点</button></div>'+
    '<div class="narrative-network-layout"><div class="narrative-network-stage">'+
    '<div class="narrative-network-canvas" data-network-canvas>'+narrativeNetworkCanvas()+'</div>'+
    '<div class="narrative-network-legend"><div class="narrative-network-groups" aria-label="节点类别">'+groups+'</div>'+
    '<div class="narrative-network-statuses" aria-label="连线证据状态">'+statuses+'</div></div></div>'+
    '<aside class="narrative-network-detail" data-network-detail aria-label="所选节点或关系" aria-live="polite">'+
    narrativeNetworkDetail()+'</aside></div></div>';
}

function animateNarrativeNetworkExpansion(previous, next, animate, prefix = 'data-network-') {
  const start = previous.getAttribute('viewBox');
  narrativeNetworkCamera.get(previous)?.stop();
  const end = next.getAttribute('viewBox');
  if (start !== end) {
    const from = start.split(/\s+/).map(Number), to = end.split(/\s+/).map(Number);
    next.setAttribute('viewBox', start);
    const controls = animate(0, 1, {
      duration: 0.24,
      ease: 'easeOut',
      onUpdate: progress => {
        if (!next.isConnected) return;
        next.setAttribute('viewBox', from.map((value, i) => value + (to[i] - value) * progress).join(' '));
      },
      onComplete: () => next.setAttribute('viewBox', end),
    });
    narrativeNetworkCamera.set(next, controls);
  }
  for (const type of ['edge','node']) {
    const attribute = prefix+type;
    const known = new Set(Array.from(previous.querySelectorAll('['+attribute+']'), item => item.getAttribute(attribute)));
    const added = Array.from(next.querySelectorAll('['+attribute+']')).filter(item => !known.has(item.getAttribute(attribute)));
    if (added.length) animate(added, {opacity:[0.2,1]}, {duration:0.22, ease:'easeOut'});
  }
}

function selectNarrativeNetwork(control) {
  const root = control.closest('[data-narrative-network]');
  if (!root) return;
  const canvas = root.querySelector('[data-network-canvas]');
  const detail = root.querySelector('[data-network-detail]');
  const restoreFocus = canvas.contains(document.activeElement) || detail.contains(document.activeElement);
  const previous = narrativeNetworkSelection;
  const knownNodes = new Set(narrativeNetworkVisible);
  if (control.hasAttribute('data-network-reset')) {
    resetNarrativeNetwork();
  } else if (control.dataset.networkNode) {
    expandNarrativeNetwork(control.dataset.networkNode);
  } else {
    narrativeNetworkSelection = {type:'edge', id:control.dataset.networkEdge};
  }
  const {type, id} = narrativeNetworkSelection;
  const selected = '[data-network-'+type+'="'+id+'"]';
  const animate = narrativeNetworkMotionAllowed() ? window.Motion?.animate : null;
  if (knownNodes.size !== narrativeNetworkVisible.size || [...narrativeNetworkVisible].some(node => !knownNodes.has(node))) {
    const previousSvg = canvas.querySelector('svg');
    canvas.innerHTML = narrativeNetworkCanvas();
    if (animate && previousSvg) animateNarrativeNetworkExpansion(previousSvg, canvas.querySelector('svg'), animate);
  } else if (previous.type !== type || previous.id !== id) {
    canvas.querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed','false');
    canvas.querySelector(selected)?.setAttribute('aria-pressed','true');
  }
  detail.innerHTML = narrativeNetworkDetail();
  detail.scrollTop = 0;
  if (animate && (previous.type !== type || previous.id !== id)) {
    animate(Array.from(detail.children), {opacity:[0.65,1]}, {duration:0.15, ease:'easeOut'});
  }
  if (restoreFocus) {
    canvas.querySelector(selected)?.focus({preventScroll:true});
  }
  if (type === 'edge' && detail.getBoundingClientRect().top > window.innerHeight - 100) {
    detail.scrollIntoView({block:'start'});
  }
}

document.addEventListener('click',event=>{
  const control = event.target.closest?.('[data-network-node],[data-network-edge],[data-network-reset]');
  if (control) selectNarrativeNetwork(control);
});

document.addEventListener('keydown',event=>{
  const control = event.target.closest?.('[data-network-canvas] [role="button"]');
  if (!control || !['Enter',' '].includes(event.key)) return;
  event.preventDefault();
  selectNarrativeNetwork(control);
});
