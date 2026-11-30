'use strict';

// Read-only home projections: catalogue/homeFeed/feeds come from refresh(); the
// additional requests read tracking, market and saved forecast summaries. A watch's updated_at
// describes its saved definition/catalogue, never a new scan or a market trend.
// RSS reading, audio controls and explicit AI actions keep their existing hosts.
const workspaceHomeDesk={items:null,watchlist:[],etfs:null,forecasts:null,forecastComparison:null,forecastError:false,loading:false,error:null,serial:0};
const workspaceWelcomeKey='narrative-radar.ui.welcome-dismissed';
let workspaceWelcomeShown=false;
function maybeShowWorkspaceWelcome(){
 const welcome=document.getElementById('workspace-welcome');
 if(!welcome||page!=='overview'||!document.getElementById('workspace-home')||workspaceWelcomeShown||document.hidden||document.querySelector('dialog[open]'))return;
 try{if(localStorage.getItem(workspaceWelcomeKey)==='true')return}catch{}
 welcome.showModal();workspaceWelcomeShown=true;
}
const workspaceArray=value=>Array.isArray(value)?value:[];
const workspaceTime=value=>Number.isFinite(Date.parse(value))?fmt(value):'未记录';
const workspaceNumber=value=>typeof value==='number'&&Number.isFinite(value)?value:null;

function workspaceContextGroup(currentPage){
 const groups=[
  {main:'subscriptions',title:'叙事发现',tabs:[['subscriptions','阅读与播客'],['narratives','候选线索'],['evidence','原文检索']]},
  {main:'etfs',title:'我的ETF',tabs:[['etfs','自选与提醒'],['market','行情与持仓'],['etf-library','资料底库']]},
  {main:'tracking',title:'叙事跟踪',tabs:[['tracking','我的叙事'],['study','使用指引']]}
 ];
 return groups.find(group=>group.tabs.some(([key])=>key===currentPage))||null;
}

function renderWorkspaceContextNav(currentPage){
 const group=workspaceContextGroup(currentPage);if(!group)return '';
 const primary=group.tabs.find(([key])=>key===group.main),tools=group.tabs.filter(([key])=>key!==group.main),active=group.tabs.find(([key])=>key===currentPage);
 return `<nav class="workspace-context-nav" aria-label="${esc(group.title)}内导航"><div class="workspace-context-tabs"><button type="button" data-page="${group.main}" class="${currentPage===group.main?'is-current':''}" ${currentPage===group.main?'aria-current="page"':''}>${currentPage===group.main?'':'‹ '}${esc(primary[1])}</button><details class="workspace-context-tools"><summary>相关工具${currentPage!==group.main?` · ${esc(active?.[1]||group.title)}`:''}</summary><div class="workspace-tool-menu">${tools.map(([key,label])=>`<button type="button" data-page="${key}" class="${key===currentPage?'is-current':''}" ${key===currentPage?'aria-current="page"':''}>${esc(label)}</button>`).join('')}</div></details></div></nav>`;
}

function workspaceHomeWatches(){
 if(workspaceHomeDesk.items!==null)return workspaceHomeDesk.items;
 if(typeof trackingDesk!=='undefined'&&workspaceArray(trackingDesk.items).length)return trackingDesk.items;
 return workspaceArray(catalogue?.records).map(record=>({id:record.narrative_id,kind:'registered',title:record.definition?.title,proposition:[record.definition?.cause,record.definition?.effect].filter(Boolean).join(' → '),revision:record.version,updated_at:record.updated_at,symbols:[]}));
}

function workspaceWatchKind(watch){return watch.kind==='registered'?'已建档解释':'个人观察假说'}
function workspaceWatchSymbols(watch){return [...new Set([...workspaceArray(watch.symbols),...workspaceArray(watch.observation_links).map(link=>link.symbol)].filter(Boolean))]}

