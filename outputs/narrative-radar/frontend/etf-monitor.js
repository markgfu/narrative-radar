'use strict';
const etfDesk={state:null,selected:'159995.SZ',enabled:true,polling:false,timer:null,research:null,narrativeChoice:undefined,researchLoading:false,researchError:null,researchStale:false,trackingItems:[],trackingListError:null,registeredResearchError:null,records:[],serial:0,papers:null,paperCategory:'all',ruleDraft:null,linkDraft:'',linkDrafts:new Map(),savingLinks:new Set(),folds:{}};
const etfResearchPages=['etfs'];
const etfLinkKey=(symbol,id)=>symbol+'/'+id;
function currentETFResearch(){const r=etfDesk.research;return r&&(!r.symbol||r.symbol===selectedWatch()?.symbol)?r:null}
function rememberETFDrafts(){const reason=$('etf-link-reason'),r=currentETFResearch();if(reason&&r?.selected_narrative){const key=reason.dataset?.etfLinkKey||etfLinkKey(selectedWatch().symbol,r.selected_narrative.narrative_id);etfDesk.linkDrafts.set(key,reason.value)}if($('etf-day-threshold')&&$('etf-minute-threshold'))etfDesk.ruleDraft={day_change_pct:$('etf-day-threshold').value,minute_change_pct:$('etf-minute-threshold').value}}
function resetETFResearch(){rememberETFDrafts();++etfDesk.serial;etfDesk.research=null;etfDesk.researchError=null;etfDesk.researchStale=false;etfDesk.researchLoading=false}
function acceptETFResearch(next,previous){const before=previous?.selected_narrative,after=next?.selected_narrative,scan=r=>r?.topic_view?.scan?.id||r?.topic_view?.scan?.scan_id||null;if(before?.narrative_id===after?.narrative_id&&(before?.version!==after?.version||scan(previous)!==scan(next))&&typeof alignmentDesk!=='undefined'){alignmentDesk.selectedEvent=null;alignmentDesk.selectedTime=null}etfDesk.research=next}
function etfFold(key,title,body){return `<details class="surface etf-workspace-fold" data-etf-fold="${key}" ${etfDesk.folds[key]?'open':''}><summary>${title}</summary><div class="etf-fold-body">${body}</div></details>`}
async function openETFWorkspace(symbol,narrativeId=null){if(!(etfDesk.state?.watchlist||[]).some(w=>w.symbol===symbol)){notice('请先把这只ETF加入我的自选，再查看关联观察。',true);return false}resetETFResearch();etfDesk.selected=symbol;etfDesk.narrativeChoice=narrativeId||null;page='etfs';if(location.hash!=='#etfs'){if(typeof history!=='undefined'&&history.pushState)history.pushState(null,'','#etfs');else location.hash='etfs'}render();await loadETFResearch();return true}
function tradingClock(){const d=new Date(Date.now()+8*3600000),m=d.getUTCHours()*60+d.getUTCMinutes();return ![0,6].includes(d.getUTCDay())&&((m>=570&&m<690)||(m>=780&&m<900))}
const pct=v=>typeof v==='number'&&Number.isFinite(v)?(v>0?'+':'')+v.toFixed(2)+'%':'—';
const price=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(v<10?3:2):'—';
function quoteFresh(q){const age=Date.now()-Date.parse(q?.quote_at);return Boolean(q?.fresh&&Number.isFinite(age)&&age>=-5000&&age<=180000)}
const movementClass=q=>!quoteFresh(q)?'quote-muted':Number(q?.change_pct)>0?'quote-up':Number(q?.change_pct)<0?'quote-down':'quote-flat';
function selectedWatch(){const rows=etfDesk.state?.watchlist||[];return rows.find(r=>r.symbol===etfDesk.selected)||rows[0]||null}
function monitorLabel(){if(!etfDesk.enabled)return '监测已暂停';if(document.hidden)return '后台暂停';return tradingClock()?'每分钟监测':'非交易时段暂停'}
function renderETFStrip(){const el=$('etf-watch-strip');if(!el)return;const s=etfDesk.state;el.innerHTML=s?`<div class="watch-strip-heading"><span class="watch-status-dot ${etfDesk.enabled&&tradingClock()?'enabled':''}"></span><b>我的ETF</b><small>${monitorLabel()}</small></div><div class="watch-strip-items">${s.watchlist.map(w=>{const q=s.quotes.find(q=>q.symbol===w.symbol),known=['159995.SZ','510300.SH'].includes(w.symbol);return `<button data-etf-focus="${esc(w.symbol)}" class="watch-strip-item ${movementClass(q)}" ${known?`data-chat-kind="etf" data-chat-id="${w.symbol}" data-chat-label="${esc(w.name+' · '+w.symbol.slice(0,6))}"`:''}><span>${esc(w.name)} <small>${w.symbol.slice(0,6)}</small></span><b>${price(q?.last)}</b><strong>${pct(q?.change_pct)}</strong><small>${quoteFresh(q)?'报价 '+fmt(q.quote_at).split(' ').at(-1):q?'已存快照 · 当前不可提醒':'等待行情'}</small></button>`}).join('')}</div><div class="watch-strip-actions"><button data-etf-alerts class="${s.alerts.some(a=>a.status!=='acknowledged')?'has-alerts':''}">异动提醒 <b>${s.alerts.filter(a=>a.status!=='acknowledged').length}</b></button></div>`:'<span class="muted">正在读取ETF自选…</span>'}
function monitorHeading(title,description){return `<div class="page-head"><div><div class="eyebrow">ETF / NARRATIVE RESEARCH</div><h1>${title}</h1><p>${description}</p></div><div class="monitor-controls"><button data-etf-refresh ${etfDesk.polling?'disabled':''}>${etfDesk.polling?'更新中…':'更新行情 ↻'}</button></div></div>`}
function etfSelection(){return `<label class="etf-selection">观察ETF <select id="etf-selected">${(etfDesk.state?.watchlist||[]).map(w=>`<option value="${w.symbol}" ${w.symbol===selectedWatch()?.symbol?'selected':''}>${esc(w.name)} · ${w.symbol.slice(0,6)}</option>`).join('')}</select></label>`}
function quotePanel(){const w=selectedWatch(),q=etfDesk.state?.quotes.find(q=>q.symbol===w?.symbol);if(!w)return '<div class="empty">请添加一只ETF。</div>';return `<section class="surface etf-quote-detail"><div class="section-title"><div><div class="eyebrow">LIVE OBSERVATION</div><h2>${esc(w.name)} <small>${w.symbol}</small></h2></div><span class="chip ${quoteFresh(q)?'':'grey'}">${quoteFresh(q)?(q.alert_eligible&&tradingClock()?'新鲜报价 · 可判断规则':'新鲜报价 · 提醒资格不足'):q?'当前不具备提醒条件':'暂无报价'}</span></div><div class="quote-big ${movementClass(q)}"><strong>${price(q?.last)}</strong><b>${pct(q?.change_pct)}</b><span>相对提供方昨收</span></div><div class="quote-facts"><span>昨收 <b>${price(q?.previous_close)}</b></span><span>行情时间 <b>${fmt(q?.quote_at)}</b></span><span>本机取得 <b>${fmt(q?.acquired_at)}</b></span><span>累计成交金额 <b>${q?.turnover_cny!=null?(q.turnover_cny/1e8).toFixed(2)+'亿元':'未知'}</b></span></div><p class="small muted">${q?'报价来源 '+esc(q.provider||'公开报价'):'尚无有效报价。'}</p></section>`}
function renderETFAlertRow(a){return `<article class="etf-alert ${a.status==='acknowledged'?'acknowledged':''}"><span class="alert-dot"></span><div><h3>${esc(a.name||a.symbol)} · ${a.rule_type==='minute_change_pct'?'相邻有效观测变动':'相对昨收变动'}</h3><p><b class="${a.value_pct>=0?'quote-up':'quote-down'}">${pct(a.value_pct)}</b> · 触发阈值 ${a.threshold_pct}%${a.first_observation?' · 首次观察超过阈值':''}</p><p class="small muted">行情 ${fmt(a.quote_at)} · 观察 ${fmt(a.observed_at)}</p></div><button data-etf-ack="${esc(a.id)}" ${a.status==='acknowledged'?'disabled':''}>${a.status==='acknowledged'?'已读':'标为已读'}</button></article>`}
function renderAlerts(){
 const rows=etfDesk.state?.alerts||[],unread=rows.filter(a=>a.status!=='acknowledged'),history=rows.filter(a=>a.status==='acknowledged');
 return `<section class="surface etf-alerts-surface" id="etf-alert-history"><div class="section-title"><h2>异动提醒${unread.length?` <span class="etf-unread-count">${unread.length} 条未读</span>`:''}</h2></div>${unread.length?unread.map(renderETFAlertRow).join(''):'<p class="etf-alerts-empty">当前没有未读提醒。</p>'}${history.length?`<details class="etf-alert-history-fold" data-etf-fold="alert-history" ${etfDesk.folds['alert-history']?'open':''}><summary>已读记录 · ${history.length} 条${history.length>30?'（展示最近30条）':''}</summary>${history.slice(0,30).map(renderETFAlertRow).join('')}</details>`:''}</section>`;
}
function etfRulesDirty(){const saved=etfDesk.state?.rules,draft=etfDesk.ruleDraft;return !!(saved&&draft&&(String(draft.day_change_pct)!==String(saved.day_change_pct)||String(draft.minute_change_pct)!==String(saved.minute_change_pct)))}
function renderETFRules(){const s=etfDesk.state;return `<form id="etf-rules-form"><label>相对昨收绝对变动 ≥ (%)<input id="etf-day-threshold" type="number" min="0.1" max="30" step="0.1" value="${esc(etfDesk.ruleDraft?.day_change_pct??s.rules.day_change_pct)}" required></label><label>相邻有效观测绝对变动 ≥ (%)<input id="etf-minute-threshold" type="number" min="0.1" max="10" step="0.1" value="${esc(etfDesk.ruleDraft?.minute_change_pct??s.rules.minute_change_pct)}" required></label><button class="primary">保存规则</button></form><p class="small muted" id="etf-rules-status" ${etfRulesDirty()?'':'hidden'}>有未保存的修改</p><p class="small muted">相邻提醒需要同日、同交易时段、实际报价间隔60—180秒。不是保证恰好一分钟的收益。页面隐藏或关闭后不请求行情；不调用模型或下单。</p><p class="small muted">交易时段为工作日连续交易时钟窗口，节假日日历未独立核验；陈旧提供方时间另行拦截。</p>`}
function etfTopicRecords(symbol=selectedWatch()?.symbol){return etfDesk.trackingItems.filter(w=>w.kind==='topic'&&Array.isArray(w.symbols)&&w.symbols.includes(symbol)).map(w=>({narrative_id:w.id,title:w.title,kind:'topic',version:w.revision}))}
function etfRelatedLinks(){const r=currentETFResearch(),symbol=selectedWatch()?.symbol,topics=etfDesk.trackingItems.filter(w=>w.kind==='topic'&&Array.isArray(w.symbols)&&w.symbols.includes(symbol));if(r?.topic_view?.watch&&!(topics.some(w=>w.id===r.topic_view.watch.id)))topics.push(r.topic_view.watch);return [...(r?.observation_links||[]),...topics.map(w=>({narrative_id:w.id,title:w.title,reason:w.reason,recorded_at:w.updated_at||w.created_at,kind:'topic',definition_revision:w.revision,status:'personal_observation_hypothesis'}))]}
function etfNarrativeSelector(){const r=currentETFResearch(),selected=r?.selected_narrative?.narrative_id||etfDesk.narrativeChoice||'',base=r?.records||etfDesk.records.length&&etfDesk.records||catalogue?.records||[],seen=new Set(),records=[...base,...etfTopicRecords()].filter(n=>!seen.has(n.narrative_id)&&seen.add(n.narrative_id));return `<label class="etf-narrative-picker">选择叙事同轴观察 <select id="etf-narrative-select"><option value="">仅看ETF行情</option>${records.map(n=>`<option value="${esc(n.narrative_id)}" ${n.narrative_id===selected?'selected':''}>${n.kind==='topic'?'个人观察 · ':''}${esc(n.title||n.definition?.title||'已建档叙事')}</option>`).join('')}</select></label>`}
function renderETFRelated(){const r=currentETFResearch(),links=etfRelatedLinks(),seen=new Set(),rows=links.filter(l=>!seen.has(l.narrative_id)&&seen.add(l.narrative_id));return `<section class="surface etf-related" id="etf-related-narratives"><div class="section-title"><div><div class="eyebrow">NARRATIVE OBSERVATIONS</div><h2>相关叙事</h2></div><span class="chip grey">${r?'已显示 '+rows.length+' 条观察关系':'关联资料待读取'}</span></div><p class="small muted">这里显示已建档解释和个人观察中保存的ETF关联；业务与持仓暴露仍待核验。也可选择其他已建档叙事进行时间对照。</p>${etfDesk.trackingListError?`<p class="notice warm">个人观察清单暂未读出：${esc(etfDesk.trackingListError)}。当前列表可能不完整，已建档解释仍可查看。<button data-etf-research-refresh>重读观察清单</button></p>`:''}${etfDesk.registeredResearchError?`<p class="notice warm">已建档解释的关联资料暂未读出：${esc(etfDesk.registeredResearchError)}。当前仍可查看选中的个人观察。</p>`:''}${etfNarrativeSelector()}<div class="etf-related-list">${rows.map(l=>`<article class="etf-related-card ${l.narrative_id===r?.selected_narrative?.narrative_id?'selected':''}"><div><h3>${esc(l.title)}</h3><p>${esc(l.reason)}</p><small>${l.kind==='topic'?'个人观察假说 · 观察版本 '+esc(l.definition_revision):l.status==='definition_changed_requires_review'?'定义已变化，需重新核对':'已建档解释的观察假说'} · 暴露待核 · 保存 ${fmt(l.recorded_at)}</small></div><div class="actions"><button data-etf-narrative-pick="${esc(l.narrative_id)}">本页同轴观察</button><button data-etf-narrative-open="${esc(l.narrative_id)}">打开叙事详情 →</button></div></article>`).join('')||`<div class="empty">${etfDesk.researchLoading?'正在读取已保存的关联观察…':r?'当前已读范围尚无保存的叙事关联。选择已建档叙事后可写下观察假说；个人观察可在其详情中编辑ETF关联。':'关联资料尚未读出，可重新读取后查看。'}</div>`}</div></section>`}
function renderETFLinkForm(r){
 const n=r.selected_narrative,symbol=r.symbol||selectedWatch()?.symbol,etf=(etfDesk.state?.watchlist||[]).find(w=>w.symbol===symbol),etfLabel=(etf?.name||'所选ETF')+(symbol?' · '+symbol:''),key=n?etfLinkKey(symbol,n.narrative_id):'none',foldKey='link:'+key;
 const introduction='记录你为什么关注这个叙事与这只ETF的联系，便于以后核对。';
 if(n?.kind==='topic'){
  const v=r.topic_view,w=v.watch;
  return `<details class="surface etf-link-editor etf-workspace-fold" data-etf-fold="${esc(foldKey)}" ${etfDesk.folds[foldKey]?'open':''}><summary><b>关联理由</b><span class="etf-link-fold-state">已保存 · 个人观察</span><small>${introduction}</small></summary><div class="etf-fold-body"><p class="etf-link-objects"><b>${esc(w.title)}</b><span>↔ ${esc(etfLabel)}</span></p><p class="small muted">个人观察假说 · 观察版本 ${esc(w.revision)}</p><p>${esc(w.reason||'未填写关联理由')}</p><p class="small muted">${v.definition_stale?'当前观察设定已变化，下方材料仍基于旧版冻结扫描，请回叙事详情重新扫描。':'这条理由来自你保存的个人观察设定。'}在叙事详情中编辑理由或ETF会保存新的观察版本；业务与持仓暴露仍待核验。</p><button data-etf-topic-edit="${esc(w.id)}">编辑关联理由 →</button></div></details>`;
 }
 const saved=n?(r.observation_links||[]).find(link=>link.narrative_id===n.narrative_id):null,savedReason=saved?.reason||'',draft=etfDesk.linkDrafts.has(key)?etfDesk.linkDrafts.get(key):savedReason,hasDraft=etfDesk.linkDrafts.has(key)&&draft!==savedReason,saving=n&&etfDesk.savingLinks.has(key),open=saving||(Object.hasOwn(etfDesk.folds,foldKey)?etfDesk.folds[foldKey]:hasDraft),canSave=n&&Number.isInteger(r.catalogue_revision)&&!etfDesk.researchLoading&&!etfDesk.researchStale;
 return `<details class="surface etf-link-editor etf-workspace-fold" data-etf-fold="${esc(foldKey)}" ${open?'open':''}><summary><b>关联理由</b><span class="etf-link-fold-state">${saving?'正在保存…':hasDraft?'有未保存草稿':saved?'已保存 · 展开编辑':'按需填写'}</span><small>${introduction}</small></summary><div class="etf-fold-body">${n?`<p class="etf-link-objects"><b>${esc(n.title||n.definition?.title||'所选叙事')}</b><span>↔ ${esc(etfLabel)}</span></p><p class="small muted">定义 v${esc(n.version??'未知')} · 目录 v${esc(r.catalogue_revision??'未知')}</p><form id="etf-link-form" data-etf-link-key="${esc(key)}"><label>关联理由<textarea id="etf-link-reason" data-etf-link-key="${esc(key)}" required minlength="3" maxlength="500" placeholder="例如：想核对AI采用是否改变该ETF所覆盖行业的用工需求">${esc(draft)}</textarea></label><button ${canSave&&!saving?'':'disabled'}>${saving?'正在保存…':'保存关联理由'}</button></form>${canSave?'':'<p class="small muted">先读完当前叙事和资料版本，再保存；手写理由已保留。</p>'}<button class="etf-link-detail" data-etf-narrative-open="${esc(n.narrative_id)}">打开叙事详情 →</button>`:'<p class="muted">先选择一个叙事，再记录与当前ETF的关联理由。个人观察可在对应叙事详情中编辑。</p>'}<p class="small muted">这是你的观察理由，业务联系和实际影响还需要材料验证。</p></div></details>`;
}
function renderETFSourceHistory(r){if(r.topic_view){const v=r.topic_view;return etfFold('sources','观察原文',`${(v.evidence||[]).map(d=>`<article class="linkage-source"><b>${esc(d.title||'已存来源文字')}</b><p class="small muted">原文 ${fmt(d.published_at)}<br>本项目可得 ${fmt(d.available_at)}</p>${link(d.url,'原文')}</article>`).join('')||'<p class="muted">此观察尚无已保存的材料扫描。</p>'}<button data-etf-narrative-open="${esc(v.watch.id)}">在叙事详情核对原文与归属 →</button>`)}return etfFold('sources','叙事原文与档案入口',`${(r.source_events||[]).length?r.source_events.map(s=>`<article class="linkage-source"><b>${esc(s.title)}</b><p class="small muted">原文 ${fmt(s.published_at)}<br>本项目可得 ${fmt(s.available_at)}</p>${link(s.url,'原文')}</article>`).join(''):'<p class="muted">所选范围尚无可展示的叙事原文。</p>'}${r.selected_narrative?.narrative_id?`<button type="button" class="subtle" data-record-history="${esc(r.selected_narrative.narrative_id)}">档案版本与历史记录 →</button>`:''}`)}
function renderETFResearchWorkspace(){const r=currentETFResearch();return renderETFRelated()+(etfDesk.researchError?`<div class="notice warm" role="status">本次叙事资料读取未完成：${esc(etfDesk.researchError)}。${r?'下方保留同一ETF和叙事的上次快照，暂不能保存关联。':'尚未显示其他ETF或叙事的旧详情。'}<button data-etf-research-refresh>重新读取</button></div>`:'')+(etfDesk.researchLoading&&!r?'<div class="empty" role="status">正在读取当前ETF与叙事的固定资料…</div>':r?`<p class="etf-research-clock small muted">${r.topic_view?'个人观察材料可得截止':'叙事资料截止'} ${fmt(r.research_as_of)} · ${r.topic_view?'本机读取':'本次读取'} ${fmt(r.as_of)}。${etfDesk.researchLoading?'正在更新同一范围；保留上次快照。':'盘中行情独立更新。'}相关系数与因果影响尚未估计。</p>${typeof renderAlignedDesk==='function'?renderAlignedDesk(r):''}${renderETFLinkForm(r)}${renderETFSourceHistory(r)}`:'<div class="empty">正在准备这只ETF的关联资料。<button data-etf-research-refresh>读取关联资料</button></div>')}
function renderETFResearchFold(){
 const direct=typeof location!=='undefined'&&['#linkage','#etfs/research'].includes(location.hash);
 const r=currentETFResearch(),symbol=selectedWatch()?.symbol,key='research:'+symbol+(direct?'/direct':''),n=r?.selected_narrative,linkKey=n?etfLinkKey(symbol,n.narrative_id):null,saved=n?(r.observation_links||[]).find(item=>item.narrative_id===n.narrative_id)?.reason||'':'',dirty=linkKey&&etfDesk.linkDrafts.has(linkKey)&&etfDesk.linkDrafts.get(linkKey)!==saved,saving=linkKey&&etfDesk.savingLinks.has(linkKey),error=etfDesk.researchError||etfDesk.trackingListError||etfDesk.registeredResearchError,open=Boolean((etfDesk.folds[key]??direct)||dirty||saving||error);
 const status=saving?'正在保存关联理由':dirty?'有未保存的关联理由':error?'部分资料暂不可用':etfDesk.researchLoading?'正在读取资料':n?n.title||n.definition?.title||'已选叙事':'选择叙事后查看原文与时间对照';
 return `<details class="surface etf-workspace-fold etf-research-disclosure" data-etf-fold="${esc(key)}" ${open?'open':''}><summary><span>叙事与时间对照</span><small>${esc(status)}</small></summary><div class="etf-fold-body etf-workspace">${renderETFResearchWorkspace()}</div></details>`;
}
function renderETFMaterialsFold(){
 if(typeof renderSeedHint!=='function')return '';
 const symbol=selectedWatch()?.symbol,key='materials:'+symbol,j=typeof seedJob==='function'?seedJob():null,busy=typeof seedBusy==='function'&&seedBusy(symbol,j),error=typeof seedDesk!=='undefined'&&(seedDesk.startErrors?.get(symbol)||seedDesk.listError),known=typeof seedDesk!=='undefined'&&seedDesk.listLoaded,open=Boolean(etfDesk.folds[key]||busy||error),status=busy?'正在收集，保留本批进度':error?'采集状态需检查':j?(typeof seedStates!=='undefined'?seedStates[j.state]||j.state:j.state):known?'尚未收集首批材料':'正在读取已有采集记录';
 return `<details class="surface etf-workspace-fold etf-materials-disclosure" data-etf-fold="${esc(key)}" ${open?'open':''}><summary><span>相关材料</span><small>${esc(status)}</small></summary><div class="etf-fold-body">${renderSeedHint()}</div></details>`;
}
function renderETFMonitor(){
 const s=etfDesk.state;
 return `<div class="etf-main-workspace">${monitorHeading('我的ETF','查看行情、收益风险和披露持仓，从公司提及回到叙事原文。')}${s?`<div class="etf-page-toolbar">${etfSelection()}${s.watchlist.length?'':'<a href="#settings/etf">到设置添加ETF →</a>'}<button type="button" data-page="forecast">预测实验 →</button></div>${s.polling?.status==='failed'?'<div class="notice warm">行情更新失败，当前显示最近保存的报价。</div>':''}${quotePanel()}${typeof renderETFAnalytics==='function'?renderETFAnalytics():''}${renderAlerts()}<div class="etf-secondary-workspace">${renderETFMaterialsFold()}${renderETFResearchFold()}</div>`:'<div class="empty">正在读取ETF监测配置…</div>'}</div>`;
}
function liveChart(history){const rows=history?.rows||[];if(rows.length<2)return '<div class="empty">等待至少两次有效且不同报价时点的观测，再绘制盘中线。</div>';const v=rows.map(r=>r.last),lo=Math.min(...v),hi=Math.max(...v),pad=Math.max((hi-lo)*.1,.001),min=lo-pad,max=hi+pad;const start=Date.parse(rows[0].quote_at),end=Date.parse(rows.at(-1).quote_at),x=r=>45+(Date.parse(r.quote_at)-start)/Math.max(end-start,1)*800,y=r=>205-(r.last-min)/(max-min)*170;return `<svg class="etf-live-chart" viewBox="0 0 880 255" role="img" aria-label="实际保存的盘中报价线"><polyline points="${rows.map(r=>x(r)+','+y(r)).join(' ')}" fill="none" stroke="#348466" stroke-width="2.4"/>${rows.map(r=>`<circle cx="${x(r)}" cy="${y(r)}" r="3" fill="#348466"><title>${esc(r.quote_at)} · ${r.last}</title></circle>`).join('')}<text x="45" y="238">${esc(fmt(rows[0].quote_at))}</text><text x="845" y="238" text-anchor="end">${esc(fmt(rows.at(-1).quote_at))}</text></svg><p class="small muted">${rows.length}个真实报价时点；按实际时间距离绘制，观测缺口不补造分钟数据。</p>`}
const forecastDesk={items:null,sourceOptions:[],watches:[],watch:'',watchError:null,id:'',topic:'',scope:'common',layout:'score_only',
  offset:0,penalty:1,result:null,busy:false,error:null,serial:0,settingsOpen:false,linkedDate:null,assetDraft:'',priceUpdate:null};
