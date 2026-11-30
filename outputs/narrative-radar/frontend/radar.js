'use strict';
const $=id=>document.getElementById(id), token=document.querySelector('meta[name="radar-token"]').content;
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const specified=x=>x==='unspecified'?'原文未指定':x;
const fmt=x=>x?new Date(x).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'未知';
const positionNames={accept:'明确认可',reject:'明确否认',withhold_judgment:'保留判断',no_expressed_position:'未表达立场',undetermined:'无法判定',mixed_passage_positions:'不同片段表态不一致'};
const sourceNames={'x':'X','xueqiu':'雪球','news':'财经新闻','weibo':'微博'};
function candidateSource(c){const id=String(c.source_id||'').toLowerCase();return id.includes('xueqiu')?'雪球':id.includes('twscrape')||id.startsWith('x_')?'X':id.includes('weibo')?'微博':c.origin_source||'财经新闻'}
let renderedPage=null;
let page='overview', state=null, catalogue=null, feeds=[],selectedRecord=null,selectedDocument=null,brief=null,marketData=null,marketRecord=null,marketWindow=60,marketMode="split_normalized",homeFeed=null,storySelection=null;
async function api(path,args,request={}){const options=args===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Narrative-CSRF':token},body:JSON.stringify(args)};if(request.signal)options.signal=request.signal;const response=await fetch(path,options);const value=await response.json();if(!response.ok){const error=Error(value.error||'操作未完成');error.status=response.status;error.code=value.code;error.task_started=value.task_started;throw error}if(['/api/subscriptions/add','/api/subscriptions/pause','/api/subscriptions/refresh','/api/subscriptions/import'].includes(path))window.dispatchEvent(new CustomEvent('subscription-sources-changed'));return value}
function notice(message,error=false){if($('dialog').open){let n=$('dialog-status');if(!n){n=document.createElement('p');n.id='dialog-status';n.className='notice';n.setAttribute('role','alert');$('dialog-body').prepend(n)}n.textContent=message;} $('toast').textContent=message;$('toast').className='toast'+(error?' error':'');$('toast').hidden=false}
function guarded(fn){return async(...args)=>{try{await fn(...args)}catch(e){notice(e.message,true)}}}
function modal(title,html){$('dialog-title').textContent=title;$('dialog-body').innerHTML=html;if(!$('dialog').open)$('dialog').showModal()}
const link=(url,label='打开来源')=>url&&/^https?:\/\//i.test(url)?`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>`:'<span class="muted">来源链接未知</span>';
function heading(title,description,eyebrow='研究空间'){return `<div class="page-head"><div><div class="eyebrow">${esc(eyebrow)}</div><h1>${title}</h1><p>${description}</p></div></div>`}
// Independent saved-data reads. A failed personal feed never locks other workspaces.
const workspaceLoad={product:{label:'采集覆盖',path:'/api/product/state'},catalogue:{label:'叙事目录',path:'/api/catalog/summary'},feeds:{label:'订阅信源',path:'/api/subscriptions'},headlines:{label:'叙事头条与订阅更新',path:'/api/headlines/list',args:{}}};
function workspaceBootstrapDependency(target=page){if(target==='sources'&&!state)return 'product';if(['narratives','story'].includes(target)&&!catalogue)return 'catalogue';return null}
function workspaceLoadMessage(key){const item=workspaceLoad[key];return item?.error?item.label+'暂未读出。'+(item.loaded?'当前保留上次读取结果。':'可单独重试，其他入口仍可使用。'):item?.loading?'正在读取'+item.label+'…':item?.label+'尚未读取。'}
function workspaceLoadPlaceholder(key){return `<section class="surface workspace-load-placeholder" role="status"><p>${esc(workspaceLoadMessage(key))}</p><button type="button" data-workspace-load-retry="${esc(key)}" ${workspaceLoad[key]?.loading?'disabled':''}>${workspaceLoad[key]?.loading?'正在读取…':'重试读取'}</button></section>`}
function renderWorkspaceLoadStatus(){const host=$('workspace-load-status');if(!host)return;const failed=Object.entries(workspaceLoad).filter(([,v])=>v.error);host.hidden=!failed.length;host.innerHTML=failed.map(([key,v])=>`<div class="notice warm" role="status"><span>${esc(workspaceLoadMessage(key))}</span> <button type="button" data-workspace-load-retry="${key}" ${v.loading?'disabled':''}>${v.loading?'正在重试…':'重试'}</button></div>`).join('')}
function projectWorkspaceLoad(key,blocked){
 renderWorkspaceLoadStatus();
 if(blocked===key){render();if(!workspaceBootstrapDependency())void guarded(()=>loadWorkspaceRoute(routeFromHash()))();return}
 if(key==='headlines'&&page==='overview'){
  const hero=$('workspace-home-headline'),updates=$('workspace-home-subscription-updates');
  if(hero&&typeof renderHeadlineHero==='function')hero.innerHTML=renderHeadlineHero();
  if(updates&&typeof renderSubscriptionUpdates==='function')updates.innerHTML=renderSubscriptionUpdates();
  if(typeof annotateContextTargets==='function')annotateContextTargets();
 }
 if(key==='feeds'&&page==='subscriptions'&&typeof updateSubscriptionLibrary==='function')updateSubscriptionLibrary();
 if(key==='feeds'&&page==='settings'&&typeof updateSettingsSubscriptions==='function')updateSettingsSubscriptions();
}
async function loadWorkspacePart(key){
 const item=workspaceLoad[key];if(!item||item.loading)return;
 item.controller?.abort();const controller=new AbortController(),serial=(item.serial||0)+1;item.controller=controller;item.serial=serial;item.loading=true;item.error=null;
 const timer=setTimeout(()=>controller.abort(),15000);renderWorkspaceLoadStatus();
 try{
  const value=await api(item.path,item.args,{signal:controller.signal});if(item.serial!==serial)return;
  if(key==='product'){if(!value||!Array.isArray(value.sources)||!value.inventory)throw Error('覆盖结果格式异常');}
  if(key==='catalogue'){if(!value||!Array.isArray(value.candidates)||!Array.isArray(value.records)||!value.scope)throw Error('目录结果格式异常');}
  if(key==='feeds'&&!Array.isArray(value?.sources))throw Error('信源结果格式异常');
  if(key==='headlines'&&!Array.isArray(value?.items))throw Error('头条结果格式异常');
  const blocked=workspaceBootstrapDependency();
  if(key==='product')state=value;else if(key==='catalogue')catalogue=value;else if(key==='feeds')feeds=value.sources;else homeFeed=value;
  item.loaded=true;item.loading=false;projectWorkspaceLoad(key,blocked);
  if(key==='feeds')window.dispatchEvent(new Event('subscription-view-loaded'));
 }catch(error){if(item.serial!==serial)return;item.loading=false;item.error=error?.name==='AbortError'?'读取超时':String(error?.message||'读取未完成');projectWorkspaceLoad(key,workspaceBootstrapDependency());}
 finally{clearTimeout(timer);if(item.serial===serial)item.controller=null;}
}
document.addEventListener('click',guarded(async event=>{const button=event.target.closest?.('[data-workspace-load-retry]');if(button)await loadWorkspacePart(button.dataset.workspaceLoadRetry)}));
function candidateList(limit=20){const rows=catalogue.candidates.filter(c=>c.status==='pending_review').slice(0,limit);return rows.length?rows.map(c=>`<div class="narrative-item"><div><span class="chip warm">${c.edge.support_type==='explicit'?'待核解释':'待核关系'}</span><span class="small muted">${esc(candidateSource(c))}</span><h3>${esc(c.edge.cause)} → ${esc(c.edge.effect)}</h3><p>${esc(c.title||candidateSource(c)+"讨论")} · 原文 ${fmt(c.published_at)}</p></div><button data-candidate="${esc(c.candidate_id)}">核对原文</button></div>`).join(''):'<div class="empty">目前没有待审核解释。可从已收录原文中提取新候选。</div>'}
function statusText(s){return ({ok:'已读取',verified_empty:'本次查询为空',empty:'返回为空',completed_with_coverage:'有界读取完成',partial_with_failures:'部分来源未完成',failed:'读取未完成',running:'读取中'})[s]||'待核对'}
function sourceName(id){if(id==='news.em.半导体')return '财经新闻 · 半导体';if(id==='news.em.159995')return '财经新闻 · 159995';if(id==='x.query.159995')return 'X · ETF代码查询';if(id==='x.query.sector')return 'X · 行业发现';if(id.startsWith('x.author.'))return 'X · 固定作者';if(id==='xueqiu.symbol.159995')return '雪球 · ETF讨论';if(id.startsWith('xueqiu.author.'))return '雪球 · 固定作者 '+id.slice(-4);if(id.startsWith('market.'))return 'ETF行情 · '+id.slice(-9);return id}
function sourceTable(){return `<div class="table-wrap"><table><thead><tr><th>来源</th><th>读取状态</th><th>返回条目</th><th>发布时间窗内</th></tr></thead><tbody>${state.sources.map(s=>`<tr><td>${esc(sourceName(s.source_id))}</td><td><span class="chip ${s.status==='ok'?'':'grey'}">${esc(statusText(s.status))}</span></td><td>${s.returned_records??'未知'}</td><td>${s.source_id.startsWith('market.')?'日行情':s.in_window_publication_count??'未知'}</td></tr>`).join('')}</tbody></table></div>`}
function renderOverview(){return typeof renderWorkspaceHome==='function'?renderWorkspaceHome():renderResearchWorkbench()}
function renderNarratives(){return heading('候选线索','对照原文确认解释，将材料补入已有叙事，或建立新的跟踪档案。')+`<section class="surface"><div class="section-title"><h2>待核解释</h2><button data-note-new>＋ 记录自己的想法</button></div>${candidateList()}</section><details class="surface workspace-secondary" id="narrative-audit-tools" ${selectedRecord?'open':''}><summary>已建档叙事的版本与来源审核</summary><p class="small muted">在这里核对作者立场、补充证据和保留版本记录；日常观察统一进入叙事跟踪。</p>${catalogue.records.map(r=>`<div class="actions"><button data-record="${esc(r.narrative_id)}">审核来源：${esc(r.definition.title)}</button><button data-open-narrative="${esc(r.narrative_id)}">打开跟踪详情 →</button></div>`).join('')||'<p class="muted">尚无已建档叙事。</p>'}<section id="dossier"><p class="muted">选择一条档案，查看来源与审核记录。</p></section></details>`}
async function openNarrativeAudit(id){if($('dialog').open&&$('dialog-body').querySelector('.narrative-archive-history'))$('dialog').close();await navigateWorkspacePage('narratives');selectedRecord=id;render();await showRecord(id)}

function renderEvidence(){return heading('回到原文，核对解释','检索已采文字和已收录研究资料。查看发布时间、采集时间与文字完整性，再决定如何使用。','SOURCE EVIDENCE')+`<form id="search-form" class="search-form"><input id="query" required maxlength="200" placeholder="输入原文关键词，例如：存储、需求、盈利" aria-label="原文关键词"><select id="platform" aria-label="来源平台"><option value="all">全部来源</option><option value="news">财经新闻</option><option value="xueqiu">雪球</option><option value="x">X</option><option value="weibo">微博</option></select><button class="primary">检索原文</button></form><section class="surface" id="results"><div class="empty">输入关键词，找到具体原文；关键词匹配不自动判断叙事或认同。</div></section>`}
function renderSources(){return heading('每个判断，都要知道观察了什么','查看固定来源的读取状态、发布时间窗和真实采集记录。接口失败、旧帖和有界空列表分别保留。','SOURCE COVERAGE')+`<div class="notice">ETF资料初始化按可编辑采集清单的固定版本运行。下方保留此前固定面板的历史覆盖记录，分别追溯。</div><div class="actions"><a href="#settings/news">采集设置</a><button data-page="etf-library">查看ETF初始化资料</button></div><section class="surface"><h2>历史固定面板来源</h2>${sourceTable()}<p class="scope-note">各入口有取数上限；返回条目包括未取得正文的候选。窗口内条目不等于完整且合格的叙事分母。</p></section><section class="surface"><h2>采集时间线</h2><div class="timeline">${state.collection_history.map(r=>`<div><b>${esc(r.observation_day)}</b> <span class="chip">${esc(statusText(r.state))}</span><p class="small muted">运行 ${fmt(r.started_at)}<br>发布时间窗 ${fmt(r.publication_window_start)} 至 ${fmt(r.publication_window_end)}</p></div>`).join('')}</div>${state.window_overlap_hours!==null?`<p class="notice warm">最近两次窗口重叠 ${state.window_overlap_hours.toFixed(1)} 小时。不能当作两个独立日窗比较热度。</p>`:''}</section>`}
function renderSubscriptions(){return typeof renderDiscoveryWorkspace==='function'?renderDiscoveryWorkspace():renderSubscriptionWorkspace()}
function briefHtml(d){return `<p class="small muted">${d.cadence==='daily'?'日报':'周报'} · 截止 ${fmt(d.as_of)} · ${d.count} 条材料</p><p class="notice">当前为原文摘录版；尚未生成模型综述。${typeof personalWindowNote==='function'?personalWindowNote(d):'材料范围以保存的口径为准，发表时间另列。'}</p>${d.items.map(x=>`<article class="brief-item"><span class="chip">${esc(x.source_name)}</span><h3>${esc(x.title)}</h3><p>${esc(x.excerpt)}${x.excerpt_truncated?'…':''}</p><p class="small muted">发表 ${fmt(x.published_at)} · 收录 ${fmt(x.first_seen)} · ${link(x.url)}</p></article>`).join('')||'<div class="empty">本期尚无新收录材料；可以手动读取订阅，或选择周报查看更长范围。</div>'}<div class="actions"><button id="download-brief">下载简报</button></div>`}
async function loadMarket(){const id=marketRecord;const data=await api('/api/market/context',id?{narrative_id:id}:{});if(page==='market'&&marketRecord===id){marketData=data;render()}}
function marketChart(data=marketData,windowSize=marketWindow,mode=marketMode){const points=windowSize?data.points.slice(-windowSize):data.points;if(!points.length)return '<div class="empty">当前资料时点没有两只ETF共同可得的收盘数据。</div>';const symbols=['159995.SZ','510300.SH'],values=symbols.map(k=>points.map(p=>p[mode][k]/points[0][mode][k]*100)),all=values.flat(),lo=Math.min(...all),hi=Math.max(...all),pad=Math.max((hi-lo)*.1,1),bottom=lo-pad,top=hi+pad,w=900,h=280,x=i=>55+i/Math.max(points.length-1,1)*820,y=v=>230-(v-bottom)/(top-bottom)*195;let svg=`<svg class="market-chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="半导体ETF和沪深300ETF的价格背景对照，起点为100，不含分红">`;for(let i=0;i<5;i++){const v=bottom+(top-bottom)*i/4;svg+=`<line x1="55" x2="875" y1="${y(v)}" y2="${y(v)}" stroke="#dce3dc"/><text x="46" y="${y(v)+4}" text-anchor="end" fill="#68756d" font-size="11">${v.toFixed(1)}</text>`}symbols.forEach((k,j)=>{svg+=`<path d="${values[j].map((v,i)=>`${i?'L':'M'}${x(i).toFixed(2)},${y(v).toFixed(2)}`).join(' ')}" fill="none" stroke="${j?'#7a7d9b':'#236b53'}" stroke-width="2.5" ${j?'stroke-dasharray="6 4"':''}/>`});for(const action of data.actions){const i=points.findIndex(p=>p.date===action.effective_date);if(i>=0)svg+=`<line x1="${x(i)}" x2="${x(i)}" y1="25" y2="235" stroke="#bb945a" stroke-dasharray="3 3"/><text x="${Math.min(x(i)+5,720)}" y="20" fill="#806738" font-size="11">159995份额拆分</text>`}svg+=`<text x="55" y="260" fill="#68756d" font-size="12">${points[0].date}</text><text x="875" y="260" text-anchor="end" fill="#68756d" font-size="12">${points.at(-1).date}</text></svg>`;return `<div class="chart-legend"><span>━━ 半导体ETF · 159995</span><span>┄┄ 沪深300ETF · 510300</span></div>${svg}<p class="caption">图内起点置100，展示 ${points.length} 个已采共同行情日期。${mode==='split_normalized'?'已核份额拆分按生效日调整单位；':'原始价格会包含拆分等单位变化；'}不含现金分红、再投资或费用，完整总回报尚未就绪。</p>`}
function renderMarket(){if(!marketData)return heading('把叙事放回ETF背景','区分场内价格、基金持仓与指数；用原文时间观察行情，逐步核对行业关联。')+'<div class="empty">正在读取已保存的行情与官方披露…</div>';if(marketData.status!=='ok')return heading('ETF研究背景','尚无可核验的行情快照。')+'<div class="empty">请先手动建立ETF研究资料。</div>';const h=marketData.holdings.latest_report,n=marketData.narrative;return heading('把叙事放回ETF背景','观察价格变化与来源时间，核对披露持仓。共同变化本身还不足以说明叙事造成了涨跌。')+`<section class="surface"><div class="section-title"><h2>场内ETF价格背景</h2><span class="small muted">资料截止 ${fmt(marketData.as_of)}</span></div><div class="form-grid"><div><label for="market-mode">价格口径</label><select id="market-mode"><option value="split_normalized" ${marketMode==='split_normalized'?'selected':''}>仅已核拆分单位校正（不含分红）</option><option value="raw_normalized" ${marketMode==='raw_normalized'?'selected':''}>原始场内价格</option></select></div><div><label for="market-window">查看范围</label><select id="market-window"><option value="60" ${marketWindow===60?'selected':''}>最近60条已采共同行情</option><option value="0" ${marketWindow===0?'selected':''}>全部已采行情</option></select></div></div>${marketChart()}<p class="small muted">两只ETF共同可得数据截至 ${marketData.points.at(-1)?.date||'未知'}。这里使用场内收盘价格，尚未载入同口径净值、完整分红与独立交易日历；未生成5交易日收益标签或策略结果。</p></section>${n?`<section class="surface"><h2>${esc(n.title)} · 时间对齐</h2><p class="small muted">发布与本项目资料可得分别对齐。发布对齐仅作回顾性背景，尚未核验原文历史版本。下列日期只指已采收盘数据，不能替代下一交易日开盘或5交易日收益目标。</p>${n.source_times.map(t=>`<div class="scope-note"><p>原文发布 ${fmt(t.published.at)}<br>发布前最近已采共同收盘：${esc(t.published.baseline_date||'尚无数据')}<br>发布后${t.published.following_observed_close_dates.length?'第一条已采共同收盘：'+esc(t.published.following_observed_close_dates[0]):'尚无已采收盘数据，等待后续手动采集。'}</p><p class="small muted">资料可得 ${fmt(t.available.at)}；可得后${t.available.following_observed_close_dates.length?'第一条已采共同收盘：'+esc(t.available.following_observed_close_dates[0]):'尚无已采收盘数据。'}</p></div>`).join('')}<h3>与ETF的关联</h3>${marketData.holdings.sources.map(v=>`<p class="small">${v.matched_entities.length?'相关原文命中的披露持仓名称：'+v.matched_entities.map(x=>esc(x.stock_name)).join('、')+'。仅为候选召回，尚待核对具体机制。':'尚无经核直接持仓映射。行业背景或海外同行不能自动获得基金权重。'}${v.historical_public_report_period_end?`<br><span class="muted">按保守披露日期可重建 ${esc(v.historical_public_report_period_end)} 报告期背景；${v.project_already_captured_report?'本项目在原文发布前已取得该报告。':'本项目实际取得报告更晚，不作为当时已冻结的预测输入。'}</span>`:'<br><span class="muted">本模块没有该原文发布前可得的持仓快照，保持未知。</span>'}</p>`).join('')}<p class="small muted">沪深300ETF的对应持仓/业务链证据仍待补，相对暴露保持未知；没有将权重换算为收益贡献。</p></section>`:''}<section class="surface"><h2>已核份额事件</h2>${marketData.actions.map(a=>`<div class="scope-note"><h3>${esc(a.title)}</h3><p>计划公告 ${esc(a.plan_announcement_date)} · 登记 ${esc(a.record_date)} · 单位生效 ${esc(a.effective_date)}<br>结果公告 ${esc(a.announcement_date)} · 本项目取得 ${fmt(a.captured_at)}</p>${link(a.plan_url,'计划公告')} · ${link(a.source_url,'结果公告')}<p class="small muted">只校正已核拆分，不表示公司行为/分红历史已经完整。</p></div>`).join('')}</section><section class="surface"><h2>半导体ETF披露持仓</h2>${h?`<p>报告期 ${esc(h.report_period_end)} · 披露送出 ${esc(h.disclosure_sent_date)}<br>保守可得 ${fmt(h.available_at)} · 本项目取得 ${fmt(h.captured_at)}</p><p class="small muted">${h.rows.length}条基金披露持仓，打印权重之和${esc(h.rounded_weight_sum_pct)}%，未重归一化。它们是报告期快照，不能作为当前每日指数成分或当前基金仓位。${h.rows.filter(r=>r.positive_holding_rounded_zero).length}条持仓公允价值为正但打印权重为0.00%，不等于没有持仓。</p><div class="table-wrap"><table><thead><tr><th>证券</th><th>代码</th><th>占基金净值比例</th></tr></thead><tbody>${h.rows.slice(0,10).map(r=>`<tr><td>${esc(r.stock_name)}</td><td>${esc(r.stock_code)}</td><td>${Number(r.weight_pct_nav).toFixed(2)}%</td></tr>`).join('')}</tbody></table></div><p class="small muted">展示报告前十项；不把文字命中直接计为已核叙事暴露。</p>${link(h.source_url,'官方中期报告')}`:'<div class="empty">当前资料时点没有可得且已取得的披露报告。</div>'}</section>`}

function render(){
  if(renderedPage!==page){renderedPage=page;window.scrollTo(0,0)}
  document.body.classList.add('research-view');
  document.body.classList.toggle?.('settings-view',page==='settings');
  document.body.classList.toggle?.('tracking-view',page==='tracking');
  const names={overview:'首页',subscriptions:'叙事发现',tracking:'叙事跟踪',etfs:'我的ETF',knowledge:'知识库',settings:'设置',narratives:'候选线索',evidence:'原文检索',sources:'采集覆盖',market:'行情与持仓背景',story:'材料详情',methodology:'论文与指标',forecast:'预测实验','etf-library':'ETF资料','collection-list':'信源管理',study:'入门案例与研究记录'};
  const primary=workspacePrimaryPage(page);
  $('breadcrumb').textContent='研究空间 / '+(names[primary]||'首页')+(primary!==page?' / '+(names[page]||'详情'):'');
  if(typeof syncSidebarNavigation==='function')syncSidebarNavigation(page);
  const views={overview:renderOverview,narratives:renderNarratives,evidence:renderEvidence,sources:renderSources,subscriptions:renderSubscriptions,market:renderMarket,etfs:renderETFMonitor,methodology:renderMethodology,forecast:renderForecast,'etf-library':renderETFLibrary,'collection-list':()=>'<div class="settings-back-link"><a href="#settings/news">‹ 资讯采集设置</a></div>'+renderCollectionList(),study:()=>typeof renderNarrativeStudy==='function'?renderNarrativeStudy():'<div class="empty">正在读取研究记录…</div>',knowledge:()=>typeof renderKnowledgeLibrary==='function'?renderKnowledgeLibrary():'<div class="empty">正在读取知识库…</div>',tracking:()=>typeof renderNarrativeTracking==='function'?renderNarrativeTracking():'<div class="empty">正在读取叙事跟踪…</div>',settings:()=>typeof renderWorkspaceSettings==='function'?renderWorkspaceSettings():'',story:()=>typeof renderStoryPage==='function'?renderStoryPage():'<div class="empty">正在读取材料详情…</div>'};
  const auxiliary=!['overview','subscriptions','tracking','etfs','knowledge','settings','collection-list'].includes(page)&&typeof renderWorkspaceContextNav==='function'?renderWorkspaceContextNav(page):'';
  const dependency=workspaceBootstrapDependency();
  $('app').innerHTML=auxiliary+(dependency?workspaceLoadPlaceholder(dependency):(views[page]||renderOverview)());
  renderWorkspaceLoadStatus();
  if(dependency)return;
  bindForms();
  if(page==='overview'&&typeof bindWorkspaceHome==='function')bindWorkspaceHome();
  if(page==='subscriptions'){if(typeof bindDiscoveryWorkspace==='function')bindDiscoveryWorkspace();else bindPersonalResearch()}
  if(page==='story'&&typeof bindStoryPage==='function')bindStoryPage();
  if(typeof annotateContextTargets==='function')annotateContextTargets();
  if(['etfs','methodology','forecast','etf-library'].includes(page)&&typeof bindETFPage==='function')bindETFPage();
  if(page==='etf-library'&&typeof bindSeedLibrary==='function')bindSeedLibrary();
  if(page==='tracking'&&typeof bindNarrativeTracking==='function')bindNarrativeTracking();
  if(page==='knowledge'&&typeof bindKnowledgeLibrary==='function')bindKnowledgeLibrary();
  if(page==='settings'&&typeof bindWorkspaceSettings==='function')bindWorkspaceSettings();
  if(page==='study'&&typeof bindNarrativeStudy==='function')bindNarrativeStudy();
  if(typeof renderSubscriptionAutocheckHosts==='function')renderSubscriptionAutocheckHosts();
}
async function refresh(){
  if(page==='study'&&typeof rememberStudyDraft==='function')rememberStudyDraft();
  if(typeof rememberETFDrafts==='function')rememberETFDrafts();
  if(typeof trackingReadDraft==='function')trackingReadDraft();
  if(typeof rememberDiscoveryReadingPosition==='function')rememberDiscoveryReadingPosition();
  const reads=Object.keys(workspaceLoad).map(loadWorkspacePart);
  render();
  const route=workspaceBootstrapDependency()?Promise.resolve():guarded(()=>loadWorkspaceRoute(routeFromHash()))();
  const notes=typeof loadNotes==='function'?loadNotes():Promise.resolve();
  await Promise.allSettled([...reads,route,notes]);
}
function bindForms(){if($('market-mode'))$('market-mode').onchange=()=>{marketMode=$('market-mode').value;render()};if($('market-window'))$('market-window').onchange=()=>{marketWindow=Number($('market-window').value);render()};if($('search-form'))$('search-form').onsubmit=guarded(async e=>{e.preventDefault();const r=await api('/api/evidence/search',{query:$('query').value,platform:$('platform').value});$('results').innerHTML=`<p class="caption">匹配 ${r.matched_versions} 个资料版本，展示最多20项；属于文字匹配结果。</p>`+r.items.map(d=>`<article class="search-result"><span class="chip">${esc(sourceNames[d.platform]||d.platform)}</span><span class="chip grey">${d.scope==='recent_collection_unreviewed'?'新采资料 · 尚待审核':'已收录研究资料'}</span><h3>${esc(d.title)}</h3><p>${esc(d.excerpt)}</p><div class="metadata">发表 ${fmt(d.published_at)} · 采集 ${fmt(d.captured_at)}${d.available_at&&d.available_at!==d.captured_at?" · 收录 "+fmt(d.available_at):""}</div><div class="actions"><button data-doc="${esc(d.document_id)}">查看已采文字</button>${link(d.url)}</div></article>`).join('')+(r.items.length?'':'<div class="empty">没有找到匹配文字。可换一个更具体的原文词语。</div>')});if($('feed-form'))$('feed-form').onsubmit=guarded(async e=>{e.preventDefault();await api('/api/subscriptions/add',{name:$('feed-name').value,kind:$('feed-kind').value,url:$('feed-url').value,tags:$('feed-tags').value.split(/[,，]/).map(x=>x.trim()).filter(Boolean)});await refresh();notice('信源已保存；页面开启时会检查RSS，首次内容归入历史库。也可手动读取或导入RSS文件。')});if($('download-brief'))$('download-brief').onclick=()=>{const u=URL.createObjectURL(new Blob([brief.download_text],{type:'text/plain;charset=utf-8'}));const a=document.createElement('a');a.href=u;a.download=(brief.cadence==='daily'?'订阅日报':'订阅周报')+'.txt';a.click();URL.revokeObjectURL(u)}}
function quoteHtml(c){return `<p>${esc(c.title||candidateSource(c)+"讨论")}</p><p class="small muted">发表 ${fmt(c.published_at)} · 可得 ${fmt(c.available_at)} · ${link(c.url)}</p>${c.edge.evidence.map(e=>`<blockquote>${esc(e.quote)}</blockquote>`).join('')}${c.formal_quote_eligible===false?'<p class="small muted">引用依据是已采文字字段，图片、外链和编辑历史完整性尚未核验。</p>':''}`}
function candidateReview(id){const c=catalogue.candidates.find(x=>x.candidate_id===id);if(c.edge.support_type!=='explicit'||c.edge.decision==='needs_independent_review'){modal('待核关系',quoteHtml(c)+'<p class="notice warm">这条关系尚需独立语义复核，目前保留为研究线索，暂不提供明确因果主张的建档操作。</p>');return}modal('核对解释与归属',quoteHtml(c)+`<form id="review-form"><div class="form-grid"><div><label for="review-operation">本次操作</label><select id="review-operation"><option value="register">建立新研究档案</option><option value="attach">补充已有档案证据</option><option value="branch">建立关联分支</option><option value="reject">排除此候选</option></select></div><div><label for="review-target">已有档案（补证据或分支时选择）</label><select id="review-target"><option value="">请选择</option>${catalogue.records.map(r=>`<option value="${esc(r.narrative_id)}">${esc(r.definition.title)}</option>`).join('')}</select></div></div><label for="review-title">档案名称</label><input id="review-title" value="${esc(c.edge.cause+' → '+c.edge.effect)}" maxlength="300"><div class="form-grid"><div><label for="review-cause">原因</label><input id="review-cause" value="${esc(c.edge.cause)}" maxlength="300"></div><div><label for="review-effect">结果</label><input id="review-effect" value="${esc(c.edge.effect)}" maxlength="300"></div><div><label for="review-condition">条件</label><input id="review-condition" value="${esc(specified(c.edge.condition_text||'unspecified'))}" maxlength="300"></div><div><label for="review-horizon">期限</label><input id="review-horizon" value="原文未指定" maxlength="300"></div></div><label for="review-relation">与已有档案的关系</label><select id="review-relation"><option value="same_claim">同一主张</option><option value="counterargument">反向解释</option><option value="related_context">相关背景</option></select><label for="reviewer">复核者</label><input id="reviewer" required maxlength="100" value="本机研究者"><label for="reason">复核理由</label><textarea id="reason" required maxlength="1000" placeholder="说明因果关系、说话人、条件和归属"></textarea><div class="actions"><button class="primary">预览审核结果</button></div></form>`);$('review-form').onsubmit=guarded(async e=>{e.preventDefault();const operation=$('review-operation').value;const definition=Object.fromEntries(['title','cause','effect','condition','horizon'].map(k=>[k,['condition','horizon'].includes(k)&&$('review-'+k).value==='原文未指定'?'unspecified':$('review-'+k).value]));const p=await api('/api/catalog/preview',{operation,candidate_id:id,narrative_id:['attach','branch'].includes(operation)?$('review-target').value:null,definition:['register','branch'].includes(operation)?definition:null,relation:$('review-relation').value,reviewer:$('reviewer').value,reason:$('reason').value});confirmPreview(p)})}
function confirmPreview(p){const names=['原文支持这条有限解释，来源归属已核对','已区分因果解释与并列、目的、定义等关系','目标、条件、期限及归属已核对','理解此档案尚未证明ETF收益影响'];modal('保存前核对',`${p.definition?`<h3>${esc(p.definition.title)}</h3><p>${esc(p.definition.cause)} → ${esc(p.definition.effect)}</p>`:''}<p>${esc(p.reason)}</p>${p.candidate?quoteHtml(p.candidate):''}<div id="checks">${p.confirmations.map((k,i)=>`<label><input type="checkbox" value="${esc(k)}">${names[i]}</label>`).join('')}</div><div class="actions"><button id="confirm-review" class="primary" disabled>保存审核与档案记录</button></div>`);$('checks').onchange=()=>{$('confirm-review').disabled=[...$('checks').querySelectorAll('input')].some(c=>!c.checked)};$('confirm-review').onclick=guarded(async()=>{const r=await api('/api/catalog/confirm',{plan_id:p.plan_id,confirmations:[...$('checks').querySelectorAll('input:checked')].map(c=>c.value)});$('dialog').close();await refresh();notice('审核记录已保存，旧版本与证据仍可追溯。');if(r.narrative_id)await openNarrativeWorkspace(r.narrative_id)})}
function circulationHtml(o){return `<section class="scope-note"><h3>这条解释的传播证据</h3><div class="stats circulation-stats">${[['来源文本',o.source_documents],['相同正文分组',o.exact_body_groups],['出现的发布日期',o.publication_days.length],['独立表达人数','待核']].map(([label,n])=>`<div class="stat"><span>${label}</span><b>${n}</b></div>`).join('')}</div><p class="small muted">只描述当前定义下已关联的解释文本。一个帖子多条解释或多个正文版本，不重复计作多个来源；相同正文分组不代表独立出处。</p><p class="small">同一主张 ${o.relation_documents.same_claim} 份来源 · 反向解释 ${o.relation_documents.counterargument} 份来源${o.current_context_links?` · 另有 ${o.current_context_links} 条背景关联`:''}</p><p class="small muted">一份来源可同时包含同一主张和反向解释，两个数量可能重叠；反向解释也需要跟踪。</p>${o.publication_days.length?`<p class="small">原文发布日期分布：${o.publication_days.map(x=>`${esc(x.day)}（${x.source_documents}份）`).join('、')}</p>`:'<p class="small muted">原文发布日期尚待核对。</p>'}${positionHtml(o)}${o.historical_definition_links?`<p class="small muted">另有 ${o.historical_definition_links} 条旧定义关联，保留在历史记录中，未合入当前定义的数量。</p>`:''}<details><summary>为什么暂未进入重点跟踪</summary><ul>${o.gaps.map(x=>`<li>${esc(x)}</li>`).join('')}</ul><p class="small muted">${esc(o.method_note)}</p></details></section>`}
function positionHtml(o){return `<p class="small">原响应可核的平台作者账号：${o.recovered_provider_accounts??'未知'}${o.provider_account_documents_unknown?`；${o.provider_account_documents_unknown}份来源账号待核`:''}。账号数量不代表独立表达人数。</p>${o.reference_evidence.length?`<p class="small muted">原响应中记录 ${o.reference_evidence.length} 条引用/回复/转载目标；引用不等于赞同，未采到目标正文不补传播路径。</p>`:''}<h3>作者对这条主张的表态</h3>${o.author_position_documents?`<p class="small">${Object.entries(o.author_position_documents).map(([k,n])=>`${esc(positionNames[k]||k)} ${n}份来源`).join(' · ')}</p>`:'<p class="small muted">尚未完成片段立场复核。</p>'}<p class="small muted">${o.author_position_documents_unreviewed}份来源尚未完成复核。标签针对所审片段及当前条件命题，不是投资者真实信念。</p>`}
function positionReviewEntry(review){
  return `<div class="scope-note"><b>作者片段立场：${esc(positionNames[review.position])}</b>
    <p class="small muted">档案版本 v${esc(review.definition_version)} · ${esc(fmt(review.recorded_at))} · ${esc(review.reviewer)}${review.reviewer_kind==='codex_demo_review'?' · Codex开发复核':''}</p>
    ${review.target?`<p class="small muted">${esc(review.target.cause)} → ${esc(review.target.effect)} · 条件 ${esc(specified(review.target.condition))} · 期限 ${esc(specified(review.target.horizon))}</p>`:''}
    <p>${esc(review.reason)}</p>${review.evidence.map(span=>`<blockquote>${esc(span.quote)}</blockquote>`).join('')}</div>`;
}
function positionReviewHtml(o,cid){
  const review=o.author_position_reviews.find(item=>item.candidate_id===cid);
  return review?positionReviewEntry(review):'';
}
const narrativeArchiveLabels={register:'审核建档',attach:'补充证据',branch:'建立分支',revise:'修订定义',tracking_check:'检查后续资料',source_observation_review:'作者片段立场复核'};
function renderNarrativeArchiveHistory(dossier,showAuditTools){
  const record=dossier.record,versions=new Set();
  const rows=dossier.timeline.map(event=>{
    const summary=`${esc(narrativeArchiveLabels[event.kind]||event.kind)} · 档案版本 v${esc(event.version)} · ${esc(fmt(event.recorded_at))}`;
    const definition=versions.has(event.version)?null:event.definition;
    if(definition)versions.add(event.version);
    let detail=definition?`<dl class="scope-note"><dt>该版本名称</dt><dd>${esc(definition.title)}</dd>
      <dt>主张</dt><dd>${esc(definition.cause)} → ${esc(definition.effect)}</dd>
      <dt>条件</dt><dd>${esc(specified(definition.condition||'unspecified'))}</dd>
      <dt>期限</dt><dd>${esc(specified(definition.horizon||'unspecified'))}</dd></dl>`:'';
    if(event.kind==='source_observation_review'&&event.review)detail+=positionReviewEntry(event.review);
    else if(event.review)detail+=`<p class="small muted">${esc(event.review.reviewer)}${event.review.reviewer_kind==='codex_demo_review'?' · Codex开发复核':''}</p><p>${esc(event.review.reason)}</p>`;
    if(Number.isInteger(event.check?.reading_candidate_count)){
      detail+=`<p class="small muted">本次检查记录 ${event.check.reading_candidate_count} 篇待读材料</p>`;
    }
    return `<li data-archive-event="${esc(event.seq)}">${detail?`<details><summary>${summary}</summary>${detail}</details>`:`<p>${summary}</p>`}</li>`;
  }).reverse();
  return `<section class="narrative-archive-history"><h3>${esc(record.definition.title)}</h3>
    <p class="small muted">当前档案版本 v${esc(record.version)} · 资料截止 ${esc(fmt(dossier.evidence_as_of))}</p>
    <ol class="narrative-archive-events">${rows.join('')}</ol>
    ${showAuditTools?`<button type="button" class="subtle" data-record-audit="${esc(record.narrative_id)}">打开档案审核工具 →</button>`:''}</section>`;
}
async function readNarrativeArchive(id){
  const dossier=await api('/api/catalog/dossier',{narrative_id:id});
  if(dossier.narrative_id!==id||dossier.record?.narrative_id!==id||!Array.isArray(dossier.timeline)){
    throw Error('档案记录与当前选择不一致，请重新打开。');
  }
  return dossier;
}
async function openNarrativeHistory(id){
  const origin=page;
  const etfSymbol=origin==='etfs'?currentETFResearch()?.symbol:null;
  const current=()=>{
    if(page!==origin)return false;
    if(origin==='etfs'){
      const research=currentETFResearch();
      return Boolean(etfSymbol)&&research?.symbol===etfSymbol&&
        research.selected_narrative?.narrative_id===id&&!research.topic_view;
    }
    if(origin==='study')return typeof narrativeStudyDesk!=='undefined'&&narrativeStudyDesk.view?.tracking?.watch?.id===id;
    return origin==='narratives'&&selectedRecord===id;
  };
  if(!current())return;
  const title='档案版本与历史记录';
  modal(title,'<p id="narrative-history-loading" role="status">正在读取已存档案版本…</p>');
  const marker=$('narrative-history-loading');
  const owns=()=>Boolean($('dialog')?.open&&$('narrative-history-loading')===marker);
  try{
    const dossier=await readNarrativeArchive(id);
    if(!owns())return;
    if(!current()){$('dialog').close();return}
    modal(title,renderNarrativeArchiveHistory(dossier,origin!=='narratives'));
  }catch(error){
    if(!owns())return;
    if(!current()){$('dialog').close();return}
    modal(title,`<p role="alert">${esc(error.message)}</p>`);
  }
}
function provenanceHtml(p){return p.status==='raw_provider_fields_recovered'?`<p>已回读保存的原响应，正文、日期与来源匹配。</p><p class="small">平台账号指纹：${p.account_key?esc(p.account_key.slice(0,12)):'未知'}；识别到${p.references.length}条当前响应中的引用/回复/转载目标字段。</p><p class="small muted">平台账号不代表已核验真实人物或独立原创；引用不等于认可。字段识别范围有限，尚未核完整传播历史。${p.references.map(r=>`${esc(({quoted_post:'引用帖子',reposted_post:'转载帖子',reply_to:'回复目标',provider_repost_reference:'平台转载目标'})[r.kind]||r.kind)} ${esc(r.post_id)}`).join('；')}</p>`:'<p class="notice">这份资料尚无足够的原响应账号证明，作者保持未知。媒体来源名称或报道中的公司不能当作作者账号。</p>'}
async function reviewPosition(nid,cid,evidenceId,cached=null){
  const inline=Boolean(evidenceId);
  const view=inline?trackingDesk.view:null;
  const watch=view?.watch;
  const source=view?.evidence.find(item=>item.id===evidenceId),scanId=inline?trackingScanId():null;
  const current=()=>{
    if(!inline)return page==='narratives'&&selectedRecord===nid;
    if(!watch||!source||page!=='tracking'||trackingDesk.tab!=='evidence'||trackingDesk.id!==nid||(trackingRouteTarget()||nid)!==nid)return false;
    const active=trackingDesk.view;
    if(trackingScanId()!==scanId)return false;
    const item=active?.evidence.find(item=>item.id===evidenceId);
    return active?.watch?.id===nid&&active.watch.kind==='registered'&&active.watch.revision===watch.revision&&
      active.watch.definition_hash===watch.definition_hash&&trackingAuthorReviewCandidates(item).has(cid)&&
      item.body_hash===source.body_hash&&item.document_ref===source.document_ref;
  };
  if(!current())throw Error('当前证据或档案版本已变化，请重新选择。');
  const title='核对作者对这条主张的表态';
  modal(title,'<p id="position-review-loading" role="status">正在校验已存原文和档案版本…</p>');
  const loading=$('position-review-loading');
  const ownsLoading=()=>Boolean($('dialog')?.open&&$('position-review-loading')===loading);
  try{
    const latest=await api('/api/catalog/summary');
    if(!ownsLoading())return;
    const bundle=await api('/api/narrative/observations',{narrative_id:nid});
    if(!ownsLoading())return;
    if(!current()){$('dialog').close();return}
    const r=bundle.dossier.record,targetHash=bundle.observations.definition_hash;
    const e=r.evidence.find(item=>item.candidate_id===cid&&item.version===r.version&&item.relation!=='related_context');
    const documentId=e&&'corpus:'+e.candidate.doc_id;
    if(r.narrative_id!==nid||!e||inline&&(r.version!==watch.revision||targetHash!==watch.definition_hash||
      e.relation!==source.relation||documentId!==source.document_ref||e.candidate.body_hash!==source.body_hash)){
      throw Error('主张或证据范围已更新，请重新选择。');
    }
    const proof=inline?await readStanceOriginal({watchId:nid,scanId,evidenceId,bodyHash:source.body_hash},cached):
      {doc:await api('/api/evidence/document',{document_id:documentId}),drafts:new Map()};
    if(!ownsLoading())return;
    if(!current()){$('dialog').close();return}
    const {doc}=proof,original=e.candidate.edge.evidence[0];
    if((inline?doc.document_ref:doc.document_id)!==documentId||doc.body_hash!==e.candidate.body_hash||typeof doc.body!=='string'||
      !original||[...doc.body].slice(original.start,original.end).join('')!==original.quote){
      throw Error('已存正文或引文与档案证据不一致，请重新打开。');
    }
    const reviews=(r.source_observations||[]).filter(review=>review.candidate_id===cid&&
      review.doc_id===e.candidate.doc_id&&review.body_hash===doc.body_hash).reverse();
    presentStanceReview({
      original:proof,prefix:'position',title,draftKey:'position:'+cid+':'+targetHash,
      scope:`<p class="small muted">档案版本 v${esc(r.version)}</p><p><b>本次目标：</b>${esc(r.definition.cause)} → ${esc(r.definition.effect)}</p>
        <p class="small muted">条件 ${esc(specified(r.definition.condition))} · 期限 ${esc(specified(r.definition.horizon))}</p>`,
      history:reviews.length?`<details class="position-history"><summary>历史复核记录（${reviews.length}）</summary>${reviews.map(positionReviewEntry).join('')}</details>`:'',
      fields:`<label for="position-label">原文作者在所审片段中的表态</label><select id="position-label">${['undetermined','accept','reject','withhold_judgment','no_expressed_position'].map(key=>`<option value="${key}">${positionNames[key]}</option>`).join('')}</select>`,
      extra:`<label for="position-reviewer">复核者</label><input id="position-reviewer" required maxlength="100" value="本机研究者">
        <label for="position-reviewer-kind">复核类型</label><select id="position-reviewer-kind"><option value="user">本机用户复核</option><option value="codex_demo_review">Codex开发复核</option></select>
        <label><input type="checkbox" id="position-scope" required>已区分原文作者与被引用来源；判断仅针对这个条件命题及所审片段。</label>`,
      quote:original.quote,quoteLimit:12000,submitLabel:'保存片段立场复核',current,
      alternatives:comparisonStanceAlternative(proof),
      save:(span,reason)=>api('/api/catalog/annotate-source',{
        narrative_id:nid,candidate_id:cid,definition_version:r.version,target_hash:targetHash,expected_revision:latest.revision,
        position:$('position-label').value,evidence:[span],reason,reviewer:$('position-reviewer').value,reviewer_kind:$('position-reviewer-kind').value
      }),
      afterSave:async()=>{
        if(current()){
          await refresh();
          if(!inline&&current())await showRecord(nid);
        }else await loadWorkspacePart('catalogue');
        notice('片段立场已保存，可在历史复核记录中查看。');
      }
    });
  }catch(error){
    if(!ownsLoading())return;
    $('dialog').close();
    throw error;
  }
}
async function showRecord(id){selectedRecord=id;const bundle=await api('/api/narrative/observations',{narrative_id:id});const d=bundle.dossier,o=bundle.observations;if(page!=='narratives'||selectedRecord!==id)return;const r=d.record;$('dossier').innerHTML=`<span class="chip">档案版本 ${r.version}</span><span class="chip warm">传播待核</span>${r.review.reviewer_kind==='codex_demo_review'?'<span class="chip warm">Codex开发复核 · 非独立金标准</span>':''}<h2>${esc(r.definition.title)}</h2><p>${esc(r.definition.cause)} → ${esc(r.definition.effect)}</p><p class="small muted">条件 ${esc(specified(r.definition.condition))} · 期限 ${esc(specified(r.definition.horizon))}<br>建档 ${fmt(r.first_registered_at)} · 资料截止 ${fmt(d.evidence_as_of)}</p><div class="notice">活动状态尚待连续资料与入选规则。档案记录的是来源解释，不是已确认的真实因果影响。</div>${circulationHtml(o)}<div class="actions"><button id="check-record">检查后续资料</button><button data-market-record="${esc(r.narrative_id)}">查看ETF研究背景</button></div><h3>原文与归属</h3>${r.evidence.map(e=>`<div>${quoteHtml(e.candidate)}<p class="small muted">复核理由：${esc(e.review.reason)}<br>复核者 ${esc(e.review.reviewer)}</p>${e.version===r.version&&e.relation!=='related_context'?`<button data-position="${esc(e.candidate_id)}" data-narrative="${esc(r.narrative_id)}">核对作者立场</button>${positionReviewHtml(o,e.candidate_id)}`:''}</div>`).join('')}<button type="button" data-record-history="${esc(r.narrative_id)}">档案版本与历史记录</button><div class="divider"></div><h3>最近复核研究卡</h3><div id="reviewed-research-card"></div><h3>研究助手</h3><label for="record-question">围绕该档案提问</label><input id="record-question" maxlength="1000" placeholder="哪些条件会改变这条解释？"><div class="actions"><button id="ask-record" class="primary">查原文并回答</button></div><div id="assistant-answer"></div>`;await showReviewedCard(id);if(typeof annotateContextTargets==='function')annotateContextTargets();$('check-record').onclick=guarded(async()=>{const c=await api('/api/catalog/check',{narrative_id:id});notice(`已检查当前资料：${c.reading_candidate_count} 篇待阅读材料，${c.new_pending_candidates.length} 条新待审候选。尚未判定叙事升温或休眠。`)});$('ask-record').onclick=guarded(()=>startJob({mode:'analyze',narrative_id:id,question:$('record-question').value||'解释这条叙事的原文依据、条件和局限。'},'assistant-answer'))}
async function showReviewedCard(id){const response=await api('/api/research/card',{narrative_id:id});if(page!=='narratives'||selectedRecord!==id||!$('reviewed-research-card'))return;const c=response.card;$('reviewed-research-card').innerHTML=c?`<div class="scope-note"><span class="chip warm">Codex开发复核 · 非独立金标准</span><h3>${esc(c.question)}</h3><p>${esc(c.reviewed_answer_chinese)}</p><details><summary>查看修改理由与原文</summary><ul>${c.corrections.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>${c.evidence_citations.map(q=>`<blockquote>${esc(q.quote)}</blockquote>${link(q.url)}`).join('')}</details><p class="small muted">复核 ${fmt(c.reviewed_at)} · ${esc(c.reviewer)}。原模型答复保留，未宣布自动语义通过。</p></div>`:'<p class="small muted">当前资料范围尚无已复核研究卡。</p>'}
async function startJob(args,target){
  const context=args.mode==='discover'?selectedDocument:args.narrative_id;
  const scope={revision:catalogue.revision,dataset:catalogue.scope.dataset_id};
  const active=()=>args.mode==='discover'?selectedDocument===context:
    page==='narratives'&&selectedRecord===context;
  const write=html=>{if(active()&&$(target))$(target).innerHTML=html};
  const job=await api('/api/catalog/harness',{...args,expected_catalogue_revision:scope.revision,expected_dataset_id:scope.dataset});
  write('<p role="status" class="notice">Harness已接收任务，正在查阅原文。回答会保留本次资料范围。</p>');
  const poll=async()=>{try{
    const j=await api('/api/catalog/job',{job_id:job.job_id});
    if(j.status==='running'){setTimeout(poll,1500);return}
    if(!active())return;
    if(j.status==='failed'){write('<p role="status" class="notice warm">本次分析未完成，记录已保留。可核对后手动重试。</p>');return}
    if(j.scope_changed_since_request||catalogue.revision!==scope.revision||catalogue.scope.dataset_id!==scope.dataset){write('<p class="notice warm">当前档案或资料范围已更新，本次结果保存在原范围记录中。请刷新后重新提问或提取。</p>');return}
    const a=j.answer;
    if(args.mode==='discover'){
      write(`<p class="notice">已提出 ${a.causal_edges.length} 条待核关系，原文引用已恢复。语义和ETF关联仍需审核；未评估情绪或对象语气。</p>${a.causal_edges.length?'<button id="import-new-candidate" class="primary">放入候选审核区</button>':'<p class="muted">所采文字未提出可定位的明确因果解释，已保留本次记录。</p>'}`);
      if($('import-new-candidate'))$('import-new-candidate').onclick=guarded(async()=>{await api('/api/catalog/import-discovery',{job_id:job.job_id});$('dialog').close();page='narratives';history.pushState(null,'','#narratives');await refresh();notice('候选已收录，请核对原因、结果、说话人和条件。')});return;
    }
    write(`<p class="notice">引用已核对，模型解释仍需语义复核。</p><p>${esc(a.answer_chinese).replace(/\n/g,'<br>')}</p><details><summary>展开原文引用与资料时点</summary>${a.evidence_citations.map(c=>`<blockquote>${esc(c.quote)}</blockquote>${link(c.url)}`).join('')}<p class="small muted">${esc(a.limitations.join('；'))}</p>${a.human_scope?`<div class="scope-note"><b>本次资料与档案时点</b><p>${esc(a.human_scope.coverage_note||'')}</p><p>资料库截止 ${fmt(a.human_scope.evidence_as_of)} · 建档 ${fmt(a.human_scope.registered_at)}<br>目录快照截止 ${fmt(a.human_scope.catalog_snapshot_at)}</p>${a.human_scope.sources.map(x=>`<p>原文发布 ${fmt(x.published_at)}<br>实际文字采集 ${fmt(x.captured_at)} · 资料入库 ${fmt(x.available_at)}</p>`).join('')}</div>`:''}</details>`);
  }catch(e){write('<p class="notice warm">任务状态暂未读出，可刷新后核对；没有自动重复调用模型。</p>');notice(e.message,true)}};
  setTimeout(poll,1500);
}
document.addEventListener('click',guarded(async e=>{const p=e.target.closest('[data-page]');if(p){await navigateWorkspacePage(p.dataset.page);return}const unified=e.target.closest('[data-open-narrative]');if(unified){await openNarrativeWorkspace(unified.dataset.openNarrative);return}const archive=e.target.closest('[data-record-history]');if(archive){await openNarrativeHistory(archive.dataset.recordHistory);return}const audit=e.target.closest('[data-record-audit]');if(audit){await openNarrativeAudit(audit.dataset.recordAudit);return}const marketButton=e.target.closest('[data-market-record]');if(marketButton){marketRecord=marketButton.dataset.marketRecord;page='market';location.hash='market/'+marketRecord;marketData=null;render();await loadMarket();return}const pos=e.target.closest('[data-position]');if(pos){await reviewPosition(pos.dataset.narrative,pos.dataset.position,pos.dataset.positionEvidence);return}const c=e.target.closest('[data-candidate]');if(c){candidateReview(c.dataset.candidate);return}const r=e.target.closest('[data-record]');if(r){await showRecord(r.dataset.record);return}const d=e.target.closest('[data-doc]');if(d){const v=await api('/api/evidence/document',{document_id:d.dataset.doc});selectedDocument=v.document_id;window.narrativeEvidenceReader=v;modal(v.title,`<p class="small muted">发表 ${fmt(v.published_at)} · 采集 ${fmt(v.captured_at)} · ${link(v.url)}</p><p class="notice">${v.body_complete?'已取得来源文字，事件与经济事实仍需另行核实。':'仅核对当前已采文字；完整媒体与编辑历史尚未认证。'}</p><div class="actions"><button data-evidence-note>✎ 摘录 / 随手记</button><button type="button" data-record-chat>对话记录</button><button data-knowledge-evidence>☆ 收藏到知识库</button></div><p class="small muted">选中文字后，可摘录或让助手记录；在研究对话输入 /record，也可以说“帮我记下这条线索”。</p><div class="original" id="evidence-reading-body">${esc(v.body)}</div>${v.scope==='review_corpus'?'<div class="actions"><button id="check-source-provenance">核验作者与引用字段</button></div><div id="source-provenance-result"></div>':''}${v.scope==='review_corpus'?'<div class="actions"><button id="discover-this-document" class="primary">从这份文字提取解释</button></div><div id="document-assistant"></div>':'<p class="scope-note">这份新采文字尚待相关性与原文核对后入库，暂未提供模型提取。</p>'}`);if($('check-source-provenance'))$('check-source-provenance').onclick=guarded(async()=>{const p=await api('/api/evidence/provenance',{document_id:v.document_id});$('source-provenance-result').innerHTML=provenanceHtml(p)});if($('discover-this-document'))$('discover-this-document').onclick=guarded(()=>startJob({mode:'discover',doc_id:v.document_id.slice(7)},'document-assistant'));return}const read=e.target.closest('[data-read]');if(read){read.disabled=true;notice('正在手动读取这一个订阅…');try{const report=await api('/api/subscriptions/refresh',{source_id:read.dataset.read});await refresh();notice(subscriptionReadSummary(report))}finally{if(read.isConnected)read.disabled=false}return}const importer=e.target.closest('[data-import]');if(importer){modal('导入这个信源的RSS文件','<p class="muted">选择本机RSS或Atom XML文件，按来源和内容版本保存。</p><input type="file" id="feed-file" accept=".xml,.rss,.atom"><div class="actions"><button id="import-feed" class="primary">收录文件内容</button></div>');$('import-feed').onclick=guarded(async()=>{const f=$('feed-file').files[0];if(!f||f.size>1000000)throw Error('请选择不超过1MB的RSS文件。');const report=await api('/api/subscriptions/import',{source_id:importer.dataset.import,xml:await f.text()});$('dialog').close();await refresh();notice(subscriptionReadSummary(report))});return}const pause=e.target.closest('[data-pause]');if(pause){await api('/api/subscriptions/pause',{source_id:pause.dataset.pause,paused:pause.dataset.paused==='true'});await refresh();return}const b=e.target.closest('[data-brief]');if(b){brief=await api('/api/brief',{cadence:b.dataset.brief});render();return}}));
function routeFromHash(){
  const parts=location.hash.slice(1).split('/'),[legacyName,id]=parts;
  const name=legacyName==='linkage'?'etfs':legacyName;
  if(name==='study')return {page:'study',record:null,story:null,tracking:null,study:parts.slice(1).join('/')||null};
  if(name==='tracking'){let identifier=null;try{identifier=id?decodeURIComponent(id):null}catch{}return {page:'tracking',record:null,story:null,study:null,tracking:identifier}}
  if(name==='forecast'&&parts.length===4&&/^[a-f0-9]{64}$/.test(id)&&
      /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,49}$/.test(parts[2])&&/^\d{4}-\d{2}-\d{2}$/.test(parts[3])){
    return {page:'forecast',tracking:null,record:null,story:null,forecast:{id,topic:parts[2],day:parts[3]}};
  }
  if(name==='story'){
    const kind=parts[1],identifier=parts[2],version=parts[3];
    const valid=kind==='narrative'&&/^narrative-[a-f0-9]{16}$/.test(identifier||'')||kind==='candidate'&&/^candidate-[a-f0-9]{24}$/.test(identifier||'')||kind==='subscription'&&/^subscription-item-[a-f0-9]{24}$/.test(identifier||'')&&/^[a-f0-9]{64}$/.test(version||'');
    if(valid&&kind==='narrative')return {page:'tracking',tracking:identifier,record:null,story:null,study:null};
    return {page:valid?'story':'overview',record:null,tracking:null,story:valid?{kind,id:identifier,...(kind==='subscription'?{version_id:version}:{})}:null};
  }
  const valid=['overview','narratives','evidence','sources','subscriptions','market','etfs','methodology','forecast','etf-library','collection-list','knowledge','settings'].includes(name);
  return {page:valid?name:'overview',tracking:null,record:valid&&name==='market'&&/^narrative-[a-f0-9]{16}$/.test(id||'')?id:null,story:null};
}
function workspacePrimaryPage(route){
  if(['subscriptions','narratives','evidence','sources'].includes(route))return 'subscriptions';
  if(['etfs','market','methodology','forecast','etf-library'].includes(route))return 'etfs';
  if(['tracking','study'].includes(route))return 'tracking';
  if(route==='story')return storySelection?.kind==='narrative'?'tracking':'subscriptions';
  if(route==='collection-list')return 'settings';
  return ['knowledge','settings'].includes(route)?route:'overview';
}
async function loadWorkspaceRoute(route={}){
  if(typeof workspaceBootstrapDependency==='function'&&workspaceBootstrapDependency())return;
  switch(page){
    case 'market':return loadMarket();
    case 'overview':if(typeof loadWorkspaceHome==='function')return loadWorkspaceHome();return;
    case 'story':if(typeof loadStory==='function')return loadStory();return;
    case 'subscriptions':if(typeof sourceDesk!=='undefined'&&sourceDesk.id)return loadSubscriptionSource(sourceDesk.id,{keepReader:true});return;
    case 'settings':if(typeof loadWorkspaceSettings==='function')return loadWorkspaceSettings();return;
    case 'etfs':return loadETFResearch();
    case 'forecast':if(typeof loadForecastReplay==='function')return loadForecastReplay(route.forecast);return;
    case 'methodology':return loadPapers();
    case 'etf-library':return loadSeedLibrary();
    case 'collection-list':return loadCollectionList();
    case 'tracking':if(typeof loadNarrativeTracking==='function')return loadNarrativeTracking(route.tracking||undefined);return;
    case 'knowledge':if(typeof loadKnowledgeLibrary==='function')return loadKnowledgeLibrary();return;
    case 'study':if(typeof loadNarrativeStudy==='function')return loadNarrativeStudy(route.study);return;
  }
}
async function navigateWorkspacePage(target){
  if(page==='study'&&typeof rememberStudyDraft==='function')rememberStudyDraft();
  if(page==='subscriptions'&&typeof rememberDiscoveryReadingPosition==='function')rememberDiscoveryReadingPosition();
  page=target;selectedRecord=null;
  if(page==='market'){marketRecord=null;marketData=null}
  if(location.hash!=='#'+page)history.pushState(null,'','#'+page);render();await loadWorkspaceRoute({page});
}
$('dialog-close').onclick=()=>$('dialog').close();$('reload').onclick=guarded(refresh);const initialRoute=routeFromHash();page=initialRoute.page;marketRecord=initialRoute.record;storySelection=initialRoute.story;
// All page modules are deferred scripts. Wait for them before the first render.
document.addEventListener('DOMContentLoaded',guarded(refresh),{once:true});

window.addEventListener('hashchange',()=>{
  const route=routeFromHash();
  if(route.page!==page||route.forecast||route.page==='settings'||route.page==='etfs'||(route.page==='market'&&route.record!==marketRecord)||(route.page==='story'&&JSON.stringify(route.story)!==JSON.stringify(storySelection))||(route.page==='study'&&route.study!==(typeof narrativeStudyDesk==='undefined'?null:narrativeStudyDesk.id))||(route.page==='tracking'&&route.tracking!==(typeof trackingDesk==='undefined'?null:trackingDesk.id))){
    if(page==='study'&&typeof rememberStudyDraft==='function')rememberStudyDraft();
    if(page==='subscriptions'&&typeof rememberDiscoveryReadingPosition==='function')rememberDiscoveryReadingPosition();
    page=route.page;marketRecord=route.record;storySelection=route.story;marketData=null;selectedRecord=null;render();guarded(()=>loadWorkspaceRoute(route))();
  }
});