function workspaceTrackingUpdates(){
 const rows=workspaceHomeWatches().slice().sort((a,b)=>(Date.parse(b.updated_at)||0)-(Date.parse(a.updated_at)||0)).slice(0,3);
 const cards=rows.map(watch=>`<article class="workspace-watch-card" ${watch.kind==='registered'?`data-headline-narrative="${esc(watch.id)}"`:''}><div class="workspace-card-meta"><span class="chip ${watch.kind==='registered'?'':'warm'}">${workspaceWatchKind(watch)}</span><span>版本 ${esc(watch.revision??watch.version??'未记录')}</span></div><h3><a href="#tracking/${esc(watch.id)}" data-workspace-watch="${esc(watch.id)}">${esc(watch.title||'未命名观察')}</a></h3><p>${esc(watch.proposition||[watch.cause,watch.effect].filter(Boolean).join(' → ')||'打开观察，核对已保存的命题与原文。')}</p><div class="workspace-card-bottom"><span>${watch.kind==='registered'?'档案更新':'观察设定更新'} ${workspaceTime(watch.updated_at)}</span><a href="#tracking/${esc(watch.id)}" data-workspace-watch="${esc(watch.id)}">继续跟踪 →</a></div></article>`).join('');
 return `<section class="surface workspace-tracking-updates"><div class="section-title"><h2>继续跟踪</h2><button type="button" class="subtle" data-page="tracking">全部叙事 →</button></div><p class="workspace-section-note">最近保存的档案与观察设定；更新时间不代表讨论热度。</p>${cards||`<div class="workspace-soft-empty">${workspaceHomeDesk.loading?'正在读取已保存的观察…':'还没有保存的观察。可以从订阅阅读或候选线索开始。'}<button type="button" data-page="subscriptions">发现线索 →</button></div>`}${workspaceHomeDesk.error?`<p class="workspace-load-error" role="status">${esc(workspaceHomeDesk.error)}</p>`:''}</section>`;
}

function workspaceRelatedETFs(){
 const snapshot=workspaceHomeDesk.etfs||(typeof etfDesk!=='undefined'?etfDesk.state:null),watches=workspaceHomeWatches();
 const watchlist=workspaceArray(snapshot?.watchlist).length?snapshot.watchlist:workspaceHomeDesk.watchlist;
 const rows=watchlist.slice(0,4).map(etf=>{
  const related=watches.filter(watch=>workspaceWatchSymbols(watch).includes(etf.symbol));
  const quote=workspaceArray(snapshot?.quotes).find(item=>item.symbol===etf.symbol),last=workspaceNumber(quote?.last);
  return `<article class="workspace-etf-card"><div class="workspace-etf-title"><button type="button" data-etf-focus="${esc(etf.symbol)}"><b>${esc(etf.name||etf.symbol)}</b><span>${esc(etf.symbol)}</span></button><div>${last===null?'—':last.toFixed(last<10?3:2)}<small>${quote?'已存报价':'暂无已存报价'}</small></div></div>${quote?`<p class="workspace-etf-time">行情 ${workspaceTime(quote.quote_at)}</p>`:''}<div class="workspace-etf-relations">${related.length?related.slice(0,2).map(watch=>`<a href="#tracking/${esc(watch.id)}" data-workspace-watch="${esc(watch.id)}">${esc(watch.title||'观察假说')} <span>→</span></a>`).join(''):'<p>尚未保存与叙事的观察关系。</p>'}</div>${related.length?'<small class="workspace-etf-scope">已保存的观察关系，ETF暴露与影响待核。</small>':''}</article>`;
 }).join('');
 return `<section class="surface workspace-home-etfs"><div class="section-title"><h2>我的ETF观察</h2><button type="button" class="subtle" data-page="etfs">查看自选 →</button></div><p class="workspace-section-note">已存行情与个人关注关系，实际持仓与影响仍需核对。</p>${rows||'<div class="workspace-soft-empty">尚未读取自选ETF。<button type="button" data-page="etfs">查看我的ETF →</button></div>'}</section>`;
}