const forecastStatus={settled:'已走完五天',scored:'已评分',not_frozen:'待冻结',sample_missing:'正文或采集记录不足',
  market_missing:'缺预测用行情',pending_maturity:'未到期',outcome_missing:'已到期 · 缺结算价',insufficient_training:'已到期 · 可用于训练的历史记录不足'};
const forecastReview={included:'纳入复核池',excluded:'排除',pending:'待证',duplicate:'重复'};
const forecastCoverage={complete:'完成',partial:'部分完成',failed:'失败',unrecorded:'无逐日回执'};
const forecastSnapshot=()=>forecastDesk.items?.find(x=>x.id===forecastDesk.id);
const forecastNumber=x=>typeof x==='number'&&Number.isFinite(x)?x.toFixed(2):'—';
const forecastShare=x=>Number.isFinite(x)?(100*x).toFixed(1)+'%':'—';
const forecastEvidenceChannel={orders:'销售订单',procurement:'采购锁供',capacity:'产能',price:'价格'};
function forecastModelName(key,label){
  if(key==='zero')return '假设与基准涨跌相同';
  if(key==='market')return '只看行情';
  if(key==='tn')return '行情＋相关报道占比';
  if(key==='verified'&&label?.includes('严格核实叙事'))return '行情＋有公司资料佐证的报道';
  if(key==='chain'&&label?.includes('减岗'))return '行情＋AI 如何改变工作';
  if(key==='chain'&&label?.includes('合约价'))return '行情＋合约价与现货价';
  return label;
}
function forecastAssetName(symbol,name){
  const names={'159995.SZ':'芯片 ETF','159852.SZ':'软件 ETF','510300.SH':'沪深 300 ETF'};
  const title=names[symbol]||name;
  return title?`${title}（${symbol.split('.')[0]}）`:symbol;
}
function forecastBenchmarkName(item){
  if(item.benchmark_type==='index'){
    return item.benchmark==='000300.SH'?'沪深 300 价格指数（000300）':item.benchmark+' 指数';
  }
  return forecastAssetName(item.benchmark);
}
function forecastSelect(id,title,choices,selected){
  return `<label>${esc(title)} <select id="${id}">${choices.map(([key,text])=>`<option value="${esc(key)}" ${key===selected?'selected':''}>${esc(text)}</option>`).join('')}</select></label>`;
}
function forecastSource(url){
  try{const value=new URL(url);return ['https:','http:'].includes(value.protocol)&&!value.username?
    `<a href="${esc(value.href)}" target="_blank" rel="noopener noreferrer">原出处 ↗</a>`:''}
  catch{return ''}
}
function forecastQuoteInputs(sample){
  return [...new Map(Object.values(sample?.quote_inputs||{}).flat().map(input=>[input.label,input])).values()];
}
function renderForecastRows(result){
  const names=Object.keys(result.model_labels);
  const scored=result.folds.filter(f=>f.state==='scored');
  const foldByDay=new Map(result.folds.map(f=>[f.day,f]));
  const available=names.filter(key=>Number.isFinite(result.metrics[key]?.rmse));
  const best=available.length?Math.min(...available.map(key=>result.metrics[key].rmse)):null;
  const leaders=available.filter(key=>Math.abs(result.metrics[key].rmse-best)<1e-10);
  const allRows=result.rows;
  const count=fn=>allRows.filter(fn).length;
  const missing=count(r=>r.state==='sample_missing'),pending=count(r=>r.settlement==='pending_maturity');
  const notFrozen=count(r=>r.state==='not_frozen'),missingPrices=count(r=>r.state==='market_missing'||r.settlement==='outcome_missing');
  const metrics=names.map(k=>{
    const m=result.metrics[k],strong=m&&Math.abs(m.rmse-best)<1e-10?' class="forecast-best"':'';
    return `<tr${strong}><th scope="row">${esc(forecastModelName(k,result.model_labels[k]))}</th><td>${forecastNumber(m?.rmse)}</td><td>${forecastNumber(m?.mae)}</td><td>${k!=='zero'&&m?m.direction_hits+' / '+scored.length:'—'}</td></tr>`;
  }).join('');
  const daily=allRows.map(r=>{
    const fold=foldByDay.get(r.day),state=fold?.state||r.state;
    return `<tr><th scope="row"><button type="button" class="subtle forecast-date-link" data-forecast-day="${esc(r.day)}" aria-label="处理 ${esc(r.day)}">${esc(r.day)}</button></th><td>${esc(r.freeze.slice(0,16).replace('T',' '))}</td><td>${esc(forecastStatus[state])}
      ${r.settlement!==state&&r.settlement!=='settled'?`<br><small>${esc(forecastStatus[r.settlement])}</small>`:''}</td>
      <td>${r.sample.t}/${r.sample.n} · ${forecastShare(r.sample.values.tn?.[0])}</td><td>${r.sample.extra}</td><td>${r.sample.late}</td>
      <td>${esc(forecastCoverage[r.sample.coverage])}</td><td>${esc(r.entry)} 至 ${esc(r.exit)}</td><td>${forecastNumber(r.actual)}</td><td>
      ${fold?`<details><summary>${fold.training.length} 个训练日</summary><p>${esc(fold.training.join('、')||'无')}</p></details>`:'—'}</td>
      ${names.map(k=>`<td>${forecastNumber(fold?.predictions?.[k])}</td>`).join('')}</tr>`;
  }).join('');
  const accepted=new Set(allRows.flatMap(row=>row.sample.included));
  const directions=Object.values(result.events||{}).filter(event=>event.direction).map(event=>{
    const {channel,sign,reason}=event.direction;
    return `<tr><th scope="row">${esc(event.title)}</th><td>${esc(forecastEvidenceChannel[channel]||channel)} ${sign===1?'+1':'−1'}</td>
      <td>${esc(reason)} · ${forecastSource(event.url)}</td></tr>`;
  }).join('');
  const references=result.documents.map(d=>`<tr><th scope="row">${esc(d.day)}</th><td>${esc(d.title)}<br><small>${esc(d.publisher)} · ${forecastSource(d.url)}</small></td>
    <td>${esc(d.visible_by?.replace('T',' ')||'未知')}</td><td>${esc(d.reviewed_at?.replace('T',' ')||'未记录')}</td><td>${esc(accepted.has(d.id)?'进入日样本':forecastReview[d.status])}
    ${d.pool==='extra'?' · 补充':''}</td><td>${esc(d.reason)}</td><td>${(d.events||[]).map(key=>{const event=result.events[key];return event?`<p>${esc(event.title)} · ${esc(event.visible_by)} · ${forecastSource(event.url)}</p>`:''}).join('')}</td></tr>`).join('');
  const quotes=scored.flatMap(fold=>{
    const sample=allRows.find(row=>row.day===fold.day)?.sample;
    return forecastQuoteInputs(sample).map(({label,latest,prior,change})=>
      `<tr><th scope="row">${esc(fold.day)}</th><td>${esc(label)}</td>
      <td>${esc(prior.day)} · ${esc(prior.price)} 美元 · ${forecastSource(prior.url)}</td>
      <td>${esc(latest.visible_by.slice(0,16).replace('T',' '))} · ${esc(latest.price)} 美元 · ${forecastSource(latest.url)}</td>
      <td>${forecastNumber(change)}%</td></tr>`);
  }).join('');
  const queryList=result.search_queries.map(q=>`<li>${esc(q)}</li>`).join('');
  const coverageRows=Object.entries(result.coverage).map(([day,r])=>`<li>${esc(day)} · ${esc(forecastCoverage[r.status])} · ${esc(r.recorded_at)} · ${esc(r.receipt)}
    ${r.queries?.length?`<ul>${r.queries.map(q=>`<li>${esc(q.query)} · ${q.returned_count} 条 · ${esc(q.result_boundary)}</li>`).join('')}</ul>`:''}</li>`).join('');
  return `<section class="surface forecast-results"><h2>${esc(result.topic_title)} · 回放结果</h2>
    ${scored.length?`<p>已对照 ${scored.length} 段互不重叠的五日行情。${leaders.length?
      `在这批日期里，误差评分最低的是「${esc(leaders.map(key=>forecastModelName(key,result.model_labels[key])).join('、'))}」。`:''}</p>
    <div class="forecast-scroll" tabindex="0" aria-label="各预测方法的误差"><table><thead><tr><th>怎么预测</th><th>误差评分（RMSE）</th><th>平均差多少（MAE）</th><th>猜对领先方向</th></tr></thead><tbody>${metrics}</tbody></table></div>
    <p class="small muted">误差用百分点表示，越小越好。预测偏得越远，对误差评分（RMSE）的影响越大。</p>`:
    '<p class="notice warm">这组选项下还没有可以评分的日期。每次预测至少需要 6 段在当时已经走完的五日行情，并且有对应的报道记录。</p>'}
    <details><summary>逐日配对与每次预测</summary><div class="forecast-scroll" tabindex="0"><table><thead><tr>
      <th>报道日期</th><th>停止纳入时间（北京）</th><th>状态</th><th>相关报道占比（T/N）</th><th>补充篇数</th><th>截止后可见</th><th>采集记录</th><th>五日观察期</th><th>实际收益差（百分点）</th><th>训练记录</th>
      ${names.map(k=>`<th>${esc(result.model_labels[k])}</th>`).join('')}</tr></thead><tbody>${daily}</tbody></table></div></details>
    <details><summary>缺哪些资料和结果</summary><p>正文或采集记录不足 ${missing} 日 · 还没走完五天 ${pending} 日 · 等待冻结 ${notFrozen} 日 · 缺价格 ${missingPrices} 日。</p></details>
    ${quotes?`<details><summary>各评分日采用的存储报价</summary><div class="forecast-scroll" tabindex="0"><table><thead>
      <tr><th>归组日</th><th>报价类型</th><th>比较基期</th><th>最新报价公开时间（北京）</th><th>涨跌</th></tr>
      </thead><tbody>${quotes}</tbody></table></div></details>`:''}
    ${directions?`<details><summary>公司证据的方向编码</summary><div class="forecast-scroll" tabindex="0"><table><thead>
      <tr><th scope="col">证据</th><th scope="col">经济方向</th><th scope="col">判断依据</th></tr></thead><tbody>${directions}</tbody></table></div></details>`:''}
    <details><summary>逐篇复核与经营证据 · ${result.documents.length} 条</summary><div class="forecast-scroll" tabindex="0"><table><thead><tr>
      <th>归组日</th><th>正文</th><th>最晚可见</th><th>实际复核</th><th>处理</th><th>依据</th><th>经营证据</th></tr></thead><tbody>${references}</tbody></table></div></details>
    <details><summary>采集规则、标签和行情来源</summary><p>${esc(result.definition)}</p><p>${esc(result.sampling_rule)}</p><p>${esc(result.review_rule)}</p>
      ${queryList?`<ul>${queryList}</ul>`:''}${coverageRows?`<ul>${coverageRows}</ul>`:'<p>这批资料没有逐日检索执行回执。</p>'}
      <p>${esc(result.price_source)}</p><p>${esc(result.calendar_source)}</p></details></section>`;
}
function renderForecastSources(item){
  if(!item?.standard_replay||window.guestShare||!forecastDesk.sourceOptions.length)return '';
  const topic=item.topics.find(t=>t.id===forecastDesk.topic);
  if(!topic)return '';
  const config=topic.source_config||{sources:['saved','authority'],queries:topic.search_queries||[],article_urls:[]};
  const choices=forecastDesk.sourceOptions.map(({id,title})=>
    `<label class="forecast-op-check"><input type="checkbox" name="source" value="${esc(id)}" ${config.sources.includes(id)?'checked':''}> ${esc(title)}</label>`
  ).join(' ');
  return `<details><summary>设置采集来源与检索词</summary>
    <form id="forecast-sources" class="forecast-op-form">
      <p class="small muted">按所选来源的公开栏目检索，也可另行登记保留原顺序的检索结果。复核后需人工确认本轮覆盖范围。</p>
      <fieldset><legend>采集来源</legend>${choices}</fieldset>
      <label>检索词（每行一组，最多六组）<textarea name="queries" rows="3" required>${esc(config.queries.join('\n'))}</textarea></label>
      <label>待核原文网址（可选，每行一个）<textarea name="article_urls" rows="2">${esc((config.article_urls||[]).join('\n'))}</textarea></label>
      <p class="small muted">保存为「${esc(topic.title)}」的前瞻实验版本，在实验明细查看预测。</p>
      <button type="submit" ${forecastDesk.busy?'disabled':''}>保存采集配置</button>
    </form></details>`;
}
function renderForecastSettings(item){
  return `<details id="forecast-settings" class="forecast-settings" ${forecastDesk.settingsOpen?'open':''}>
    <summary>研究设置与资料管理</summary>
    ${item&&!item.standard_replay?`<div class="forecast-setting-fields">
      ${forecastSelect('forecast-scope','用哪些日期',[['common','各主题都有资料的日期'],['selected','只看这个主题有资料的日期']],forecastDesk.scope)}
      ${forecastSelect('forecast-layout','哪些五日时段不能重叠',[['score_only','只让评分的时段错开'],['both','训练和评分的时段都错开']],forecastDesk.layout)}
      ${forecastSelect('forecast-offset','从哪组日期开始评分',[0,1,2,3,4].map(x=>[x,'偏移 '+x]),forecastDesk.offset)}
      ${forecastSelect('forecast-penalty','岭回归参数',[1,3].map(x=>[x,'λ = '+x]),forecastDesk.penalty)}
    </div>` : ''}
    ${item?`
    <p class="small muted">${item.price_basis==='unadjusted_price'?'使用当时的成交价格（不复权）。':'使用复权价格。'}
    ${item.timing==='public_history'?'按历史公开时间回放，部分日期没有当时的复核记录。':'按实际采集和复核记录回放。'}</p>
    <p class="small muted">${esc(item.collection)}</p>` : ''}
    ${renderForecastSources(item)}
    <p class="small muted">已有复核资料可以导入。新主题也可以直接从叙事跟踪接入。</p>
    <form id="forecast-import" class="etf-page-toolbar"><label>导入实验资料
      <input name="file" type="file" accept=".json,application/json" required></label>
      <button type="submit" ${forecastDesk.busy?'disabled':''}>导入</button>
      ${item?`<button id="forecast-export" type="button" ${forecastDesk.busy?'disabled':''}>下载当前资料</button>`:''}
    </form>
    ${item?`<details><summary>用同一个基准比较另一只 ETF</summary>
      <p class="small">保留 ${esc(forecastBenchmarkName(item))} 的行情和交易日历。补上新 ETF 的行情和已核对的报道，再导入实验。</p>
      <form id="forecast-benchmark-template" class="etf-page-toolbar">
        <label>新 ETF 代码<input name="asset" placeholder="例如 512480.SH" pattern="[0-9]{6}\\.(SH|SZ)" required></label>
        <button type="submit" ${forecastDesk.busy?'disabled':''}>下载新 ETF 底稿</button>
      </form>
    </details>`:''}
    ${forecastDesk.items?`<details><summary>准备另一个主题的资料</summary>
      <p class="small">用当前 ETF 建立新主题实验，再按日期核对报道。已有候选也可下载复核。</p>
      ${forecastDesk.watchError?`<p class="small muted">${esc(forecastDesk.watchError)}</p>`:''}
      ${item&&forecastDesk.watches.length?`<div class="etf-page-toolbar">
        ${forecastSelect('forecast-watch','已跟踪主题',forecastDesk.watches.map(w=>[w.id,w.title]),forecastDesk.watch)}
        ${item.price_basis==='unadjusted_price'?`<button id="forecast-start-topic" type="button" ${forecastDesk.busy?'disabled':''}>使用此主题</button>`:''}
        <button id="forecast-draft" type="button" ${forecastDesk.busy?'disabled':''}>下载候选底稿</button></div>`:''}
      <p><a href="#tracking">打开叙事跟踪 →</a></p></details>`:''}
    <p><a href="#methodology">查看论文依据 →</a></p>
  </details>`;
}
function renderForecast(){
  const item=forecastSnapshot();
  const ready=item&&forecastDesk.topic&&!forecastDesk.busy;
  const benchmark=item?forecastBenchmarkName(item):'';
  const currentTarget=item?forecastAssetName(item.asset,item.asset_name)+' 相对 '+benchmark+' 的五日收益差':'';
  const canSwitch=item?.price_basis==='unadjusted_price';
  const prices=forecastDesk.priceUpdate;
  return `<div class="page-head forecast-page-head"><div>
    <a class="forecast-back" href="#etfs"><span aria-hidden="true">←</span> 返回我的 ETF</a>
    <h1>预测实验</h1>
    <p>预测 ETF 接下来五个交易日会比大盘领先还是落后，看看加上新闻线索能不能猜得更准。</p>
  </div></div>
  <ol class="forecast-guide" aria-label="预测实验的三个步骤">
    <li><span class="forecast-step" aria-hidden="true">1</span><div><b>看报道</b><span>挑出跟主题有关的内容。</span></div></li>
    <li><span class="forecast-step" aria-hidden="true">2</span><div><b>先记下预测</b><span>到截止时间，锁定用到的资料和预测。</span></div></li>
    <li><span class="forecast-step" aria-hidden="true">3</span><div><b>五个交易日后核对</b><span>看哪种方法更接近实际行情。</span></div></li>
  </ol>
  <section class="surface forecast-controls"><h2>选择 ETF 和新闻主题</h2>
    ${forecastDesk.error?`<p role="alert" class="notice warm">${esc(forecastDesk.error)}</p>`:''}
    ${!forecastDesk.items&&!forecastDesk.error?'<p role="status">正在读取已核对的资料…</p>':''}
    ${forecastDesk.items?.length===0?'<p>当前还没有可以回放的资料。</p>':''}
    ${item?`<div class="etf-page-toolbar">
      ${forecastSelect('forecast-snapshot','已保存的实验',forecastDesk.items.map(x=>[x.id,
        x.benchmark==='510300.SH'?x.title+'（510300 历史档案）':x.title]),item.id)}
      ${forecastSelect('forecast-topic','新闻主题',item.topics.map(x=>[x.id,x.title]),forecastDesk.topic)}
    </div>
    <p class="forecast-current-target"><b>本次预测</b> ${esc(currentTarget)}。</p>
    ${canSwitch?`<form id="forecast-switch-etf" class="etf-page-toolbar">
      <label>换一只 ETF <input name="asset" type="text" inputmode="numeric" maxlength="9" autocomplete="off" required placeholder="输入六位代码" value="${esc(forecastDesk.assetDraft)}" ${ready?'':'disabled'}></label>
      <button type="submit" ${ready?'':'disabled'}>换 ETF 并回放</button>
    </form>
    <p class="small muted">新实验以沪深 300 价格指数（000300）为基准，沿用当前主题的已复核报道。</p>`:''}
    ${prices?`<p role="status" class="small ${prices.missing?'notice warm':'muted'}">${prices.filled?'已补齐 '+prices.filled+' 项行情。':''}${prices.missing?'仍缺 '+prices.missing+' 项已到时点的行情，缺价日期会在结果里标出。':!prices.filled?'所需的已到期行情已齐。':''}</p>`:''}
    <p class="small muted">报道日期 ${esc(item.start)} 至 ${esc(item.end)}</p>
    ${item.standard_replay?'<p class="small muted">同一套五日规则比较三种方法：假设与大盘涨跌相同、只看行情、行情加相关报道占比。</p>':
      item.replay_defaults?'<p class="small muted">已载入本实验保存的五日评分设置。</p>':''}
    <div class="forecast-start-actions">
      <div><button id="forecast-run" type="button" class="primary" ${ready?'':'disabled'}>${forecastDesk.busy?'处理中…':'运行历史回放'}</button>
        <small>用过去的数据，看看哪种预测方法误差更小。</small></div>
      <div><button id="forecast-operations" type="button" ${ready?'':'disabled'}>处理日期</button>
        <small>查看已存预测，或按日期补资料、保存预测、结算。</small></div>
      <div><button id="forecast-column-context" type="button">查看栏目日报材料</button>
        <small>按自然日回读，包括周末和休市日。</small></div>
    </div>`:''}
    ${renderForecastSettings(item)}
  </section>
  ${forecastDesk.result?renderForecastRows(forecastDesk.result):''}`;
}
function chooseForecastSnapshot(id,topic=''){
  const previous=forecastSnapshot();
  forecastDesk.id=id;
  const item=forecastSnapshot(),topics=item?.topics||[];
  if(item?.replay_defaults||previous?.replay_defaults){
    Object.assign(forecastDesk,item?.replay_defaults||{scope:'common',layout:'score_only',offset:0,penalty:1});
  }
  forecastDesk.topic=topics.find(t=>t.id===topic)?.id||topics[0]?.id||'';
  forecastDesk.result=null;
  forecastDesk.priceUpdate=null;
}
async function switchForecastETF(event){
  event.preventDefault();
  const item=forecastSnapshot(),topic=forecastDesk.topic;
  if(!item||!topic||forecastDesk.busy)return;
  const asset=event.currentTarget.elements.namedItem('asset').value.trim().toUpperCase();
  forecastDesk.assetDraft=asset;
  forecastDesk.busy=true;forecastDesk.error=null;render();
  let prepared=false;
  try{
    const saved=await api('/api/etf/forecast-replay/prepare',{id:item.id,asset,topic_id:topic});
    if(!forecastDesk.items.some(x=>x.id===saved.snapshot.id))forecastDesk.items.push(saved.snapshot);
    chooseForecastSnapshot(saved.snapshot.id,topic);
    forecastDesk.priceUpdate=saved;
    forecastDesk.assetDraft='';
    prepared=true;
  }catch(error){forecastDesk.error=error.message}
  finally{
    forecastDesk.busy=false;
    if(page==='forecast'){
      if(prepared)await runForecastReplay(false);
      else render();
    }
  }
}
async function exportForecastBenchmarkTemplate(event){
  event.preventDefault();
  const item=forecastSnapshot();
  if(!item||!forecastDesk.topic||forecastDesk.busy)return;
  const asset=event.currentTarget.elements.namedItem('asset').value.trim().toUpperCase();
  const value=await api('/api/etf/forecast-replay/benchmark-template',{id:item.id,asset,topic_id:forecastDesk.topic});
  downloadForecastFile(value,'forecast-'+asset+'-template.json');
}
async function loadForecastReplay(linkedDate){
  if(linkedDate)forecastDesk.linkedDate=linkedDate;
  if(forecastDesk.busy)return;
  forecastDesk.busy=true;
  forecastDesk.error=null;
  try{
    const [list,watches]=await Promise.allSettled([api('/api/etf/forecast-replay/list',{}),
      api('/api/etf/forecast-replay/watches',{})]);
    if(list.status==='fulfilled'){
      forecastDesk.items=list.value.snapshots;
      forecastDesk.sourceOptions=list.value.source_options||[];
      if(!forecastSnapshot())chooseForecastSnapshot(list.value.standard_id||list.value.default_id||forecastDesk.items[0]?.id||'');
    }else forecastDesk.error=list.reason.message;
    if(watches.status==='fulfilled'){
      forecastDesk.watches=watches.value.items;
      if(!forecastDesk.watches.some(w=>w.id===forecastDesk.watch))forecastDesk.watch=forecastDesk.watches[0]?.id||'';
      forecastDesk.watchError=null;
    }else forecastDesk.watchError=watches.reason.message;
  }catch(error){forecastDesk.error=error.message}
  finally{
    forecastDesk.busy=false;
    const requested=forecastDesk.linkedDate;
    forecastDesk.linkedDate=null;
    if(page==='forecast'){
      const selected=requested&&forecastDesk.items?.find(item=>item.id===requested.id&&item.topics.some(topic=>topic.id===requested.topic));
      if(selected)chooseForecastSnapshot(selected.id,requested.topic);
      render();
      if(selected)await openForecastOperations(requested.day);
    }
  }
}
async function runForecastReplay(refresh=true){
  const item=forecastSnapshot();
  if(forecastDesk.busy||!item||!forecastDesk.topic)return;
  const {topic,scope,layout,offset,penalty}=forecastDesk;
  const serial=++forecastDesk.serial;
  forecastDesk.busy=true;forecastDesk.error=null;forecastDesk.result=null;render();
  try{
    if(refresh===true&&item.rolling_calendar){
      forecastDesk.priceUpdate=await api('/api/etf/forecast-replay/refresh-prices',{id:item.id,topic_id:topic});
    }
    const result=await api('/api/etf/forecast-replay/run',{id:item.id,topic_id:topic,scope,layout,offset,penalty,
      ...(item.rolling_calendar||refresh===false?{saved_prices:true}:{})});
    if(result.snapshot?.id!==item.id||result.topic_id!==topic||result.scope!==scope||result.layout!==layout||result.offset!==offset||result.penalty!==penalty)
      throw Error('回放结果与当前选择不一致，请重试。');
    if(serial===forecastDesk.serial)forecastDesk.result=result;
  }catch(error){if(serial===forecastDesk.serial)forecastDesk.error=error.message}
  finally{forecastDesk.busy=false;if(page==='forecast')render()}
}
async function importForecastReplay(event){
  event.preventDefault();
  const file=event.currentTarget.elements.namedItem('file')?.files[0];
  if(!file||forecastDesk.busy)return;
  forecastDesk.busy=true;forecastDesk.error=null;render();
  try{
    if(file.size>1500000)throw Error('复核快照超过 1.5 MB。');
    const {snapshot}=await api('/api/etf/forecast-replay/import',JSON.parse(await file.text()));
    if(!forecastDesk.items)forecastDesk.items=[];
    if(!forecastDesk.items.some(x=>x.id===snapshot.id))forecastDesk.items.push(snapshot);
    chooseForecastSnapshot(snapshot.id);
  }catch(error){forecastDesk.error=error instanceof SyntaxError?'文件不是有效的 JSON。':error.message}
  finally{forecastDesk.busy=false;if(page==='forecast')render()}
}
function downloadForecastFile(value,name){
  const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));
  const link=document.createElement('a');
  link.href=url;link.download=name;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
