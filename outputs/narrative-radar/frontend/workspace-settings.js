'use strict';

const workspaceSettingsSections=[
 {id:'subscriptions',label:'订阅信源',description:'添加 RSS 和公众号，管理已有订阅与自动更新。'},
 {id:'etf',label:'ETF 自选与提醒',description:'管理自选、页面内监测和异动阈值。'},
 {id:'news',label:'资讯采集',description:'为 ETF 日报维护信源、中英文检索词和采集方式。'},
 {id:'tracking',label:'叙事观察',description:'修订已保存的个人观察命题、匹配词和关联 ETF。'},
 {id:'knowledge',label:'知识库权限',description:'调整收藏的标签、助手引用权限和归档状态。'}
];
const workspaceSettings={subscriptionId:'',watches:null,knowledgeItems:null,knowledgeItem:null,knowledgeRevision:null,knowledgeArchived:false,serial:0,loading:false,error:'',opencliStatus:null,opencliStatusLoading:false,opencliStatusError:'',opencliDoctor:null,opencliDoctorLoading:false,opencliDoctorError:'',opencliSerial:0,opencliDoctorSerial:0};

function workspaceSettingsRoute(){
 const [,section,encodedId]=location.hash.slice(1).split('/');
 let id='';
 try{id=encodedId?decodeURIComponent(encodedId):''}catch{}
 return {section:workspaceSettingsSections.find(item=>item.id===section)||workspaceSettingsSections[0],id};
}
function settingsOption(id,label,selected){return `<option value="${esc(id)}" ${id===selected?'selected':''}>${esc(label)}</option>`}
function renderSettingsSubscriptions(){
 const id=workspaceSettings.subscriptionId,source=feeds.find(feed=>feed.source_id===id);
 return `<label class="settings-selector">已有信源<select id="settings-subscription-select"><option value="">选择要管理的信源</option>${feeds.map(feed=>settingsOption(feed.source_id,feed.name,id)).join('')}</select></label><div class="settings-source-details">${subscriptionSourceOptionsHtml(source)}</div>`;
}
function updateSettingsSubscriptions(){
 const host=$('settings-subscription-options');
 if(host)host.innerHTML=renderSettingsSubscriptions();
}
function renderSettingsETF(){
 if(!etfDesk.state)return '<p class="muted" role="status">正在读取 ETF 设置…</p>';
 const rows=etfDesk.state.watchlist;
 return `<section class="settings-block"><div class="settings-block-heading"><h3>我的自选 <small>${rows.length} / 8</small></h3><button type="button" data-etf-manage>管理自选</button></div>${rows.length?`<ul class="settings-watchlist">${rows.map(w=>`<li>${esc(w.name)} <small>${esc(w.symbol)}</small></li>`).join('')}</ul>`:'<p class="muted">还没有自选 ETF。</p>'}</section><section class="settings-block"><h3>监测与异动提醒</h3><label class="settings-checkbox"><input type="checkbox" id="etf-monitor-enable" ${etfDesk.enabled?'checked':''}> 页面可见时每分钟监测</label>${renderETFRules()}</section>`;
}
function renderSettingsNews(){
 const d=sectorNewsDesk,profiles=sectorNewsAvailableProfiles(d.catalogue),profile=profiles.find(item=>item.sector_id===d.sectorId);
 return `${d.catalogueError?`<p class="notice warm" role="alert">${esc(d.catalogueError)} <button data-sector-catalogue>重新读取</button></p>`:''}${profiles.length?`<label class="settings-selector">观察 ETF<select data-sector-select aria-label="观察 ETF">${profiles.map(item=>settingsOption(item.sector_id,sectorNewsProfileLabel(item),d.sectorId)).join('')}</select></label>${profile?sectorNewsOnlinePanel(profile,{settings:true}):''}`:`<p class="muted">${d.catalogueLoading?'正在读取资讯采集目录…':'当前没有可配置的板块。'}</p>`}`;
}
function updateSettingsNews(){
 const host=$('settings-news-options');
 if(!host)return;
 const html=renderSettingsNews();
 if(host.innerHTML!==html)host.innerHTML=html;
}
function settingsOpencliStatusLabel(code){
 return ({
  ok:'连接正常',
  verified_empty:'本次检索返回空结果',
  opencli_unavailable:'本机未检测到 OpenCLI',
  opencli_browser_unavailable:'OpenCLI 守护进程或浏览器扩展未连接',
  auth_required:'来源要求登录，本轮已停止',
  access_denied:'来源拒绝访问或要求验证，本轮已停止',
  rate_limited:'来源限流，本轮已停止',
  timeout:'OpenCLI 调用超时',
  response_too_large:'响应超过 2MB 上限',
  schema_error:'OpenCLI 响应结构与预期不符',
  opencli_error:'OpenCLI 读取失败',
  skipped_after_previous_refusal:'同轮前序请求已停止，本项跳过'
 })[code]||String(code||'状态待核');
}
function settingsOpencliBoolLabel(value){
 return value===true?'已就绪':value===false?'未连接':'未取得';
}
function renderSettingsOpencli(){
 const desk=workspaceSettings,status=desk.opencliStatus,doc=desk.opencliDoctor;
 const modeMap={node_entry:'Node 直连入口（零 cmd.exe 壳层）',binary:'本机可执行文件',unavailable:'未检测到可执行文件'};
 const platforms=Array.isArray(status?.platforms)?status.platforms:[];
 const stateChip=desk.opencliStatusLoading?'正在读取本机状态…':status?status.available?'本机可用':'未检测到 OpenCLI':'待读取本机状态';
 return `<div class="settings-block-heading"><h3>OpenCLI 本机浏览器检索</h3><span class="chip ${status?.available?'':'warm'}">${esc(stateChip)}</span></div><p class="muted">打开设置页仅检查本机 OpenCLI 可用状态（零子进程、零浏览器启动、零外部请求）。仅支持 7 个只读平台；遇登录、验证码或限流立即停止且不自动重试。</p>${desk.opencliStatusError?`<p class="notice warm" role="alert">${esc(desk.opencliStatusError)}</p>`:''}${status?`<dl class="sector-news-meta"><dt>执行入口</dt><dd>${esc(modeMap[status.command_mode]||status.command_mode||'待核')}</dd><dt>浏览器检查</dt><dd>${status.browser_checked===false?'未启动浏览器（需显式点击下方诊断按钮）':'已检查'}</dd><dt>外部请求数</dt><dd>${esc(String(status.external_requests??0))}</dd></dl><ul class="settings-opencli-platforms">${platforms.map(p=>`<li class="settings-opencli-chip${p.available?' is-available':''}"><b>${esc(p.label||p.id)}</b><span>${p.available?'本机入口可用':'不可用'}</span>${p.note?`<small>${esc(p.note)}</small>`:''}</li>`).join('')}</ul>`:''}<div class="actions"><button type="button" data-settings-opencli-doctor ${desk.opencliDoctorLoading?'disabled':''}>${desk.opencliDoctorLoading?'正在检查浏览器连接…':'检查 OpenCLI 浏览器连接'}</button></div>${desk.opencliDoctorError?`<p class="notice warm" role="alert">${esc(desk.opencliDoctorError)}</p>`:''}${doc?`<div class="settings-opencli-result" role="status"><b>最近浏览器连接诊断 · ${esc(settingsOpencliStatusLabel(doc.status))}${doc.error_code?`（${esc(doc.error_code)}）`:''}</b><p>${esc(doc.message||settingsOpencliStatusLabel(doc.status))}</p><dl class="sector-news-meta"><dt>CLI 版本</dt><dd>${esc(doc.cli_version||'未取得')}</dd><dt>守护进程</dt><dd>${esc(settingsOpencliBoolLabel(doc.daemon_running))}</dd><dt>Chrome 扩展</dt><dd>${esc(settingsOpencliBoolLabel(doc.extension_connected))}</dd><dt>连通性</dt><dd>${esc(settingsOpencliBoolLabel(doc.connectivity_ok))}</dd><dt>检查时间</dt><dd>${esc(doc.checked_at||'未取得')}</dd></dl></div>`:''}`;
}
function updateSettingsOpencli(){
 const host=$('settings-opencli-section');
 if(!host)return;
 const html=renderSettingsOpencli();
 if(host.innerHTML!==html)host.innerHTML=html;
}
async function loadWorkspaceOpencliStatus(){
 const desk=workspaceSettings,hash=location.hash,serial=++desk.opencliSerial;
 const current=()=>page==='settings'&&workspaceSettingsRoute().section.id==='news'&&location.hash===hash&&desk.opencliSerial===serial;
 desk.opencliStatusLoading=true;desk.opencliStatusError='';updateSettingsOpencli();
 try{
  const result=await api('/api/opencli/status');
  if(!current())return;
  desk.opencliStatus=result;
 }catch(error){
  if(current())desk.opencliStatusError=error.message||'本机 OpenCLI 状态暂不可读。';
 }finally{
  if(desk.opencliSerial===serial)desk.opencliStatusLoading=false;
  if(current())updateSettingsOpencli();
 }
}
async function runWorkspaceOpencliDoctor(){
 const desk=workspaceSettings;
 if(desk.opencliDoctorLoading)return;
 const hash=location.hash,serial=++desk.opencliDoctorSerial;
 const current=()=>page==='settings'&&workspaceSettingsRoute().section.id==='news'&&location.hash===hash&&desk.opencliDoctorSerial===serial;
 desk.opencliDoctorLoading=true;desk.opencliDoctorError='';updateSettingsOpencli();
 try{
  const result=await api('/api/opencli/doctor',{});
  if(!current())return;
  desk.opencliDoctor=result;
 }catch(error){
  if(current())desk.opencliDoctorError=error.message||'OpenCLI 浏览器连接检查失败。';
 }finally{
  if(desk.opencliDoctorSerial===serial)desk.opencliDoctorLoading=false;
  if(current())updateSettingsOpencli();
 }
}
function renderSettingsTracking(id){
 const watches=workspaceSettings.watches;
 if(!watches)return '<p class="muted" role="status">正在读取个人观察…</p>';
 if(!watches.length)return '<p class="muted">还没有个人观察。<a href="#tracking">去叙事跟踪新建 →</a></p>';
 const current=watches.find(watch=>watch.id===id);
 const rows=current?[current,...watches.filter(watch=>watch.id!==id)]:watches;
 return `<div class="settings-watch-rows">${rows.map(watch=>`<article class="settings-watch-row"><div><h3>${esc(watch.title)}</h3><p>${esc(watch.proposition)}</p></div><button type="button" data-settings-tracking-edit="${esc(watch.id)}">编辑观察</button></article>`).join('')}</div>`;
}
function settingsKnowledgeItem(){
 const {section,id}=workspaceSettingsRoute(),item=workspaceSettings.knowledgeItem;
 return section.id==='knowledge'&&item?.id===id?item:null;
}
function settingsKnowledgeRevision(){return settingsKnowledgeItem()?workspaceSettings.knowledgeRevision:null}
function renderSettingsKnowledge(){
 const items=workspaceSettings.knowledgeItems,item=settingsKnowledgeItem(),archived=workspaceSettings.knowledgeArchived;
 if(!items||workspaceSettings.loading)return '<p class="muted" role="status">正在读取已收藏的资料…</p>';
 const rows=item&&!items.some(row=>row.id===item.id)?[item,...items]:items;
 return `<div class="settings-knowledge-toolbar"><label class="settings-selector">资料状态<select id="settings-knowledge-status">${settingsOption('active','在库',archived?'archived':'active')}${settingsOption('archived','已归档',archived?'archived':'active')}</select></label><label class="settings-selector">资料<select id="settings-knowledge-select"><option value="">${rows.length?'选择一份资料':'没有符合条件的资料'}</option>${rows.map(row=>settingsOption(row.id,row.title||'保存的文字',item?.id)).join('')}</select></label></div>${item?`<section class="settings-block"><h3>${esc(item.title||'保存的文字')}</h3>${knowledgeSettingsForm(item)}</section>`:'<p class="muted">从上方选择要管理的资料，也可以从<a href="#knowledge">知识库</a>打开单份资料的设置。</p>'}`;
}
function renderWorkspaceSettings(){
 const {section,id}=workspaceSettingsRoute();
 const content={
  subscriptions:()=>`<div id="settings-subscription-options">${renderSettingsSubscriptions()}</div><section class="settings-block">${subscriptionFeedForm()}</section>`,
  etf:renderSettingsETF,
  news:()=>`<div id="settings-news-options">${renderSettingsNews()}</div><section class="settings-block" id="settings-opencli-section">${renderSettingsOpencli()}</section><section class="settings-block"><div class="settings-block-heading"><h3>研究采集清单</h3><a href="#collection-list">打开清单 →</a></div><p class="muted">维护研究用的固定来源、标签与清单版本。</p></section>`,
  tracking:()=>renderSettingsTracking(id),
  knowledge:renderSettingsKnowledge
 };
 return `<section class="workspace-settings"><header class="settings-heading"><h1>设置</h1></header><div class="settings-layout"><nav class="settings-categories" aria-label="设置分类">${workspaceSettingsSections.map(item=>`<a href="#settings/${item.id}" ${item.id===section.id?'aria-current="page"':''}>${item.label}</a>`).join('')}</nav><section class="surface settings-content" aria-labelledby="settings-section-title"><header><h2 id="settings-section-title">${section.label}</h2><p>${section.description}</p></header>${workspaceSettings.error?`<p class="notice warm" role="alert">${esc(workspaceSettings.error)} <button type="button" data-settings-retry>重新读取</button></p>`:content[section.id]()}</section></div></section>`;
}

