'use strict';
// Read-only visual projections. Source/catalogue mutations stay in existing gateways.
const desk={id:null,bundle:null,card:null,market:null,loading:false,error:null,serial:0,window:60,mode:'split_normalized',cursor:null,tab:'records',answer:null,running:false,question:'',scope:null};

function deskPoints(){return desk.market?.status==='ok'?(desk.window?desk.market.points.slice(-desk.window):desk.market.points):[]}
function deskList(){
  if(desk.tab==='candidates')return `<p class="small muted">候选需要先核对原文与语义。</p>${candidateList(4)}`;
  return catalogue.records.length?catalogue.records.map(r=>`<button class="desk-record ${desk.id===r.narrative_id?'selected':''}" data-desk-record="${esc(r.narrative_id)}" aria-pressed="${desk.id===r.narrative_id}"><span class="chip warm">传播待核</span><b>${esc(r.definition.title)}</b><span class="small muted">${r.evidence.length}条关联记录 · 版本${r.version}</span></button>`).join(''):'<div class="empty">尚无已审核档案。先从候选核对原文。</div>';
}
function deskChart(){
  const points=deskPoints();if(!points.length)return `<div class="empty">${desk.loading?'正在读取已保存行情…':desk.error?'行情暂未读出，可刷新视图重试。':'尚无可核验的共同行情。'}</div>`;
  const series=['159995.SZ','510300.SH'].map(s=>points.map(p=>p[desk.mode][s]/points[0][desk.mode][s]*100));
  const min=Math.min(...series.flat()),max=Math.max(...series.flat()),pad=Math.max(1,(max-min)*.12),lo=min-pad,hi=max+pad;
  const x=i=>48+i/Math.max(1,points.length-1)*780,y=v=>230-(v-lo)/(hi-lo)*196;
  let svg='<svg id="desk-chart" viewBox="0 0 860 276" role="img" aria-label="两只ETF的已采价格对照，起点100，不含分红">';
  for(let i=0;i<5;i++){const v=lo+(hi-lo)*i/4;svg+=`<line x1="48" x2="828" y1="${y(v)}" y2="${y(v)}" class="desk-grid"/><text x="40" y="${y(v)+4}" text-anchor="end">${v.toFixed(1)}</text>`}
  series.forEach((values,j)=>{svg+=`<path d="${values.map((v,i)=>`${i?'L':'M'}${x(i).toFixed(2)},${y(v).toFixed(2)}`).join(' ')}" fill="none" stroke="${j?'#8590ad':'#54b89c'}" stroke-width="2.5" ${j?'stroke-dasharray="6 4"':''}/>`});
  for(const a of desk.market.actions){const i=points.findIndex(p=>p.date===a.effective_date);if(i>=0)svg+=`<line x1="${x(i)}" x2="${x(i)}" y1="25" y2="234" stroke="#c2a978" stroke-dasharray="3 4"/><text x="${Math.min(x(i)+5,700)}" y="18">份额拆分</text>`}
  // Place source events only on their actual aligned observed date, never the closest old date.
  const marked=new Set();for(const t of desk.market.narrative?.source_times||[]){for(const [kind,label] of [['published','原文发布'],['available','资料可得']]){const day=t[kind].following_observed_close_dates[0],i=points.findIndex(p=>p.date===day),key=kind+day;if(i>=0&&!marked.has(key)){marked.add(key);svg+=`<line x1="${x(i)}" x2="${x(i)}" y1="34" y2="234" stroke="${kind==='published'?'#b49ecf':'#c2a978'}" stroke-dasharray="2 5"/><text x="${Math.min(x(i)+5,700)}" y="${kind==='published'?31:45}">${label}后已采收盘</text>`}}}
  svg+=`<line id="desk-crosshair" x1="828" x2="828" y1="30" y2="234" stroke="#b8c7d2" stroke-dasharray="3 3"/><text x="48" y="260">${points[0].date}</text><text x="828" y="260" text-anchor="end">${points.at(-1).date}</text></svg>`;
  return `<div class="desk-chart-legend"><span><i></i>159995 · 半导体</span><span><i class="benchmark"></i>510300 · 沪深300</span><span>区间起点100</span></div>${svg}<div id="desk-point" class="desk-point" aria-live="polite"></div><label for="desk-cursor" class="small muted">逐日查看（可用方向键）</label><input id="desk-cursor" type="range" min="0" max="${points.length-1}" value="${desk.cursor??points.length-1}" aria-label="逐日查看行情"><p class="small muted">${points.length}个已采共同日期 · ${desk.mode==='split_normalized'?'仅已核拆分单位校正':'原始价格含份额单位变化'} · 不含分红，不是总回报。</p>`;
}
function deskTimeline(){
  if(!desk.bundle)return '<p class="small muted">选择一个叙事档案，联动查看原文与时间。</p>';
  const r=desk.bundle.dossier.record,current=r.evidence.filter(e=>e.version===r.version&&e.relation!=='related_context');
  return `<div class="desk-timeflow">${[['原文发布',current[0]?.candidate.published_at],['资料可得',current[0]?.candidate.available_at],['审核建档',r.first_registered_at]].map(([l,t])=>`<div><span>${l}</span><b>${fmt(t)}</b></div>`).join('')}<div class="pending"><span>后续观测</span><b>等待真实资料积累</b></div></div><p class="small muted">展示当前定义首条关联来源的记录时间，不能视为叙事在全市场的诞生时间。</p>`;
}
function deskMechanism(){
  if(!desk.bundle)return '<p class="small muted">档案保留“原因 → 结果”、条件和原文证据。</p>';
  const d=desk.bundle.dossier,r=d.record,o=desk.bundle.observations;
  return `<div class="desk-mechanism"><div><span>来源提出的原因</span><b>${esc(r.definition.cause)}</b></div><span class="mechanism-arrow" aria-hidden="true">→</span><div><span>来源预期的结果</span><b>${esc(r.definition.effect)}</b></div></div><p class="small muted">条件：${esc(specified(r.definition.condition))} · 期限：${esc(specified(r.definition.horizon))}</p><div class="desk-evidence-counts"><span><b>${o.source_documents}</b>关联来源</span><span><b>${o.publication_days.length}</b>原文发布日期</span><span><b>${o.recovered_provider_accounts??'未知'}</b>可核平台账号</span></div><p class="small muted">来源数与账号数不能直接说明传播、认可或热度；行业关联及价格影响尚待核对。</p><div class="actions"><button data-desk-open="${esc(r.narrative_id)}">原文与完整档案 →</button><button data-market-record="${esc(r.narrative_id)}">持仓与行情依据</button></div>`;
}
function deskAssistant(){
 const r=desk.bundle?.dossier.record,c=desk.card;
 return `<div class="desk-agent-title"><span class="agent-orbit">◎</span><div><h2>叙事研究卡</h2><span class="small muted">原文与开发复核</span></div></div><p>${r?esc(r.definition.title):'选择一个叙事档案，查看研究依据。'}</p>${c?`<details class="desk-review"><summary>最近复核研究卡</summary><span class="chip warm">Codex开发复核 · 非独立金标准</span><p>${esc(c.reviewed_answer_chinese)}</p><p class="small muted">复核 ${fmt(c.reviewed_at)}；原模型回答另存。</p></details>`:'<p class="small muted">当前尚无已复核研究卡。</p>'}<p class="small muted">在叙事或ETF上停留1秒，研究对话会联想相关问题。对话框保留输入与会话，切换页面也可继续。</p><button class="primary" ${r?`data-open-context-chat="${esc(r.narrative_id)}"`:'disabled'}>围绕这条叙事对话</button>`;
}