async function saveForecastSources(event){
  event.preventDefault();
  const form=event.currentTarget,item=forecastSnapshot(),topic=forecastDesk.topic;
  if(!item?.standard_replay||forecastDesk.busy||!topic)return;
  const data=new FormData(form);
  const lines=name=>String(data.get(name)||'').split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
  const sources=data.getAll('source'),queries=lines('queries');
  if(!sources.length||!queries.length)throw Error('请选择至少一个来源，并填写检索词。');
  const submit=form.querySelector('button[type="submit"]');
  if(submit.disabled)return;
  submit.disabled=true;
  try{
    const {snapshot}=await api('/api/etf/forecast-replay/configure-sources',{
      id:item.id,topic_id:topic,sources,queries,article_urls:lines('article_urls')
    });
    if(!forecastDesk.items.some(x=>x.id===snapshot.id))forecastDesk.items.push(snapshot);
    if(page==='forecast'&&forecastDesk.id===item.id&&forecastDesk.topic===topic){
      chooseForecastSnapshot(snapshot.id,topic);
      render();
      notice('已选中保存的前瞻实验，可按日期采集和复核。');
    }
  }finally{submit.disabled=false}
}
async function exportForecastReplay(){
  const item=forecastSnapshot();
  if(!item)return;
  const value=await api('/api/etf/forecast-replay/export',{id:item.id});
  downloadForecastFile(value,'forecast-replay-'+item.id.slice(0,8)+'.json');
}
async function draftForecastReplay(){
  const item=forecastSnapshot(),watch=forecastDesk.watch;
  if(!item||!watch)return;
  const result=await api('/api/etf/forecast-replay/draft',{id:item.id,watch_id:watch});
  downloadForecastFile(result.snapshot,'forecast-review-draft.json');
  if(page==='forecast')notice('已导出 '+result.candidates+' 条待核候选，另有 '+result.omitted+' 条缺可用日期、来源或超出行情范围。');
}
async function startForecastTopic(){
  const item=forecastSnapshot(),watch=forecastDesk.watch;
  if(!item||!watch||forecastDesk.busy)return;
  forecastDesk.busy=true;forecastDesk.error=null;render();
  try{
    const {snapshot}=await api('/api/etf/forecast-replay/start-topic',{id:item.id,watch_id:watch});
    if(!forecastDesk.items.some(x=>x.id===snapshot.id))forecastDesk.items.push(snapshot);
    chooseForecastSnapshot(snapshot.id,watch);
  }catch(error){forecastDesk.error=error.message}
  finally{forecastDesk.busy=false;if(page==='forecast')render()}
}
const forecastOperationsView={current:null,clockTimer:null};
const forecastOpTime=value=>value?value.slice(0,16).replace('T',' '):'—';
const forecastTagNames={A:'任务接手',J:'岗位缩减',R:'反驳替代','C+':'合约价上行','C-':'合约价下行','S+':'现货价上行','S-':'现货价下行'};
const forecastOpSources={ok:'完成',partial:'部分完成',request_failed:'来源暂不可用',read_error:'读取失败',price_conflict:'两家来源报价不一致',
  provider_unavailable:'行情来源暂不可用',unsupported_symbol:'当前来源不支持此代码',manual_verified:'已人工核对',
  transport_error:'来源暂不可用',transport_error_no_retry:'网络请求失败',skipped_after_same_source_failure:'同源失败后未继续',
  no_authority_candidate_in_bounded_results:'本次未找到符合来源范围的候选',failed:'未取得',empty:'没有返回',
  blocked:'来源限制',http_error:'来源返回错误',error:'读取失败',timeout:'来源读取超时',index_quote_manual:'请从指数出处核对并补录点位',
  no_selected_publishers_in_bounded_results:'未找到指定发布方',verified_empty:'本次检索没有返回',
  no_results:'没有返回',empty_index:'来源栏目未列出可核日期的文章',reviewed_bounded_search:'已按登记范围复核',partial_article_parse_failure:'部分正文未能读取'};