async function loadWorkspaceSettings({keepForm=false}={}){
 const {section,id}=workspaceSettingsRoute();
 const desk=workspaceSettings,hash=location.hash,serial=++desk.serial;
 const current=()=>page==='settings'&&location.hash===hash&&desk.serial===serial;
 desk.error='';
 desk.loading=section.id==='knowledge'&&!keepForm;
 if(desk.loading)render();
 try{
  if(section.id==='etf'&&!etfDesk.state){
   const state=await api('/api/etf/state');
   if(!etfDesk.state)etfDesk.state=state;
   renderETFStrip();
  }
  if(section.id==='news'){
   const opencliPromise=loadWorkspaceOpencliStatus();
   if(!sectorNewsDesk.catalogue||sectorNewsDesk.catalogueNeedsRefresh)await sectorNewsCatalogue();
   if(current()&&sectorNewsDesk.sectorId)await sectorNewsOnlineReadConfiguration();
   await opencliPromise;
  }
  if(section.id==='tracking'){
   const result=await api('/api/tracking/list');
   if(current())desk.watches=trackingArray(result.items).filter(watch=>watch.kind==='topic');
  }
  if(section.id==='knowledge'){
   const result=id?await api('/api/knowledge/document',{id}):null;
   if(!current())return;
   const item=result?(result.item||result.document||result):null;
   if(item&&item.id!==id)throw Error('资料身份不匹配，请重新选择。');
   if(result)knowledgeAcceptState(result.state);
   const archived=item?item.active===false:desk.knowledgeArchived;
   const list=await api('/api/knowledge/list',{query:'',kind:archived?'archived':'all',tag:null});
   if(!current())return;
   knowledgeAcceptState(list.state);
   updateKnowledgeChatHint();
   desk.knowledgeArchived=archived;
   desk.knowledgeItems=knowledgeArray(list.items);
   desk.knowledgeItem=item;
   desk.knowledgeRevision=result?.state?.revision??null;
  }
 }catch(error){if(current())desk.error=error.message}
 finally{if(current()){desk.loading=false;render()}}
}
function reloadSettingsTracking(){if(page==='settings'&&workspaceSettingsRoute().section.id==='tracking')return loadWorkspaceSettings()}
function reloadSettingsKnowledge(id){const route=workspaceSettingsRoute();if(page==='settings'&&route.section.id==='knowledge'&&route.id===id)return loadWorkspaceSettings({keepForm:true})}
function bindWorkspaceSettings(){
 if($('etf-monitor-enable'))bindETFSettings();
 if($('knowledge-edit-form'))bindKnowledgeSettings(settingsKnowledgeItem(),reloadSettingsKnowledge,settingsKnowledgeRevision());
}

