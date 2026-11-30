'use strict';

const workspaceSettingsSections=[
 {id:'subscriptions',label:'订阅信源',description:'添加 RSS 和公众号，管理已有订阅与自动更新。'},
 {id:'etf',label:'ETF 自选与提醒',description:'管理自选、页面内监测和异动阈值。'},
 {id:'news',label:'资讯采集',description:'为 ETF 日报维护信源、中英文检索词和采集方式。'},
 {id:'tracking',label:'叙事观察',description:'修订已保存的个人观察命题、匹配词和关联 ETF。'},
 {id:'knowledge',label:'知识库权限',description:'调整收藏的标签、助手引用权限和归档状态。'}
];
const workspaceSettings={subscriptionId:'',watches:null,knowledgeItems:null,knowledgeItem:null,knowledgeRevision:null,knowledgeArchived:false,serial:0,loading:false,error:''};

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
  news:()=>`<div id="settings-news-options">${renderSettingsNews()}</div><section class="settings-block"><div class="settings-block-heading"><h3>研究采集清单</h3><a href="#collection-list">打开清单 →</a></div><p class="muted">维护研究用的固定来源、标签与清单版本。</p></section>`,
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
   if(!sectorNewsDesk.catalogue||sectorNewsDesk.catalogueNeedsRefresh)await sectorNewsCatalogue();
   if(current()&&sectorNewsDesk.sectorId)await sectorNewsOnlineReadConfiguration();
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
 if(target.closest('[data-settings-news-edit]')){await sectorNewsSetupOpen(sectorNewsDesk.sectorId,{step:1,settingsOnly:true});return}
 const edit=target.closest('[data-settings-tracking-edit]');
 if(edit){
  const watch=workspaceSettings.watches?.find(item=>item.id===edit.dataset.settingsTrackingEdit);
  if(watch)trackingOpenForm(watch);
 }
}));