const forecastOpReview={target:'纳入 · 命中叙事',adjacent:'纳入 · 相邻正文',exclude:'排除'};
function forecastQuoteLabel(c){return c.day+' · '+c.symbol+' · '+(c.field==='open'?'开盘':'收盘')+(c.instrument==='index'?'点位':'价')}
function forecastOperationsOpen(state){
  return forecastOperationsView.current===state&&page==='forecast'&&$('dialog')?.open;
}
function openForecastOperations(day){
  const item=forecastSnapshot();
  if(!item||!forecastDesk.topic||!day)return;
  const state={item,topic:forecastDesk.topic,day,scope:forecastDesk.scope,layout:forecastDesk.layout,
    penalty:forecastDesk.penalty,data:null,busy:false,message:'',error:false,body:null,folds:new Set()};
  forecastOperationsView.current=state;
  renderForecastOperations(state);
  return loadForecastOperations(state);
}
function forecastOperationSources(sources){
  return (sources||[]).map(s=>{
    const failures=[...(s.articles||[]).filter(article=>article.status==='unverified'),...(s.exclusions||[])];
    const reasons=failures.map(article=>'<li>'+esc(article.reason||'正文或时间待核')+' '+forecastSource(article.url)+'</li>').join('');
    return '<li>'+esc(s.source)+' · '+esc(forecastOpSources[s.status]||s.status)+
      (Number.isInteger(s.returned)?' · 返回 '+s.returned+' 条':'')+(s.reused?' · 沿用已有回执':'')+
      (s.omitted?' · 部分存档未读取':'')+(s.error_type?' · '+esc(s.error_type):'')+
      (Number.isInteger(s.inspected)?' · 已查 '+s.inspected+' 条':'')+
      (s.query?' · '+esc(s.query):s.queries?.length?' · '+esc(s.queries.join('、')):'')+
      (s.url?' '+forecastSource(s.url):'')+
      (reasons?'<details><summary>未纳入原因（'+failures.length+' 条）</summary><ul>'+reasons+'</ul></details>':'')+'</li>';
  }).join('');
}
function renderForecastOperationDetails(v,state,missing){
  const counts=v.sample_counts;
  const candidateRows=lane=>v.candidates.filter(c=>c.lane===lane).map(c=>
    '<li><button type="button" class="subtle" data-forecast-candidate="'+esc(c.id)+'">'+esc(c.title)+'</button>'+
    '<small>'+esc(c.publisher)+' · '+esc(forecastOpTime(c.published_at))+' · '+esc(forecastOpReview[c.review?.decision]||'待复核')+'</small></li>').join('');
  const ahead=candidateRows('prospective'),back=candidateRows('historical');
  const configured=state.item?.topics?.some(t=>t.id===state.topic&&t.source_config);
  const historyLinks=configured&&Date.parse(v.now)>=Date.parse(v.freeze_at)?
    '<details><summary>按原文链接历史回补</summary><form id="forecast-op-history" class="forecast-op-form">'+
    '<label>当日原文网址（每行一个）<textarea name="links" rows="2" required></textarea></label>'+
    '<button type="submit">采集为历史回补</button></form></details>':'';
  const samples='<p class="small">快照原有纳入 '+(counts.included||0)+' 篇'+(counts.late?'，其中冻结后 '+counts.late+' 篇':'')+
    ' · 待核 '+(counts.pending||0)+' 篇 · 排除或重复 '+((counts.excluded||0)+(counts.duplicate||0))+' 篇。'+
    ' 本页冻结前复核纳入 '+v.prospective_admitted+' 篇'+(v.prospective_coverage?'，已确认采集覆盖。':'，尚无本页的冻结前采集覆盖回执。')+'</p>'+
    (v.prospective_gaps?.length&&(!v.frozen||v.frozen.kind==='prospective')?
      '<ul>'+v.prospective_gaps.map(g=>'<li>'+esc(g.title)+' · '+esc(g.reasons.join('、'))+'</li>').join('')+'</ul>':'')+
    (v.coverage?'<p class="small">采集回执 · '+esc(forecastCoverage[v.coverage.status]||v.coverage.status)+' · '+
      esc(v.coverage.receipt)+'</p>':'')+
    (v.snapshot_reasons.length?'<ul>'+v.snapshot_reasons.map(d=>'<li>'+esc(d.title)+' · '+esc(d.reason)+'</li>').join('')+'</ul>':'')+
    (v.attempts.length?'<ul>'+v.attempts.slice().reverse().map(a=>'<li>'+esc(forecastOpTime(a.at))+' · '+
      (a.lane==='historical'?'历史回补':'冻结前补采')+(a.unverified?' · '+a.unverified+' 条缺合格正文或时间':'')+
      (a.duplicates?' · '+a.duplicates+' 条重复':'')+
      '<ul>'+forecastOperationSources(a.sources)+'</ul></li>').join('')+'</ul>':'<p class="small muted">此日还没有补采回执。</p>')+
    (ahead?'<p class="small"><b>冻结前候选</b></p><ul class="forecast-candidates">'+ahead+'</ul>':'')+
    (back?'<p class="small"><b>历史回补</b> · 不计入前瞻样本</p><ul class="forecast-candidates">'+back+'</ul>':'')+
    historyLinks+
    (v.sampling_rule?'<details><summary>采集与复核口径</summary><p class="small">'+esc(v.sampling_rule)+'</p>'+
      '<p class="small">'+esc(v.review_rule)+'</p></details>':'')+
    (v.can_confirm_coverage&&!v.prospective_coverage?
      '<form id="forecast-op-coverage" class="forecast-op-form"><label>实际采集回执<input name="receipt" required maxlength="500" placeholder="填写覆盖范围及可核对的回执"></label><button type="submit">'+(configured?'确认本轮采集范围':'确认已完成全天采集')+'</button><small>请注明已检查的来源和检索范围。</small></form>':'');
  const quotes=missing.length?'<ul>'+missing.map(c=>'<li>'+esc(forecastQuoteLabel(c))+(c.ready?' · 缺失':' · 尚未到时点')+'</li>').join('')+'</ul>':'<p>相关日线字段齐全。</p>';
  const market=quotes+(v.price_attempts.length?'<ul>'+v.price_attempts.slice().reverse().map(a=>'<li>'+
    esc(forecastOpTime(a.at))+' · 补齐 '+a.filled.length+' 笔'+(a.conflicts.length?' · 与已存价格冲突 '+a.conflicts.length+' 笔':'')+
    '<ul>'+forecastOperationSources(a.sources)+a.filled.map(c=>'<li>'+esc(forecastQuoteLabel(c))+' · '+esc(c.value)+
      ' · '+esc(c.source)+(c.url?' · '+forecastSource(c.url):'')+'</li>').join('')+'</ul></li>').join('')+'</ul>':'')+
    (!v.freeze_missed&&missing.some(c=>c.ready)&&v.price_basis==='unadjusted_price'?
      '<details><summary>按原口径手动补录</summary><form id="forecast-op-price-entry" class="forecast-op-form">'+
      '<label>待补价格<select name="cell">'+missing.map((c,i)=>c.ready?'<option value="'+i+'">'+esc(forecastQuoteLabel(c))+'</option>':'').join('')+'</select></label>'+
      '<label>不复权价格或指数点位<input name="value" type="number" min="0.000001" step="any" required></label>'+
      '<label>同日另一价格或点位（已有时必填）<input name="companion" type="number" min="0.000001" step="any"></label>'+
      '<label>可核对的日线来源<input name="url" type="url" required maxlength="1500"></label><button type="submit">保存缺失价格</button></form></details>':'');
  const fold=(key,title,body)=>'<details data-forecast-fold="'+key+'" '+(state.folds.has(key)?'open':'')+'><summary>'+title+'</summary>'+body+'</details>';
  return fold('samples','样本与补采回执'+(v.candidates.length?' · '+v.candidates.length+' 篇':''),samples)+
    fold('prices','行情明细',market);
}
function renderForecastCandidate(v,state){
  const body=state.body,c=v.candidates.find(x=>x.id===body?.id);
  if(!c)return '';
  const review=c.review||{};
  return '<section class="forecast-op-body"><b>'+esc(c.title)+'</b><p class="small">'+esc(c.publisher)+' · 公开 '+
    esc(forecastOpTime(c.published_at))+' · 本页取得 '+esc(forecastOpTime(c.visible_by))+' · '+forecastSource(c.url)+'</p>'+
    (typeof sectorColumnReferenceButtons==='function'?sectorColumnReferenceButtons(c.daily_columns):'')+
    '<pre>'+esc(body.body)+'</pre><form id="forecast-op-review" class="forecast-op-form">'+
    '<label>复核结论<select name="decision">'+Object.entries(forecastOpReview).map(([k,title])=>
      '<option value="'+k+'" '+(review.decision===k||(!review.decision&&k==='exclude')?'selected':'')+'>'+title+'</option>').join('')+'</select></label>'+
    '<label>复核依据<textarea name="reason" maxlength="500" required>'+esc(review.reason||'')+'</textarea></label>'+
    '<label class="forecast-op-check"><input type="checkbox" name="complete" '+(review.complete?'checked':'')+'>已核实完整正文（纳入时必选）</label>'+
    (v.tags.length?'<fieldset><legend>正文明确支持的方向</legend>'+v.tags.map(t=>'<label class="forecast-op-check">'+
      '<input type="checkbox" name="tags" value="'+esc(t)+'" '+(review.tags?.includes(t)?'checked':'')+'>'+esc(forecastTagNames[t]||t)+'</label>').join('')+'</fieldset>':'')+
    '<div class="forecast-op-actions"><button type="submit">'+(c.review_lane==='historical'?'保存历史回补复核':'保存复核')+
    '</button><button type="button" id="forecast-op-body-close">收起正文</button></div></form></section>';
}
function renderForecastOperationReceipt(v,state){
  const f=v.frozen,s=v.settled;
  if(!f)return '';
  const history=f.kind==='historical_replay';
  const summary=history?(s?'历史回放评分':'历史回放预测'):(s?'评分结果':'已保存预测');
  const priceInputs=forecastQuoteInputs(f.sample).map(({label,latest,prior,change})=>
    '<li>'+esc(label)+' · '+esc(prior.price)+' → '+esc(latest.price)+' 美元 · '+forecastNumber(change)+'% · '+
    esc(forecastOpTime(latest.visible_by))+'（北京） · '+forecastSource(latest.url)+'</li>').join('');
  return '<details data-forecast-fold="prediction" '+(s||state.folds.has('prediction')?'open':'')+'><summary>'+
    summary+'</summary><p class="small">'+(f.kind==='prospective'?'实际提前保存的预测':'用历史资料重算的预测')+
    ' · 保存于 '+esc(forecastOpTime(f.at))+' · 参考了 '+f.training.length+' 组历史记录'+
    (s?' · 实际收益差 '+forecastNumber(s.actual)+' 个百分点':'')+'</p>'+
    '<div class="forecast-scroll" tabindex="0"><table><thead><tr><th>怎么预测</th><th>预测的收益差（百分点）</th>'+(s?'<th>离实际差多少（百分点）</th>':'')+
    '</tr></thead><tbody>'+Object.entries(f.predictions).map(([k,value])=>'<tr><th>'+esc(forecastModelName(k,f.model_labels[k]))+'</th><td>'+
    forecastNumber(value)+'</td>'+(s?'<td>'+forecastNumber(s.errors[k]?.absolute)+'</td>':'')+'</tr>').join('')+
    '</tbody></table></div><p class="small muted">收益差等于 ETF 的涨跌幅减去基准涨跌幅。比如 ETF 涨 3%，基准涨 1%，收益差就是 +2 个百分点。</p>'+
    (priceInputs?'<ul class="small">'+priceInputs+'</ul>':'')+
    Object.entries(f.withheld||{}).map(([key,m])=>'<p class="small muted">'+esc(forecastModelName(key,m.label))+'本次没有生成预测。'+esc(m.reason)+'</p>').join('')+
    '<button type="button" class="subtle" id="forecast-op-receipt">下载本日回执</button></details>';
}
function renderForecastOperations(state){
  const v=state.data;
  const past=v&&Date.parse(v.now)>=Date.parse(v.freeze_at),mature=v&&Date.parse(v.now)>=Date.parse(v.maturity);
  const missed=v?.freeze_missed===true,history=v?.frozen?.kind==='historical_replay';
  const canSave=past&&!v.frozen&&!missed&&(v.can_freeze_prospective||!v.strict_freeze);
  const scoreable=v?.frozen&&(!history||!v.strict_freeze);
  const missing=v?[...v.market_missing,...v.outcome_missing]:[],ready=missing.filter(c=>c.ready);
  const sampleWarning=v&&(!past||missed||v.can_freeze_prospective||v.frozen?.kind==='prospective'?
    (v.prospective_gaps?.length??(!v.prospective_admitted||!v.prospective_coverage)):!(v.sample_counts.included>v.sample_counts.late));
  const chip=(title,warm=false)=>'<span class="chip '+(warm?'grey':'')+'">'+title+'</span>';
  const body='<div class="forecast-op"><form id="forecast-op-date" class="forecast-op-actions"><label>报道日期 '+
    '<input type="date" name="day" required value="'+esc(state.day)+'" min="'+esc(state.item.start)+'" max="'+esc(state.item.end)+'"></label>'+
    '<button type="submit">查看日期</button></form>'+
    '<p id="forecast-op-message" class="small '+(state.error?'notice warm':'muted')+'" aria-live="polite">'+esc(state.message)+'</p>'+
    (v?'<p class="small muted">资料截止 '+esc(forecastOpTime(v.freeze_at))+'（北京时间）<br>五日观察期 '+esc(v.entry)+' 开盘至 '+esc(v.exit)+' 收盘</p>'+
      '<div class="forecast-op-actions">'+(sampleWarning?chip('缺正文或采集记录',true):chip('已有报道'))+(!missed&&ready.length?chip('缺行情',true):'')+
      (missed?chip('已错过前瞻冻结，只能历史回补',true):v.frozen?chip(history?'已存历史回放':'前瞻已冻结'):
        chip(!past?'待冻结':v.can_freeze_prospective?'可冻结':'前瞻时段已过',true))+
      (missed?'':history?(v.settled?chip('历史回放已评分'):''):
        chip(v.settled?'已评分':!mature?'未到期':v.frozen&&!v.outcome_missing.length?'待评分':'已到期',!v.settled))+'</div>'+
      '<div class="forecast-op-actions">'+(v.can_collect?'<button type="button" data-forecast-op="collect">'+(past?'历史回补':'补采正文')+'</button>':'')+
      (!missed&&ready.some(c=>c.instrument!=='index'||c.symbol==='000300.SH')&&v.price_basis==='unadjusted_price'?'<button type="button" data-forecast-op="prices">补齐缺失行情</button>':'')+
      (canSave?'<button type="button" class="primary" data-forecast-op="freeze">'+(v.can_freeze_prospective?'冻结并保存预测':'保存历史回放预测')+'</button>':'')+
      (mature&&scoreable&&!v.settled&&!v.outcome_missing.length?'<button type="button" class="primary" data-forecast-op="settle">'+(history?'计算历史回放误差':'结算评分')+'</button>':'')+
      '<button type="button" class="subtle" id="forecast-op-refresh">刷新状态</button></div>'+
      (canSave?'<details><summary>本日保存设置</summary><p class="small muted">用本日所属的日期组（偏移 '+v.offset+'），沿用页面上选择的日期范围和岭回归参数。'+
      (v.can_freeze_prospective&&v.has_verified?'有公司资料佐证的预测方法可在历史回放里查看。':'')+'</p></details>':'')+
      (v.strict_freeze&&!v.frozen&&!missed?'<p class="small muted">前瞻预测须在 '+esc(forecastOpTime(v.prospective_deadline).slice(-5))+' 前保存。到点后可在此查看冻结回执。</p>':'')+
      (!v.strict_freeze&&!past?'<p class="small muted">到资料截止时间后，刷新状态即可保存预测。</p>':'')+
      (v.frozen&&!history&&!mature?'<p class="small muted">第五个交易日收盘后，才能核对预测与实际相差多少。</p>':'')+
      (!missed&&ready.length&&v.price_basis!=='unadjusted_price'?'<p class="small muted">复权日线请按快照原复权规则另导新版。</p>':'')+
      renderForecastOperationReceipt(v,state)+renderForecastCandidate(v,state)+renderForecastOperationDetails(v,state,missing):'')+'</div>';
  modal('处理日期 · '+(state.item.topics.find(t=>t.id===state.topic)?.title||'预测实验'),body);
  const root=$('dialog-body');
  if(!root)return;
  root.querySelectorAll('[data-forecast-fold]').forEach(el=>el.ontoggle=()=>el.open?state.folds.add(el.dataset.forecastFold):state.folds.delete(el.dataset.forecastFold));
  root.querySelectorAll('[data-forecast-op]').forEach(el=>el.onclick=()=>{
    const action=el.dataset.forecastOp;
    if(action==='collect'){state.folds.add('samples');return runForecastOperation(state,action,{request_id:crypto.randomUUID()})}
    if(action==='prices'){state.folds.add('prices');return runForecastOperation(state,action)}
    if(action==='freeze'){
      state.folds.add('prediction');
      return runForecastOperation(state,action,{historical:!v.can_freeze_prospective,scope:state.scope,layout:state.layout,offset:v.offset,penalty:state.penalty});
    }
    return runForecastOperation(state,action);
  });
  root.querySelectorAll('[data-forecast-candidate]').forEach(el=>el.onclick=()=>
    runForecastOperation(state,'document',{candidate:el.dataset.forecastCandidate}));
  if($('forecast-op-body-close'))$('forecast-op-body-close').onclick=()=>{state.body=null;renderForecastOperations(state)};
  if($('forecast-op-refresh'))$('forecast-op-refresh').onclick=()=>loadForecastOperations(state);
  if($('forecast-op-receipt'))$('forecast-op-receipt').onclick=()=>downloadForecastFile({day:v.day,topic_id:v.topic_id,
    frozen:v.frozen,settled:v.settled},'forecast-'+v.topic_id+'-'+v.day+'.json');
  const form=(id,callback)=>{const el=$(id);if(el)el.onsubmit=event=>{event.preventDefault();return callback(new FormData(el))}};
  form('forecast-op-date',data=>{
    if(state.busy)return;
    state.day=data.get('day');state.data=null;state.body=null;state.folds.clear();renderForecastOperations(state);
    return loadForecastOperations(state);
  });
  form('forecast-op-history',d=>{
    const article_urls=String(d.get('links')||'').split(/\r?\n/).map(url=>url.trim()).filter(Boolean);
    if(!article_urls.length)return forecastOperationStatus(state,'请填写待回补的当日原文网址。',true);
    return runForecastOperation(state,'collect',{request_id:crypto.randomUUID(),article_urls});
  });
  form('forecast-op-coverage',d=>runForecastOperation(state,'coverage',{receipt:d.get('receipt')}));
  form('forecast-op-review',d=>runForecastOperation(state,'review',{candidate:state.body.id,decision:d.get('decision'),
    reason:d.get('reason'),complete:d.has('complete'),tags:d.getAll('tags')}));
  clearTimeout(forecastOperationsView.clockTimer);
  if(v?.strict_freeze&&!v.frozen&&!missed){
    const observed=Date.parse(v.now);
    const next=[v.freeze_at,v.prospective_deadline].map(Date.parse).find(time=>time>observed);
    if(next&&next-observed<2**31-1){
      forecastOperationsView.clockTimer=setTimeout(()=>{
        if(forecastOperationsOpen(state)&&$('forecast-op-date'))return loadForecastOperations(state);
      },next-observed+100);
    }
  }
  form('forecast-op-price-entry',d=>{
    const c=missing[Number(d.get('cell'))];
    if(c)return runForecastOperation(state,'price-entry',{price_day:c.day,symbol:c.symbol,field:c.field,
      value:Number(d.get('value')),companion:d.get('companion')?Number(d.get('companion')):null,url:d.get('url')});
  });
}
function forecastOperationStatus(state,text,error=false){
  state.message=text;state.error=error;
  if(forecastOperationsOpen(state)&&$('forecast-op-message')){
    $('forecast-op-message').textContent=text;$('forecast-op-message').className='small '+(error?'notice warm':'muted');
    $('dialog-body').querySelectorAll('.forecast-op button,.forecast-op input,.forecast-op select,.forecast-op textarea')
      .forEach(el=>{el.disabled=state.busy});
  }
}
async function runForecastOperation(state,action,extra={}){
  if(!forecastOperationsOpen(state)||state.busy)return;
  const send=(name,fields={})=>api('/api/etf/forecast-operations/'+name,
    {id:state.item.id,topic_id:state.topic,day:state.day,...(name==='inspect'?{scope:state.scope}:{}),...fields});
  state.busy=true;
  forecastOperationStatus(state,action==='collect'?'正在查找可复核正文…':'正在处理…');
  let completed=false;
  try{
    const result=await send(action,extra);
    if(!forecastOperationsOpen(state))return;
    if(action==='document')state.body=result;
    if(action==='review')state.body=null;
    if(action==='inspect')state.data=result;
    const messages={collect:'补采已记录，查看下方来源和候选。',coverage:'已保存采集覆盖回执。',
      prices:result.filled?.length?'已补齐 '+result.filled.length+' 笔行情。':'这次没有补齐行情，请查看来源回执。',
      'price-entry':'已保存补录价格。',review:result.lane==='historical'?'已保存历史回补。':'已保存冻结前复核。',
      freeze:result.kind==='historical_replay'?'已保存历史回放。':'已保存预测。',settle:result.kind==='historical_replay'?'已计算历史回放误差。':'已按留存的预测结算。'};
    state.message=messages[action]||'';state.error=false;
    completed=true;
    if(action!=='inspect'&&action!=='document')state.data=await send('inspect');
  }catch(error){forecastOperationStatus(state,completed?'操作已保存，状态读取失败。请刷新。':error.message,true)}
  finally{
    state.busy=false;
    if(forecastOperationsOpen(state)){
      if(completed)renderForecastOperations(state);
      else forecastOperationStatus(state,state.message,state.error);
    }
  }
}
function loadForecastOperations(state){return runForecastOperation(state,'inspect')}