document.addEventListener('change',e=>{
 const target=e.target;
 if(target.id==='settings-subscription-select'){
  workspaceSettings.subscriptionId=target.value;
  const options=$('settings-subscription-options');
  options.querySelector('.settings-source-details').innerHTML=subscriptionSourceOptionsHtml(feeds.find(feed=>feed.source_id===target.value));
 }
 if(target.id==='settings-knowledge-select')location.hash='settings/knowledge'+(target.value?'/'+encodeURIComponent(target.value):'');
 if(target.id==='settings-knowledge-status'){
  workspaceSettings.knowledgeArchived=target.value==='archived';
  if(location.hash!=='#settings/knowledge')location.hash='settings/knowledge';
  else void loadWorkspaceSettings();
 }
});
document.addEventListener('click',guarded(async e=>{
 const target=e.target;
 if(target.closest('[data-settings-close-dialog]')){$('dialog')?.close();return}
 if(page!=='settings')return;
 if(target.closest('[data-settings-retry]')){await loadWorkspaceSettings();return}
 if(target.closest('[data-settings-opencli-doctor]')){await runWorkspaceOpencliDoctor();return}
 if(target.closest('[data-settings-news-edit]')){await sectorNewsSetupOpen(sectorNewsDesk.sectorId,{step:1,settingsOnly:true});return}
 const edit=target.closest('[data-settings-tracking-edit]');
 if(edit){
  const watch=workspaceSettings.watches?.find(item=>item.id===edit.dataset.settingsTrackingEdit);
  if(watch)trackingOpenForm(watch);
 }
}));