function workspaceForecastDifference(value){
 if(!Number.isFinite(value))return '暂无';
 const rounded=Math.abs(value).toFixed(2);
 return Number(rounded)===0?'与基准基本持平':`${value>0?'领先':'落后'} ${rounded} 个百分点`;
}
function workspaceForecastLink(id,topic,day){
 return '#forecast/'+encodeURIComponent(id)+'/'+encodeURIComponent(topic)+'/'+encodeURIComponent(day);
}
function workspaceForecastComparison(comparison){
 if(!comparison?.rows?.length)return '';
 const benchmark=typeof forecastBenchmarkName==='function'?forecastBenchmarkName(comparison):comparison.benchmark;
 const rows=comparison.rows.map(row=>{
  const asset=typeof forecastAssetName==='function'?forecastAssetName(row.asset):row.asset;
  const href=workspaceForecastLink(row.id,comparison.topic_id,comparison.day);
  return `<tr><th scope="row"><a href="${esc(href)}">${esc(asset)}</a></th>
    <td>${workspaceForecastDifference(row.predictions.tn)}</td><td>${workspaceForecastDifference(row.actual)}</td></tr>`;
 }).join('');
 return `<div class="workspace-forecast-comparison"><h3>行业 ETF 对照 <span class="chip grey">历史回放</span></h3>
   <p class="small muted">${esc(comparison.title)} · 共同基准 ${esc(benchmark)} · ${esc(comparison.entry)} 至 ${esc(comparison.exit)}</p>
   <div class="workspace-forecast-table"><table><thead><tr><th scope="col">研究对象</th>
     <th scope="col">行情＋报道占比预测</th><th scope="col">实际表现</th></tr></thead><tbody>${rows}</tbody></table></div></div>`;
}
function workspaceForecastCards(){
 const items=workspaceArray(workspaceHomeDesk.forecasts).filter(item=>item.benchmark==='000300.SH'&&item.benchmark_type==='index');
 const comparison=workspaceForecastComparison(workspaceHomeDesk.forecastComparison);
 if(!items?.length&&!comparison&&!workspaceHomeDesk.forecastError)return '';
 const cards=workspaceArray(items).map(item=>{
  const methods=Object.entries(item.predictions).filter(([key])=>key!=='zero');
  const details=methods.map(([key,value])=>{
   const name=typeof forecastModelName==='function'?forecastModelName(key,item.model_labels[key]):item.model_labels[key];
   return `<div><dt>${esc(name)}</dt><dd>${workspaceForecastDifference(value)}</dd></div>`;
  }).join('');
  const href=workspaceForecastLink(item.id,item.topic_id,item.day);
  const asset=typeof forecastAssetName==='function'?forecastAssetName(item.asset):item.asset;
  const benchmark=typeof forecastBenchmarkName==='function'?forecastBenchmarkName(item):item.benchmark;
  const status=item.status==='settled'?'已结算':item.status==='awaiting_score'?'已到期 · 待结算':'未到期';
  return `<article><span class="chip">${status}</span><h3><a href="${esc(href)}">${esc(item.title)}</a></h3>
    <p>${esc(asset)} 相对 ${esc(benchmark)}</p>
    <dl aria-label="预测收益差">${details}</dl>
    ${item.status==='settled'?`<p><b>实际 ${workspaceForecastDifference(item.actual)}</b></p>`:''}
    <p class="small muted">${esc(item.entry)} 开盘至 ${esc(item.exit)} 收盘</p></article>`;
 }).join('');
 return `<section class="surface workspace-home-forecasts"><div class="section-title"><h2>ETF 预测实验</h2><a href="#forecast">查看全部 →</a></div>
   ${workspaceHomeDesk.forecastError?'<p class="small muted" role="status">本次未能读取预测记录，可到实验页查看。</p>':''}
   ${comparison}
   ${cards?`<details class="workspace-forecast-live" ${comparison?'':'open'}><summary>已保存的前瞻预测</summary><div class="workspace-forecast-grid">${cards}</div></details>`:''}</section>`;
}

function renderWorkspaceHome(){
 return `<div id="workspace-home" class="workspace-home"><header class="workspace-home-heading"><div><h1>叙事动态</h1><p>关注的解释、ETF与信源，今天有什么值得继续看。</p></div><button type="button" data-page="subscriptions">发现新线索 →</button></header><div id="workspace-home-headline">${typeof renderHeadlineHero==='function'?renderHeadlineHero():'<div class="empty">正在读取已保存的头条…</div>'}</div>${workspaceForecastCards()}<div class="workspace-home-columns">${workspaceTrackingUpdates()}${workspaceRelatedETFs()}</div><div id="workspace-home-subscription-updates">${typeof renderSubscriptionUpdates==='function'?renderSubscriptionUpdates():''}</div></div>`;
}

async function loadWorkspaceHome(){
 if(page!=='overview')return;
 const serial=++workspaceHomeDesk.serial;workspaceHomeDesk.loading=true;workspaceHomeDesk.error=null;
 const forecastRequest=window.guestShare?Promise.resolve({items:[]}):api('/api/etf/forecast-replay/latest',{});
 const results=await Promise.allSettled([api('/api/tracking/list'),api('/api/etf/state'),forecastRequest]);
 if(serial!==workspaceHomeDesk.serial)return;
 const [tracking,etfs,forecasts]=results;
 if(tracking.status==='fulfilled'){
  workspaceHomeDesk.items=workspaceArray(tracking.value.items);
  workspaceHomeDesk.watchlist=workspaceArray(tracking.value.watchlist);
 }else workspaceHomeDesk.error='部分观察未能读取；可打开叙事跟踪重试。';
 if(etfs.status==='fulfilled')workspaceHomeDesk.etfs=etfs.value;
 workspaceHomeDesk.forecastError=forecasts.status!=='fulfilled';
 if(forecasts.status==='fulfilled'){
  workspaceHomeDesk.forecasts=workspaceArray(forecasts.value.items);
  workspaceHomeDesk.forecastComparison=forecasts.value.comparison||null;
 }
 workspaceHomeDesk.loading=false;
 if(page==='overview')render();
}