function forecastColumnToday(){
  return new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'})
    .format(new Date(Date.now()));
}
function renderForecastColumnMaterials(result){
  const rows=result.items.map(item=>{
    const refs=typeof sectorColumnReferenceButtons==='function'?sectorColumnReferenceButtons(item.daily_columns,item.id):'';
    return `<li><strong>${esc(item.title)}</strong>
      <p class="small muted">${esc(item.source_name)} · ${esc(item.published_at?forecastOpTime(item.published_at):item.published_date)}</p>
      <p>${esc(item.excerpt)}</p>${forecastSource(item.url)}${refs}</li>`;
  }).join('');
  return `<p role="status">${result.items.length?`已读取 ${result.items.length} 篇当日材料。`:'这一天暂无可回读的栏目日报材料。'}
    ${result.errors?` ${result.errors} 项来源读取失败。`:''}</p>${rows?`<ul>${rows}</ul>`:''}`;
}
async function openForecastColumnContext(){
  const symbol=forecastSnapshot()?.asset;
  if(!symbol)return;
  const today=forecastColumnToday();
  modal('栏目日报材料',`<div class="forecast-op"><form id="forecast-column-form" class="forecast-op-actions">
    <label>资料日期 <input name="day" type="date" max="${esc(today)}" value="${esc(today)}" required></label>
    <button type="submit">读取材料</button></form>
    <p class="small muted">${esc(forecastAssetName(symbol))} · 用于背景查阅。预测样本按交易日和可得时间复核。</p>
    <div id="forecast-column-materials" aria-live="polite"></div></div>`);
  const form=$('forecast-column-form'),host=$('forecast-column-materials');
  let serial=0;
  const load=async event=>{
    event?.preventDefault();
    const day=form.elements.day.value;
    if(!/^\d{4}-\d{2}-\d{2}$/.test(day)||day>today)return;
    const request=++serial;
    host.innerHTML='<p role="status">正在读取栏目日报材料…</p>';
    const current=()=>request===serial&&page==='forecast'&&$('dialog')?.open&&$('forecast-column-form')===form;
    try{
      const result=await api('/api/etf/forecast-columns/context',{symbol,day});
      if(!current())return;
      if(result.symbol!==symbol||result.day!==day||result.context_only!==true||!Array.isArray(result.items)){
        throw Error('日报材料与所选 ETF 或日期不一致。');
      }
      host.innerHTML=renderForecastColumnMaterials(result);
    }catch(error){
      if(current())host.innerHTML=`<p role="alert" class="notice warm">${esc(error.message||'日报材料暂不可读。')}</p>`;
    }
  };
  form.onsubmit=guarded(load);
  await load();
}