function headlineHero(){return typeof renderHeadlineHero==='function'?renderHeadlineHero():'<div class="empty">正在读取头条…</div>'}
function headlineCandidates(){
  const rows=catalogue.candidates.filter(c=>c.status==='pending_review');
  return `<section class="headline-feed"><div class="feed-section-heading"><div><div class="eyebrow">NARRATIVE WATCH</div><h2>值得继续核对的解释</h2></div><button class="subtle" data-page="narratives">全部 ${rows.length} 条线索 →</button></div><p class="feed-caption">这些是已采材料中的解释候选，传播与ETF关联仍待核对。</p><div class="headline-cards">${rows.slice(0,3).map((c,i)=>`<article class="headline-card" data-chat-kind="candidate" data-chat-id="${esc(c.candidate_id)}" data-chat-label="${esc(c.edge.cause+' → '+c.edge.effect)}"><div class="headline-card-meta"><span>${esc(candidateSource(c))}</span><span>${c.edge.support_type==='explicit'?'待核解释':'待核关系'}</span></div><h3>${esc(c.title||c.edge.cause)}</h3><p>${esc(c.edge.cause)} → ${esc(c.edge.effect)}</p><div class="headline-card-footer"><span>原文 ${fmt(c.published_at)}</span><button class="subtle" data-candidate="${esc(c.candidate_id)}" aria-label="核对第${i+1}条线索原文">核对原文 ↗</button></div></article>`).join('')||'<div class="empty">当前没有待核候选。</div>'}</div></section>`;
}
function renderResearchWorkbench(){
  const n=state.inventory,last=deskPoints().at(-1),date=last?.date||'待读取';
  return `<div class="home-heading"><div><div class="eyebrow">NARRATIVE RADAR</div><h2>叙事首页</h2></div><span>${catalogue.records.length} 个研究档案 · ${n.pending_catalogue_candidates} 条待核线索</span></div>${headlineHero()}${headlineCandidates()}<section class="home-etfs"><div class="feed-section-heading"><div><div class="eyebrow">ETF CONTEXT</div><h2>把解释放回市场背景</h2></div><button class="subtle" data-page="market">完整ETF对照 ↗</button></div><div class="desk-tickers"><div><span>观察对象</span><strong>159995 <small>半导体ETF</small></strong><b>${last?Number(last.prices['159995.SZ']).toFixed(3):'—'}</b><small>原始收盘 · ${date}</small></div><div><span>宽基对照</span><strong>510300 <small>沪深300ETF</small></strong><b>${last?Number(last.prices['510300.SH']).toFixed(3):'—'}</b><small>原始收盘 · ${date}</small></div></div></section>${typeof renderSubscriptionUpdates==='function'?renderSubscriptionUpdates():''}<div class="desk-footnote"><span>${n.captured_text_versions}个本次已采文字版本 · ${n.in_window_text_versions}个窗口内版本，非全平台讨论量。</span><button class="subtle" data-page="sources">查看来源与覆盖 →</button></div>${desk.error?'<p role="alert" class="notice warm">部分研究资料未读取完成，请刷新视图。</p>':''}`;
}
async function loadResearchWorkbench(){
  if(page!=='overview')return;
  if(!catalogue.records.some(r=>r.narrative_id===desk.id))desk.id=catalogue.records[0]?.narrative_id||null;
  const id=desk.id,serial=++desk.serial,revision=catalogue.revision;const scope=revision+'|'+catalogue.scope.dataset_id+'|'+id;if(desk.scope!==scope){desk.answer=null;desk.scope=scope}desk.loading=true;desk.error=null;
  try{const [market,bundle,review]=await Promise.all([api('/api/market/context',id?{narrative_id:id}:{}),id?api('/api/narrative/observations',{narrative_id:id}):null,id?api('/api/research/card',{narrative_id:id}):null]);
    if(serial!==desk.serial||id!==desk.id||revision!==catalogue.revision)return;
    desk.market=market;desk.bundle=bundle;desk.card=review?.card||null;
  }catch(e){if(serial===desk.serial){desk.error=e.message;desk.market=null;desk.bundle=null;desk.card=null}}
  finally{if(serial===desk.serial){desk.loading=false;if(page==='overview')render()}}
}
function showDeskPoint(index){
  const p=deskPoints(),i=Math.max(0,Math.min(p.length-1,Number(index)));if(!p.length||!Number.isFinite(i))return;
  desk.cursor=i;const v=p[i];$('desk-point').innerHTML=`<b>${esc(v.date)}</b><span>159995 <strong>${Number(v.prices['159995.SZ']).toFixed(3)}</strong></span><span>510300 <strong>${Number(v.prices['510300.SH']).toFixed(3)}</strong></span><small>原始收盘价</small>`;
  $('desk-cursor').value=i;const hair=$('desk-crosshair'),x=48+i/Math.max(1,p.length-1)*780;hair.setAttribute('x1',x);hair.setAttribute('x2',x);
}
function bindResearchWorkbench(){
  if(page!=='overview')return;
  if($('desk-cursor')){$('desk-cursor').oninput=e=>showDeskPoint(e.target.value);showDeskPoint(desk.cursor??deskPoints().length-1)}
  if($('desk-chart'))$('desk-chart').onpointermove=e=>{const r=e.currentTarget.getBoundingClientRect(),pos=(e.clientX-r.left)/r.width*860;showDeskPoint(Math.round((pos-48)/780*(deskPoints().length-1)))};
  if($('desk-mode'))$('desk-mode').onchange=e=>{desk.mode=e.target.value;render()};
  if($('desk-question'))$('desk-question').oninput=e=>{desk.question=e.target.value};const run=$('desk-ask-form')?.querySelector('.desk-run');if(run){run.disabled=!desk.bundle||desk.running;run.textContent=desk.running?'正在分析…':'查原文并分析'};if($('desk-ask-form'))$('desk-ask-form').onsubmit=guarded(async e=>{e.preventDefault();if(!desk.bundle)throw Error('请先选择已审核档案。');selectedRecord=desk.id;desk.answer=null;await startJob({mode:'analyze',narrative_id:desk.id,question:$('desk-question').value},'desk-answer')});
}
document.addEventListener('click',guarded(async e=>{
  const tab=e.target.closest('[data-desk-tab]');if(tab){desk.tab=tab.dataset.deskTab;render();return}
  const win=e.target.closest('[data-desk-window]');if(win){desk.window=Number(win.dataset.deskWindow);desk.cursor=null;render();return}
  const prompt=e.target.closest('[data-desk-prompt]');if(prompt){desk.question=prompt.dataset.deskPrompt;$('desk-question').value=desk.question;$('desk-question').focus();return}
  const row=e.target.closest('[data-desk-record]');if(row){desk.id=row.dataset.deskRecord;desk.bundle=null;desk.card=null;desk.market=null;desk.answer=null;desk.question='';selectedRecord=null;desk.loading=true;render();await loadResearchWorkbench();return}
  const open=e.target.closest('[data-desk-open]');if(open){page='narratives';location.hash=page;render();await showRecord(open.dataset.deskOpen)}
}));