function bindWorkspaceHome(){
 const home=document.getElementById('workspace-home');if(!home)return;
 if(home.dataset.workspaceBound==='true')return;home.dataset.workspaceBound='true';
 const headline=typeof selectedHeadline==='function'?selectedHeadline():null,hero=home.querySelector('.switchable-hero');
 if(headline?.kind==='narrative'&&hero){
  hero.dataset.workspaceHeroWatch=headline.id;
  hero.querySelectorAll('.hero-title-link,.hero-actions a.hero-primary').forEach(anchor=>anchor.setAttribute('href','#tracking/'+headline.id));
 }
 // Capture before the existing generic headline listener follows a story route.
 // Candidate and subscription headline events retain their original identities.
 home.addEventListener('click',event=>{
  if(event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
  const target=event.target.closest('[data-workspace-watch]'),headlineHero=event.target.closest('[data-workspace-hero-watch]');
  const narrativeClick=headlineHero&&!event.target.closest('button,select,input,textarea,details')&&(!event.target.closest('a')||event.target.closest('.hero-title-link,a.hero-primary'));
  const id=target?.dataset.workspaceWatch||(narrativeClick?headlineHero.dataset.workspaceHeroWatch:null);if(!id)return;
  event.preventDefault();event.stopPropagation();
  if(typeof openNarrativeWorkspace==='function')guarded(()=>openNarrativeWorkspace(id))();else location.hash='tracking/'+id;
 },true);
 maybeShowWorkspaceWelcome();
}

document.addEventListener('click',guarded(async event=>{
 const action=event.target.closest('[data-workspace-welcome]');if(!action)return;
 const welcome=document.getElementById('workspace-welcome');if(!welcome?.open)return;
 if(action.dataset.workspaceWelcome==='dismiss'){
  try{localStorage.setItem(workspaceWelcomeKey,'true')}catch{
   document.getElementById('workspace-welcome-status').textContent='浏览器未能保存设置。本次可以关闭，允许本地存储后才能记住“不再弹出”。';return;
  }
 }
 welcome.close();
 if(action.dataset.workspaceWelcome==='start')await navigateWorkspacePage('study');
}));
document.addEventListener('visibilitychange',()=>{if(!document.hidden)maybeShowWorkspaceWelcome()});
document.addEventListener('close',event=>{if(event.target.id!=='workspace-welcome')maybeShowWorkspaceWelcome()},true);

// Both reading modes stay mounted. Tab changes only reveal an existing panel:
// saved text, selection anchors, reader position and the global audio stay alive.
const discoveryWorkspaceKey='narrative-radar.discovery.mode';
const discoveryWorkspaceDesk={loaded:false,mode:'etf',mobileReading:{etf:false,sources:false},scrolls:{etf:[],sources:[]},sourceRange:null};
function discoveryActiveMode(){
 if(!discoveryWorkspaceDesk.loaded){discoveryWorkspaceDesk.loaded=true;try{const saved=localStorage.getItem(discoveryWorkspaceKey);if(saved==='sources'||saved==='etf')discoveryWorkspaceDesk.mode=saved}catch{}}
 return discoveryWorkspaceDesk.mode;
}
function discoveryPanelPositionKey(node,mode){
 return JSON.stringify([node.dataset?.readerKey??null,node.dataset?.positionKey??null,mode==='sources'&&typeof sourceDesk!=='undefined'?sourceDesk.id:null]);
}
function discoveryRememberPanel(mode){
 const panel=document.getElementById('discovery-mode-'+mode);if(!panel?.querySelectorAll)return;
 const previous=discoveryWorkspaceDesk.scrolls[mode],visible=Array.from(panel.querySelectorAll('.subscription-episodes,#subscription-reading,.discovery-news-list,.discovery-news-reading')).filter(node=>!node.getClientRects||node.getClientRects().length>0);
 discoveryWorkspaceDesk.scrolls[mode]=[...previous.filter(saved=>!visible.includes(saved.node)),...visible.map(node=>({node,top:node.scrollTop,left:node.scrollLeft,positionKey:discoveryPanelPositionKey(node,mode)}))];
 if(mode==='sources'&&typeof rememberDiscoveryReadingPosition==='function')rememberDiscoveryReadingPosition();
 if(mode==='sources'&&typeof window!=='undefined'){
  const selected=window.getSelection?.(),range=selected?.rangeCount?selected.getRangeAt(0):null;
  if(range&&!range.collapsed&&panel.contains?.(range.commonAncestorContainer))discoveryWorkspaceDesk.sourceRange=range.cloneRange();
 }
}
function discoveryRestorePanel(mode){
 const panel=document.getElementById('discovery-mode-'+mode);if(!panel)return;
 if(mode==='sources'&&typeof restoreDiscoveryReadingPosition==='function')restoreDiscoveryReadingPosition();
 for(const saved of discoveryWorkspaceDesk.scrolls[mode])if(panel.contains?.(saved.node)&&(!saved.node.getClientRects||saved.node.getClientRects().length>0)&&saved.positionKey===discoveryPanelPositionKey(saved.node,mode)){saved.node.scrollTop=saved.top;saved.node.scrollLeft=saved.left}
 if(mode==='sources'&&discoveryWorkspaceDesk.sourceRange&&typeof window!=='undefined'){
  const range=discoveryWorkspaceDesk.sourceRange,selected=window.getSelection?.(),editing=document.activeElement?.matches?.('input,textarea,select,[contenteditable="true"]');
  if(!editing&&selected&&!selected.toString()&&panel.contains?.(range.commonAncestorContainer)){selected.removeAllRanges();selected.addRange(range)}
 }
}
function discoverySizeWorkspace(){
 const root=document.getElementById('workspace-discovery');if(!root?.querySelector||typeof window==='undefined')return;
 const mode=discoveryActiveMode(),panel=document.getElementById('discovery-mode-'+mode);
 const desk=panel?.querySelector('#sector-column-workspace:not([hidden]) .sector-column-reader-grid')||panel?.querySelector('.discovery-news-workspace,.discovery-reader-workspace');
 if(!desk?.getBoundingClientRect||!root.style)return;
 const top=Math.max(0,desk.getBoundingClientRect().top);
 root.style.setProperty('--discovery-available-height',Math.max(280,Math.floor(window.innerHeight-top-24))+'px');
}
function discoveryApplyMode(options={}){
 const root=document.getElementById('workspace-discovery');if(!root)return;
 const active=discoveryActiveMode();root.dataset.discoveryMode=active;
 for(const mode of ['etf','sources']){
  const panel=document.getElementById('discovery-mode-'+mode),selected=mode===active;
  if(panel){panel.hidden=!selected;panel.inert=!selected;panel.classList.toggle('is-mobile-reading',discoveryWorkspaceDesk.mobileReading[mode]);panel.setAttribute('aria-hidden',String(!selected))}
  const tab=document.getElementById('discovery-tab-'+mode);if(tab){tab.setAttribute('aria-selected',String(selected));tab.tabIndex=selected?0:-1}
 }
 root.querySelectorAll?.('[data-discovery-only]').forEach(node=>{node.hidden=node.dataset.discoveryOnly!==active});
 if(options.restore)discoveryRestorePanel(active);discoverySizeWorkspace();
}
function discoverySetMode(mode){
 if(mode!=='etf'&&mode!=='sources')return false;
 const previous=discoveryActiveMode();if(previous!==mode)discoveryRememberPanel(previous);
 discoveryWorkspaceDesk.mode=mode;try{localStorage.setItem(discoveryWorkspaceKey,mode)}catch{}
 discoveryApplyMode({restore:previous!==mode});
 if(previous!==mode&&typeof CustomEvent==='function')document.dispatchEvent(new CustomEvent('discovery-mode-changed',{detail:{mode,previous}}));
 return true;
}
function discoveryOpenReading(mode=discoveryActiveMode()){
 if(mode!=='etf'&&mode!=='sources')return;
 if(discoveryActiveMode()===mode)discoveryRememberPanel(mode);
 discoveryWorkspaceDesk.mobileReading[mode]=true;
 if(discoveryActiveMode()===mode)discoveryApplyMode({restore:true});
}
function discoveryShowList(mode=discoveryActiveMode()){
 if(mode!=='etf'&&mode!=='sources')return;
 if(discoveryActiveMode()===mode)discoveryRememberPanel(mode);
 discoveryWorkspaceDesk.mobileReading[mode]=false;
 if(discoveryActiveMode()===mode)discoveryApplyMode({restore:true});
}
function renderDiscoveryWorkspace(){
 const mode=discoveryActiveMode(),sectorBrief=typeof sectorNewsPanel==='function'?sectorNewsPanel({discovery:true}):'<div class="empty">正在读取ETF资讯…</div>';
 const reader=typeof renderSubscriptionWorkspace==='function'?renderSubscriptionWorkspace('',{embedded:true}):'<div class="empty">正在读取订阅与播客…</div>';
 const columnsAvailable=typeof renderSectorColumnsWorkspace==='function';
 const columnsOpen=columnsAvailable&&sectorColumns.open;
 const columnsToggle=columnsAvailable?`<button type="button" id="sector-column-toggle" class="discovery-manage-sources" data-discovery-only="etf" aria-controls="sector-column-workspace" aria-expanded="${columnsOpen}" ${mode==='etf'?'':'hidden'}>${columnsOpen?'返回ETF资讯':'栏目日报'}</button>`:'';
 const etfContent=columnsAvailable?`<div id="sector-column-existing-news" ${columnsOpen?'hidden inert':''}>${sectorBrief}</div>${renderSectorColumnsWorkspace()}`:sectorBrief;
 return `<div id="workspace-discovery" class="workspace-discovery discovery-unified" data-discovery-mode="${mode}"><header class="discovery-heading"><div><h1>叙事发现</h1><p>从关切的市场与信源，发现值得跟踪的线索。</p></div><details class="discovery-more"><summary>更多</summary><div class="discovery-more-menu"><button type="button" data-discovery-brief-tools data-discovery-only="sources" ${mode==='sources'?'':'hidden'}>整理信源日报 / 周报</button><button type="button" data-page="narratives">候选线索</button><button type="button" data-page="evidence">原文检索</button></div></details></header><div class="discovery-mode-bar"><div class="discovery-mode-tabs" role="tablist" aria-label="发现内容"><button type="button" id="discovery-tab-etf" role="tab" aria-selected="${mode==='etf'}" aria-controls="discovery-mode-etf" data-discovery-mode="etf" tabindex="${mode==='etf'?0:-1}">ETF资讯</button><button type="button" id="discovery-tab-sources" role="tab" aria-selected="${mode==='sources'}" aria-controls="discovery-mode-sources" data-discovery-mode="sources" tabindex="${mode==='sources'?0:-1}">我的信源</button></div>${columnsToggle}<button type="button" class="discovery-manage-sources" data-manage-sources data-discovery-only="sources" ${mode==='sources'?'':'hidden'}>选择信源</button></div><section id="discovery-mode-etf" class="discovery-mode-panel ${discoveryWorkspaceDesk.mobileReading.etf?'is-mobile-reading':''}" role="tabpanel" aria-labelledby="discovery-tab-etf" ${mode==='etf'?'':'hidden inert'}>${etfContent}</section><section id="discovery-mode-sources" class="discovery-mode-panel ${discoveryWorkspaceDesk.mobileReading.sources?'is-mobile-reading':''}" role="tabpanel" aria-labelledby="discovery-tab-sources" ${mode==='sources'?'':'hidden inert'}>${reader}</section></div>`;
}

function bindDiscoveryWorkspace(){
 if(page!=='subscriptions')return;
 if(typeof bindPersonalResearch==='function')bindPersonalResearch();
 if(typeof bindDiscoveryReader==='function')bindDiscoveryReader();
 if(typeof bindSectorNewsBrief==='function')bindSectorNewsBrief();
 discoveryApplyMode();
}
document.addEventListener('click',event=>{
 const tab=event.target.closest('[data-discovery-mode]');if(tab?.getAttribute('role')==='tab'){discoverySetMode(tab.dataset.discoveryMode);return}
 if(event.target.closest('[data-discovery-show-list]'))discoveryShowList();
});
document.addEventListener('keydown',event=>{
 const tab=event.target.closest?.('[data-discovery-mode][role="tab"]');if(!tab||!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
 event.preventDefault();const next=event.key==='Home'?'etf':event.key==='End'?'sources':tab.dataset.discoveryMode==='etf'?'sources':'etf';
 discoverySetMode(next);document.getElementById('discovery-tab-'+next)?.focus();
});
if(typeof window!=='undefined')window.addEventListener?.('resize',discoverySizeWorkspace);