function bindForecastReplay(){
  const settings=$('forecast-settings');
  if(settings)settings.ontoggle=()=>{if(settings.isConnected)forecastDesk.settingsOpen=settings.open};
  const fields={'forecast-topic':'topic','forecast-scope':'scope','forecast-layout':'layout','forecast-offset':'offset','forecast-penalty':'penalty'};
  for(const [id,field] of Object.entries(fields)){
    const el=$(id);
    if(el){el.disabled=forecastDesk.busy;el.onchange=e=>{
      forecastDesk[field]=typeof forecastDesk[field]==='number'?Number(e.target.value):e.target.value;
      forecastDesk.result=null;forecastDesk.error=null;render();
    }}
  }
  const snapshot=$('forecast-snapshot');
  if(snapshot){snapshot.disabled=forecastDesk.busy;snapshot.onchange=e=>{chooseForecastSnapshot(e.target.value);forecastDesk.error=null;render()}}
  if($('forecast-run'))$('forecast-run').onclick=guarded(runForecastReplay);
  if($('forecast-switch-etf'))$('forecast-switch-etf').onsubmit=guarded(switchForecastETF);
  if($('forecast-benchmark-template'))$('forecast-benchmark-template').onsubmit=guarded(exportForecastBenchmarkTemplate);
  if($('forecast-operations'))$('forecast-operations').onclick=()=>openForecastOperations(forecastSnapshot()?.end);
  if($('forecast-column-context'))$('forecast-column-context').onclick=guarded(openForecastColumnContext);
  if(forecastDesk.result)document.querySelectorAll('[data-forecast-day]').forEach(button=>{
    button.onclick=()=>openForecastOperations(button.dataset.forecastDay);
  });
  if($('forecast-export'))$('forecast-export').onclick=guarded(exportForecastReplay);
  if($('forecast-import'))$('forecast-import').onsubmit=guarded(importForecastReplay);
  if($('forecast-sources'))$('forecast-sources').onsubmit=guarded(saveForecastSources);
  if($('forecast-watch'))$('forecast-watch').onchange=e=>{forecastDesk.watch=e.target.value};
  if($('forecast-draft'))$('forecast-draft').onclick=guarded(draftForecastReplay);
  if($('forecast-start-topic'))$('forecast-start-topic').onclick=guarded(startForecastTopic);
}
function renderMethodology(){const audit=etfDesk.papers,cards=audit?.cards||[],categories={attention:'关注度',sentiment:'金融语气',causal:'因果叙事',lifecycle:'传播与生命周期',prediction:'预测检验',market:'市场度量',narrative_structure:'因果叙事结构',timing:'信息时点',forecast_evaluation:'预测评价',validation:'中文测量验证'};return monitorHeading('论文与指标','按原文定义查看注意力、金融语气、因果解释与预测检验；区分论文方法和项目改编。')+`<div class="methodology-tabs"><button data-paper-category="all" class="${etfDesk.paperCategory==='all'?'active':''}">全部 ${cards.length}</button>${[...new Set(cards.map(c=>c.category))].map(k=>`<button data-paper-category="${esc(k)}" class="${etfDesk.paperCategory===k?'active':''}">${esc(categories[k]||k)}</button>`).join('')}</div><div class="notice">A/S/G目前未上线为正式日频指标。资料条数、档案更新、账户字段和分钟涨跌不自动替代注意力、认同或传播。</div><div class="methodology-grid">${cards.filter(c=>etfDesk.paperCategory==='all'||c.category===etfDesk.paperCategory).map(c=>`<article class="surface methodology-card"><div class="eyebrow">${esc(c.paper_id)} · ${c.year}</div><h2>${esc(c.measure_name)}</h2><p class="paper-title">${esc(c.paper_title||c.title)}</p><h3>论文原文主张</h3><p>${esc(c.original_claim_paraphrase)}</p>${c.formula?`<div class="paper-formula"><code>${esc(c.formula.expression)}</code><small>${c.formula.claim_class==='SOURCE CLAIM'?'原文公式':'项目改编公式'} · ${esc(c.formula.notes||'')}</small></div>`:''}<h3>项目如何使用</h3><p>${esc(c.our_application)}</p><details><summary>计算条件与当前缺口</summary><p>条件：${esc(c.requirements.join('；'))}</p><p>已有：${esc(c.available_now.join('；'))}</p><p>待补：${esc(c.missing.join('；'))}</p><p>${esc(c.prohibited_claims.join('；'))}</p></details><div class="paper-locator">${esc(c.source_version)} · PDF页 ${esc(c.locator.pdf_pages.join('、'))} · ${esc(c.locator.section)}<br>原文已重核，属于开发审阅，不是独立金标准。</div>${link(c.source_url,'论文出处')}</article>`).join('')}</div>${audit?.unresolved?`<section class="surface"><h2>尚需补充的文献证据</h2><p class="small muted">正式附录与本地中文验证仍有缺口；原PDF版本、定位和文件哈希保存在审计记录。</p></section>`:''}`}
async function loadETFResearch(){
  const w=selectedWatch();if(!w)return;
  rememberETFDrafts();
  const previous=currentETFResearch(),serial=++etfDesk.serial;
  const selected=etfDesk.narrativeChoice!==undefined?etfDesk.narrativeChoice:(previous?.selected_narrative?.narrative_id||(page==='etfs'?(catalogue?.records?.[0]||etfDesk.records[0]||previous?.records?.[0])?.narrative_id:null));
  const topic=Boolean(selected&&(selected.startsWith('topic-')||etfDesk.trackingItems.some(n=>n.id===selected&&n.kind==='topic')));
  const same=previous&&previous.selected_narrative?.narrative_id===(selected||undefined);
  if(!same)etfDesk.research=null;
  etfDesk.researchLoading=true;etfDesk.researchError=null;etfDesk.researchStale=false;
  if(etfResearchPages.includes(page))render();
  const current=()=>serial===etfDesk.serial&&selectedWatch()?.symbol===w.symbol&&etfResearchPages.includes(page);
  try{
    const [baseResult,listResult,topicResult]=await Promise.allSettled([
      api('/api/etf/research',{symbol:w.symbol,...(selected&&!topic?{narrative_id:selected}:{})}),
      api('/api/tracking/list'),
      topic?api('/api/tracking/view',{id:selected,symbol:w.symbol}):Promise.resolve(null)
    ]);
    if(!current())return;
    etfDesk.trackingListError=null;etfDesk.registeredResearchError=null;
    if(listResult.status==='fulfilled'&&Array.isArray(listResult.value?.items))etfDesk.trackingItems=listResult.value.items.filter(n=>n?.kind==='topic'&&typeof n.id==='string');
    else {etfDesk.trackingItems=[];etfDesk.trackingListError=listResult.status==='rejected'?listResult.reason.message:'未取得完整个人观察清单'}
    let base=baseResult.status==='fulfilled'?baseResult.value:null;
    const expected=topic?null:selected||null;
    if(base&&(base.symbol!==w.symbol||(base.selected_narrative?.narrative_id||null)!==expected))throw Error('返回资料与当前ETF或叙事不一致，请重读');
    if(!base&&!topic)throw baseResult.reason||Error('未取得已建档叙事资料');
    if(topic){
      if(topicResult.status==='rejected')throw topicResult.reason;
      const v=topicResult.value;
      if(v?.watch?.id!==selected||v.watch.kind!=='topic'||v.etf_alignment?.symbol!==w.symbol)throw Error('返回的个人观察或ETF与当前选择不一致，请重读');
      if(!Array.isArray(v.watch.symbols)||!v.watch.symbols.includes(w.symbol))throw Error('这条个人观察当前未关联所选ETF，请回叙事详情编辑关系');
      const listed=etfDesk.trackingItems.find(n=>n.id===selected);if(listed&&listed.revision!==v.watch.revision)throw Error('个人观察设定在读取中变化，请重新读取同一版本');
      etfDesk.trackingItems=etfDesk.trackingItems.filter(n=>n.id!==selected).concat(v.watch);
      if(typeof trackingAlignedResearch!=='function')throw Error('个人观察的同轴组件尚未就绪，请重新打开');
      const adapted=trackingAlignedResearch(v,{symbol:w.symbol,watchlist:etfDesk.state?.watchlist||[]});
      if(!adapted)throw Error('这条个人观察当前没有可对照的ETF关联，请回详情核对');
      if(!base){base={symbol:w.symbol,records:[],observation_links:[]};etfDesk.registeredResearchError=baseResult.reason?.message||'读取失败'}
      acceptETFResearch({...base,...adapted,selected_narrative:{...adapted.selected_narrative,title:v.watch.title,kind:'topic',version:v.watch.revision},topic_view:v,research_as_of:v.scan?.evidence_cutoff||null,as_of:new Date().toISOString()},previous);
    }else acceptETFResearch(base,previous);
    etfDesk.records=(base.records||[]).filter(n=>n.kind!=='topic');
    etfDesk.research.records=[...etfDesk.records,...etfTopicRecords(w.symbol)];
  }catch(e){if(current()){etfDesk.researchError=e.message;etfDesk.researchStale=Boolean(etfDesk.research)}}
  finally{if(serial===etfDesk.serial){etfDesk.researchLoading=false;if(current())render()}}
}
async function loadPapers(){if(!etfDesk.papers)etfDesk.papers=await api('/api/etf/literature',{});if(page==='methodology')render()}
async function pollETF(){if(etfDesk.polling)return;etfDesk.polling=true;renderETFStrip();try{rememberETFDrafts();etfDesk.state=await api('/api/etf/poll',{});if(!etfDesk.state.watchlist.some(w=>w.symbol===etfDesk.selected)){resetETFResearch();etfDesk.selected=etfDesk.state.watchlist[0]?.symbol}renderETFStrip();if(page==='etfs')render();if(etfResearchPages.includes(page))await loadETFResearch()}catch(e){if(etfDesk.state){etfDesk.state.quotes=etfDesk.state.quotes.map(q=>({...q,fresh:false,alert_eligible:false}));etfDesk.state.polling={...etfDesk.state.polling,status:'failed',error:'本地行情接口未完成'};renderETFStrip();if(page==='etfs')render()}notice('行情更新未完成：'+e.message,true)}finally{etfDesk.polling=false;renderETFStrip();document.querySelectorAll('[data-etf-refresh]').forEach(b=>{b.disabled=false;b.textContent='更新行情 ↻'})}}
async function initETF(){etfDesk.state=await api('/api/etf/state');if(typeof window.dispatchEvent==='function'&&typeof CustomEvent==='function')window.dispatchEvent(new CustomEvent('etf-news-profiles-changed'));renderETFStrip();if(['etfs','forecast','methodology','etf-library'].includes(page)){render();if(etfResearchPages.includes(page))await loadETFResearch();if(page==='forecast'&&!forecastDesk.items)await loadForecastReplay();if(page==='etfs'&&etfDesk.narrativeChoice===undefined&&!etfDesk.research?.selected_narrative&&etfDesk.research?.records?.length)await loadETFResearch();if(page==='methodology')await loadPapers();if(page==='etf-library'&&typeof loadSeedLibrary==='function')await loadSeedLibrary()}if(etfDesk.enabled&&!document.hidden&&tradingClock())await pollETF();scheduleETF()}
function scheduleETF(){clearTimeout(etfDesk.timer);if(!etfDesk.enabled)return;etfDesk.timer=setTimeout(async()=>{if(!document.hidden&&tradingClock())await pollETF();else {renderETFStrip();if(page==='etfs')render()}scheduleETF()},60000)}
async function manageETFs(){modal('我的ETF自选',`<p class="small muted">最多8只，按已核ETF目录选择。首次加入会按当前采集清单收集相关材料；后续手动更新。</p><div id="etf-current-watch">${etfDesk.state.watchlist.map(w=>`<p class="etf-watch-row"><span>${esc(w.name)} · ${w.symbol}</span><button data-etf-remove="${w.symbol}">移除</button></p>`).join('')}</div><form id="etf-search-form" class="search-form"><input id="etf-search-query" maxlength="80" placeholder="输入ETF代码或名称" aria-label="查找ETF"><button>查找</button></form><div id="etf-search-results"></div>`);$('etf-search-form').onsubmit=guarded(async e=>{e.preventDefault();const result=await api('/api/etf/search',{query:$('etf-search-query').value});const rows=result.rows||result.items||[];$('etf-search-results').innerHTML=rows.map(w=>`<p class="etf-watch-row"><span>${esc(w.name)} · ${w.symbol}</span><button data-etf-add="${w.symbol}" ${etfDesk.state.watchlist.some(x=>x.symbol===w.symbol)?'disabled':''}>${etfDesk.watchlistUpdating?'正在加入…':'加入并收集资料'}</button></p>`).join('')||'<p class="muted">没有匹配的已核ETF，可换一个代码或名称。</p>'})}
async function chooseETFNarrative(id){resetETFResearch();etfDesk.narrativeChoice=id||null;render();await loadETFResearch()}
function afterETFWatchlistChange(addedSymbol,next,origin){
  const focus=Boolean(origin.page!=='settings'&&addedSymbol&&next.watchlist.some(w=>w.symbol===addedSymbol)&&page===origin.page&&location.hash===origin.hash&&selectedWatch()?.symbol===origin.symbol&&(!origin.form||$('etf-search-form')===origin.form));
  rememberETFDrafts();if(focus||!next.watchlist.some(w=>w.symbol===etfDesk.selected))resetETFResearch();etfDesk.state=next;
  if(typeof window.dispatchEvent==='function'&&typeof CustomEvent==='function')window.dispatchEvent(new CustomEvent('etf-news-profiles-changed'));
  if(!next.watchlist.some(w=>w.symbol===etfDesk.selected))etfDesk.selected=next.watchlist[0]?.symbol;
  if(typeof seedDesk!=='undefined')for(const entry of next.onboarding_jobs||[]){const job=entry.job;if(job?.symbol===addedSymbol){++seedDesk.listSerial;seedDesk.list=seedDesk.list.filter(j=>j.symbol!==job.symbol);seedDesk.list.push(job);seedDesk.startErrors.delete(job.symbol)}else if(entry.symbol===addedSymbol&&entry.state==='initialization_unavailable')seedDesk.startErrors.set(addedSymbol,'ETF已加入；首批材料尚未启动。请核对采集清单后点击“一键收集相关材料”。')}
  if(focus){etfDesk.selected=addedSymbol;etfDesk.narrativeChoice=null;if(origin.form)$('dialog')?.close();page='etfs';if(location.hash!=='#etfs'){if(typeof history!=='undefined'&&history.pushState)history.pushState(null,'','#etfs');else location.hash='etfs'}}
  return focus
}
async function saveETFObservation(e,r){
  e.preventDefault();
  const n=r?.selected_narrative,w=selectedWatch(),key=n&&etfLinkKey(r.symbol,n.narrative_id);
  if(!n||n.kind==='topic'||!w||r.symbol!==w.symbol||r!==currentETFResearch()||etfDesk.researchLoading||etfDesk.researchStale||!Number.isInteger(r.catalogue_revision))throw Error('当前叙事资料或版本已变化，请重新读取后保存；手写理由已保留。');
  if(etfDesk.savingLinks.has(key))return;
  const reason=$('etf-link-reason')?.value;if(typeof reason!=='string')return;
  etfDesk.linkDrafts.set(key,reason);etfDesk.savingLinks.add(key);render();
  try{
    await api('/api/etf/link',{symbol:w.symbol,narrative_id:n.narrative_id,reason,expected_catalogue_revision:r.catalogue_revision});
    if(etfDesk.linkDrafts.get(key)===reason){etfDesk.linkDrafts.delete(key);const field=$('etf-link-reason');if(field&&(field.dataset?.etfLinkKey||key)===key&&field.value===reason)field.value=''}
    if(etfResearchPages.includes(page)&&selectedWatch()?.symbol===w.symbol&&(currentETFResearch()?.selected_narrative?.narrative_id||etfDesk.narrativeChoice)===n.narrative_id)await loadETFResearch();
    notice('已保存观察假说，ETF暴露与因果关系仍待核验。');
  }finally{etfDesk.savingLinks.delete(key);if(etfResearchPages.includes(page)&&selectedWatch()?.symbol===w.symbol)render()}
}
function bindETFSettings(){
  if($('etf-monitor-enable'))$('etf-monitor-enable').onchange=e=>{etfDesk.enabled=e.target.checked;renderETFStrip();scheduleETF();if(etfDesk.enabled&&!document.hidden&&tradingClock())guarded(pollETF)()};
  const form=$('etf-rules-form');
  if(form)form.onsubmit=guarded(async e=>{
    e.preventDefault();
    const button=form.querySelector('button');
    if(button.disabled)return;
    rememberETFDrafts();
    const submitted=etfDesk.ruleDraft;
    button.disabled=true;
    try{
      const rules={day_change_pct:Number(submitted.day_change_pct),minute_change_pct:Number(submitted.minute_change_pct)};
      etfDesk.state=await api('/api/etf/rules',{rules,expected_revision:etfDesk.state.revision});
      if(etfDesk.ruleDraft===submitted)etfDesk.ruleDraft=null;
      renderETFStrip();
      if($('etf-rules-form'))render();
      notice('ETF提醒规则已保存。');
    }finally{button.disabled=false}
  });
}
function bindETFPage(){
  if(page==='forecast'){bindForecastReplay();return}
  if(typeof bindETFAnalytics==='function')bindETFAnalytics();
  if(typeof bindAlignedDesk==='function')bindAlignedDesk();
  if($('etf-selected'))$('etf-selected').onchange=guarded(async e=>{resetETFResearch();etfDesk.selected=e.target.value;render();if(etfResearchPages.includes(page))await loadETFResearch();if(page==='etf-library')await loadSeedLibrary()});
  if($('etf-narrative-select'))$('etf-narrative-select').onchange=guarded(e=>chooseETFNarrative(e.target.value));
  if($('etf-link-form')){const shown=currentETFResearch();$('etf-link-form').onsubmit=guarded(e=>saveETFObservation(e,shown))}
}
document.addEventListener('click',guarded(async e=>{
  const focus=e.target.closest('[data-etf-focus]');if(focus){await openETFWorkspace(focus.dataset.etfFocus,etfDesk.narrativeChoice||currentETFResearch()?.selected_narrative?.narrative_id||null);return}
  const pick=e.target.closest('[data-etf-narrative-pick]');if(pick){await chooseETFNarrative(pick.dataset.etfNarrativePick);return}
  const editTopic=e.target.closest('[data-etf-topic-edit]');if(editTopic){rememberETFDrafts();const id=editTopic.dataset.etfTopicEdit;if(typeof openNarrativeWorkspace==='function')await openNarrativeWorkspace(id,{symbol:selectedWatch()?.symbol,tab:'overview'});else location.hash='tracking/'+encodeURIComponent(id);return}
  const narrative=e.target.closest('[data-etf-narrative-open]');if(narrative){rememberETFDrafts();const id=narrative.dataset.etfNarrativeOpen;if(typeof openNarrativeWorkspace==='function')await openNarrativeWorkspace(id,{symbol:selectedWatch()?.symbol,tab:'overview'});else {location.hash='tracking/'+encodeURIComponent(id);notice('已定位到这条叙事的跟踪详情。')}return}
  if(e.target.closest('[data-etf-research-refresh]')){await loadETFResearch();return}
  if(e.target.closest('[data-etf-alerts]')){page='etfs';location.hash=page;render();$('etf-alert-history')?.scrollIntoView({behavior:'smooth'});if(!currentETFResearch())await loadETFResearch();return}
  if(e.target.closest('[data-etf-refresh]')){await pollETF();return}
  if(e.target.closest('[data-etf-manage]')){await manageETFs();return}
  const ack=e.target.closest('[data-etf-ack]');if(ack){etfDesk.state=await api('/api/etf/acknowledge',{alert_id:ack.dataset.etfAck});renderETFStrip();if(page==='etfs')render();return}
  const add=e.target.closest('[data-etf-add]'),remove=e.target.closest('[data-etf-remove]');if(add||remove){
    if(etfDesk.watchlistUpdating||(add||remove).disabled)return;etfDesk.watchlistUpdating=true;(add||remove).disabled=true;
    const addedSymbol=add?.dataset.etfAdd,origin={page,hash:location.hash,symbol:selectedWatch()?.symbol,form:$('etf-search-form')};
    try{
      rememberETFDrafts();const symbols=etfDesk.state.watchlist.map(w=>w.symbol),next=await api('/api/etf/watchlist',{symbols:add?[...symbols,addedSymbol]:symbols.filter(s=>s!==remove.dataset.etfRemove),expected_revision:etfDesk.state.revision});
      const focused=afterETFWatchlistChange(addedSymbol,next,origin);renderETFStrip();if(page==='etfs'||page==='settings'&&location.hash==='#settings/etf')render();
      if(!focused&&page===origin.page&&location.hash===origin.hash&&(!origin.form||$('etf-search-form')===origin.form))await manageETFs();
      if(typeof loadSeedList==='function'){try{await loadSeedList()}catch(error){notice('自选已保存；材料进度暂未读出，可在相关材料卡重新读取。',true)}scheduleSeedStatus()}
      if(focused||addedSymbol&&origin.page==='settings'){const entry=(next.onboarding_jobs||[]).find(j=>(j.job?.symbol||j.symbol)===addedSymbol);notice(entry?.state==='initialization_unavailable'?'ETF已加入；首批材料未能启动，请在相关材料卡检查。':entry?.reused?'ETF已加入，已恢复其已有资料记录。':'ETF已加入，首批材料已安排收集。',entry?.state==='initialization_unavailable')}
      if(page==='etfs'){render();await loadETFResearch()}if(etfDesk.enabled&&!document.hidden&&tradingClock())await pollETF();
    }finally{etfDesk.watchlistUpdating=false;if((add||remove).isConnected)(add||remove).disabled=false}return
  }
  const cat=e.target.closest('[data-paper-category]');if(cat){etfDesk.paperCategory=cat.dataset.paperCategory;render()}
}));
document.addEventListener('toggle',e=>{const key=e.target.dataset?.etfFold;if(key)etfDesk.folds[key]=e.target.open},true);
document.addEventListener('visibilitychange',()=>{renderETFStrip();if(!document.hidden&&etfDesk.enabled&&tradingClock())guarded(pollETF)();scheduleETF()});
window.addEventListener('beforeunload',()=>{etfDesk.enabled=false;clearTimeout(etfDesk.timer)});
// Initial reads can render the shared workspace; wait for every deferred page module.
document.addEventListener('DOMContentLoaded',guarded(initETF),{once:true});

document.addEventListener('input',e=>{if(e.target.id==='etf-link-reason'&&currentETFResearch()?.selected_narrative){const key=e.target.dataset?.etfLinkKey||etfLinkKey(selectedWatch().symbol,currentETFResearch().selected_narrative.narrative_id);etfDesk.linkDrafts.set(key,e.target.value)}if(['etf-day-threshold','etf-minute-threshold'].includes(e.target.id)){etfDesk.ruleDraft={day_change_pct:$('etf-day-threshold').value,minute_change_pct:$('etf-minute-threshold').value};const status=$('etf-rules-status');if(status)status.hidden=!etfRulesDirty()}});

