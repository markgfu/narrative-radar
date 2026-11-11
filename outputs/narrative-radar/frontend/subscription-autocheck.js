/* Visible-page RSS checks only. No model, media, source search or scheduler. */
(() => {
 'use strict';
 const INTERVAL_MS=300000;
 function createSubscriptionAutoChecker(options){
  const now=options.now||Date.now,schedule=options.schedule||setTimeout,cancel=options.cancel||clearTimeout;
  let enabled=options.enabled!==false,visible=options.visible!==false,closed=false,halted=false,running=false,timer=null,generation=0,controller=null,wakeAgain=false,started=false;
  let lastState=null,lastRunAt=null,lastSummary=null,error=null,checking=null;
  const current=epoch=>epoch===generation&&enabled&&visible&&!closed&&!halted;
  const snapshot=()=>({enabled,visible,closed,halted,running,checking,lastState,lastRunAt,lastSummary,error});
  const emit=()=>options.onState?.(snapshot());
  const clear=()=>{if(timer!==null){cancel(timer);timer=null}};
  const abort=()=>{generation++;controller?.abort();controller=null;clear();checking=null;emit()};
  const plan=()=>{clear();if(enabled&&visible&&!closed&&!halted)timer=schedule(()=>{timer=null;void run()},INTERVAL_MS)};
  async function run(){
   if(!enabled||!visible||closed||halted)return;
   if(running)return;
   clear();running=true;error=null;checking=null;const epoch=generation,results=[];
   controller=new AbortController();const signal=controller.signal;emit();
   try{
    const value=await options.request('/api/subscriptions/auto-status',{},signal);
    if(!current(epoch))return;
    if(!value||!Array.isArray(value.sources))throw Error('订阅检查状态暂不可用，内容覆盖未知。');
    lastState=value;emit();
    // A server-computed due flag prevents client clock drift and duplicate-tab reads.
    const due=value.sources.filter(source=>source.active===true&&source.eligible===true&&source.mode==='remote_https'&&source.due===true&&!source.blocked&&!source.inflight&&!source.in_flight&&!source.requires_manual_retry);
    for(const source of due){
     if(!current(epoch))return;
     checking=source.source_id;emit();
     const result=await options.request('/api/subscriptions/auto-check',{source_id:source.source_id},signal);
     if(!current(epoch))return;
     results.push({...result,source_id:source.source_id});
     const index=lastState.sources.findIndex(row=>row.source_id===source.source_id);
     if(index>=0)lastState={...lastState,sources:lastState.sources.map((row,i)=>i===index?{...row,...result,due:false}:row)};
     checking=null;emit();
    }
    if(!current(epoch))return;
    lastRunAt=new Date(now()).toISOString();
    const checked=results.filter(row=>row.checked===true),failed=results.filter(row=>['failed','blocked'].includes(row.status));
    const counts=checked.map(row=>row.report?.update_counts?.new_publication);
    lastSummary={checked:checked.length,failed:failed.length,new_publications:counts.every(n=>Number.isSafeInteger(n)&&n>=0)?counts.reduce((a,b)=>a+b,0):null,from_this_page:checked.length>0};
    // Read local projections even after another tab won the shared source lock.
    await options.onProjection?.({results,isCurrent:()=>current(epoch),signal});
   }catch(cause){
    if(!current(epoch)||cause?.name==='AbortError')return;
    error=cause?.message||'自动检查未完成，新增更新与内容覆盖未知。';
    lastRunAt=new Date(now()).toISOString();lastSummary={checked:results.filter(r=>r.checked===true).length,failed:1,new_publications:null,from_this_page:false};
    if([401,403].includes(cause?.status)){halted=true;clear()}
   }finally{
    running=false;checking=null;controller=null;emit();
    if(wakeAgain){wakeAgain=false;if(enabled&&visible&&!closed&&!halted){void run();return}}
    plan();
   }
  }
  const wake=()=>{if(closed)return;if(running)wakeAgain=true;else void run()};
  return {snapshot,start:()=>{if(!closed&&!started){started=true;void run()}},wake,
   async inspect(){const epoch=generation;try{const value=await options.request('/api/subscriptions/auto-status',{});if(epoch!==generation||closed)return;if(!Array.isArray(value?.sources))throw Error('订阅检查状态暂不可用。');lastState=value;emit()}catch(cause){if(epoch===generation&&!closed){error=cause?.message||'订阅状态暂不可用。';emit()}}},
   setEnabled(value){const next=Boolean(value);if(next===enabled)return;enabled=next;halted=false;if(!next)abort();else wake();emit()},
   setVisible(value){const next=Boolean(value);if(next===visible)return;visible=next;if(!next)abort();else wake();emit()},
   suspend(){visible=false;abort()},
   close(){closed=true;abort()}
  };
 }
 const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const time=value=>Number.isFinite(Date.parse(value))?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'尚未检查';
 function sourceStatus(source){
  if(!source.active)return '信源已暂停';
  if(['xml_only','xml_import_only'].includes(source.mode))return '文件信源：请导入新RSS文件';
  if(source.mode!=='remote_https'||!source.eligible)return source.skip_reason||'当前接入方式需手动读取';
  if(source.blocked||source.requires_manual_retry)return (source.block_reason||'来源拒绝请求：已停止自动检查')+'；覆盖未知';
  if(source.inflight||source.in_flight)return '另一个检查正在进行';
  if(source.status==='failed'||source.failure_count>0)return '上次读取未完成，覆盖未知；稍后再查';
  return source.last_checked_at?'上次已检查':'等待首次检查（历史内容先入库）';
 }
 function autocheckHtml(state){
  const sources=state.lastState?.sources||[],current=sources.find(row=>row.source_id===state.checking);
  const title=!state.enabled?'RSS自动检查已暂停':!state.visible?'页面在后台，RSS检查已暂停':state.halted?'RSS检查连接待恢复':state.running?(current?'正在检查：'+current.name:'正在查看RSS更新…'):'RSS自动检查已开启';
  const summary=state.lastSummary;
  const blocked=sources.filter(source=>source.active&&(source.blocked||source.requires_manual_retry)).length;
  const result=summary?(summary.failed||summary.new_publications===null?'本轮部分检查未完成，新增与覆盖未知。':summary.from_this_page?'本次新增更新 '+summary.new_publications+' 条；已有更新继续保留。':blocked?blocked+'个信源已停止自动检查，覆盖未知；已保存更新继续保留。':'当前没有到期的信源；已保存更新继续保留。'):'';
  return `<div class="subscription-autocheck-line"><div><b>${escape(title)}</b><p>页面可见时每5分钟检查；首次导入、旧文补录和修订不重复推送。</p></div><button type="button" data-subscription-auto-toggle aria-pressed="${state.enabled}">${state.enabled?'暂停自动检查':'开启自动检查'}</button></div><p class="subscription-autocheck-result" role="status">${escape(result)}${state.lastRunAt?' 最近查看 '+escape(time(state.lastRunAt))+'。':''}${state.error?' '+escape(state.error):''}</p>${sources.length?`<details class="subscription-autocheck-details"><summary>信源检查状态 · ${sources.length}个</summary><div>${sources.map(source=>`<div class="subscription-autocheck-source"><span><b>${escape(source.name)}</b><small>${escape(sourceStatus(source))} · 上次 ${escape(time(source.last_checked_at))}</small></span>${source.active&&(source.blocked||source.requires_manual_retry)&&source.mode==='remote_https'?`<button type="button" data-subscription-auto-retry="${escape(source.source_id)}">手动重试</button>`:''}</div>`).join('')}</div></details>`:''}`;
 }
 if(typeof module!=='undefined'&&module.exports)module.exports={createSubscriptionAutoChecker,autocheckHtml,sourceStatus,INTERVAL_MS};
 if(typeof document==='undefined'||typeof window==='undefined')return;
 const STORAGE_KEY='narrative-rss-autocheck:v1';
 let persisted=true;try{persisted=localStorage.getItem(STORAGE_KEY)!=='paused'}catch{}
 let pendingProjection=null,projectionSerial=0,viewSerial=0,manualRetry=false;
 const viewKey=()=>page+'|'+(typeof sourceDesk!=='undefined'?sourceDesk.id+'|'+sourceDesk.serial:'');
 const activeElementBusy=()=>{const active=document.activeElement;return Boolean(active?.matches('input,textarea,select,[contenteditable="true"]'))};
 const unsafeToPatch=()=>document.hidden||document.getElementById('dialog')?.open||document.getElementById('subscription-manager')?.open||document.getElementById('workspace-welcome')?.open||activeElementBusy()||Boolean(window.getSelection?.()?.toString());
 async function request(path,args,signal){
  const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Narrative-CSRF':token},body:JSON.stringify(args),signal});
  let value;try{value=await response.json()}catch{const error=Error('RSS检查返回异常，内容覆盖未知。');error.status=response.status;throw error}
  if(!response.ok){const error=Error(value.error||'RSS检查未完成，内容覆盖未知。');error.status=response.status;throw error}return value;
 }
 function patchHome(){
  if(page!=='overview')return;
  const headline=document.getElementById('workspace-home-headline'),updates=document.getElementById('workspace-home-subscription-updates');
  if(headline&&typeof renderHeadlineHero==='function')headline.innerHTML=renderHeadlineHero();
  if(updates&&typeof renderSubscriptionUpdates==='function')updates.innerHTML=renderSubscriptionUpdates();
  // The existing home listener is delegated; retain its narrative route mapping.
  const home=document.getElementById('workspace-home'),selected=typeof selectedHeadline==='function'?selectedHeadline():null,hero=home?.querySelector('.switchable-hero');
  if(hero&&selected?.kind==='narrative'){hero.dataset.workspaceHeroWatch=selected.id;hero.querySelectorAll('.hero-title-link,.hero-actions a.hero-primary').forEach(a=>a.setAttribute('href','#tracking/'+selected.id))}
 }
 function patchSourceList(value){
  if(page!=='subscriptions')return;
  const rail=document.getElementById('subscription-source-rail'),library=document.getElementById('subscription-library');
  if(rail&&typeof subscriptionSourceRail==='function'){
   const filter=rail.querySelector('#subscription-filter'),focused=filter===document.activeElement,scroll=rail.scrollTop;
   if(!focused){rail.innerHTML=subscriptionSourceRail();rail.scrollTop=scroll}
  }
  if(!value||typeof sourceDesk==='undefined'||sourceDesk.loading||sourceDesk.readerLoading||sourceDesk.id!==value.source_id||sourceDesk.serial!==value.serial||sourceDesk.articleSerial!==value.articleSerial)return;
  sourceDesk.value=value.data;
  if(library&&typeof subscriptionLibraryHtml==='function'){
   const old=library.querySelector('.subscription-episodes'),scroll=old?.scrollTop||0,outer=library.scrollTop;
   library.innerHTML=subscriptionLibraryHtml();library.scrollTop=outer;const next=library.querySelector('.subscription-episodes');if(next)next.scrollTop=scroll;
  }
  // The open reader is an immutable selected version. Never replace it here.
 }
 function flushProjection(){
  if(!pendingProjection||unsafeToPatch())return;
  const next=pendingProjection;pendingProjection=null;
  if(next.viewSerial!==viewSerial||next.viewKey!==viewKey())return;
  patchHome();patchSourceList(next.source);renderSubscriptionAutocheckHosts();
 }
 async function project({isCurrent,signal}){
  if(!isCurrent()||document.hidden)return;
  const serial=++projectionSerial,view=viewSerial,key=viewKey(),source=typeof sourceDesk!=='undefined'&&sourceDesk.id?{source_id:sourceDesk.id,serial:sourceDesk.serial,articleSerial:sourceDesk.articleSerial}:null;
  const get=async path=>{const response=await fetch(path,{signal});const value=await response.json();if(!response.ok){const error=Error(value.error||'已保存订阅视图读取失败。');error.status=response.status;throw error}return value};
  const jobs=[get('/api/subscriptions'),request('/api/headlines/list',{},signal),source?request('/api/subscriptions/source',{source_id:source.source_id},signal):Promise.resolve(null)];
  const results=await Promise.allSettled(jobs);
  if(!isCurrent()||document.hidden||serial!==projectionSerial)return;
  const unauthorized=results.find(result=>result.status==='rejected'&&[401,403].includes(result.reason?.status));if(unauthorized)throw unauthorized.reason;
  if(results[0].status!=='fulfilled'||results[1].status!=='fulfilled')throw Error('RSS已检查，但已存更新列表暂未刷新；稍后重新查看。');
  if(results[0].status==='fulfilled'&&Array.isArray(results[0].value.sources))feeds=results[0].value.sources;
  if(results[1].status==='fulfilled'){
   const selected=typeof selectedHeadline==='function'?selectedHeadline():null,next=results[1].value;
   if(typeof headDesk!=='undefined'&&headDesk.key&&selected){const replacement=next.items?.find(item=>item.kind===selected.kind&&item.id===selected.id);if(replacement&&typeof headKey==='function')headDesk.key=headKey(replacement)}
   homeFeed=next;
  }
  pendingProjection={viewSerial:view,viewKey:key,source:source&&results[2].status==='fulfilled'?{...source,data:results[2].value}:null};
  flushProjection();
 }
 const checker=createSubscriptionAutoChecker({enabled:persisted,visible:!document.hidden,request,onProjection:project,onState:()=>renderSubscriptionAutocheckHosts()});
 function renderSubscriptionAutocheckHosts(){
  const wanted=page==='overview'?document.getElementById('workspace-home-subscription-updates'):page==='subscriptions'?(document.getElementById('subscription-source-options')||document.querySelector('.subscription-workspace')):null;
  let host=document.getElementById('subscription-autocheck');
  if(!wanted){host?.remove();return}
  if(!host){host=document.createElement('section');host.id='subscription-autocheck';host.className='subscription-autocheck';host.setAttribute('aria-label','RSS自动更新');wanted.before(host)}
  const open=host.querySelector('details')?.open||false,focus=host.contains(document.activeElement)?document.activeElement?.getAttribute('data-subscription-auto-retry')??'toggle':null;
  host.innerHTML=autocheckHtml(checker.snapshot());if(open&&host.querySelector('details'))host.querySelector('details').open=true;
  if(focus!==null){const button=focus==='toggle'?host.querySelector('[data-subscription-auto-toggle]'):[...host.querySelectorAll('[data-subscription-auto-retry]')].find(b=>b.dataset.subscriptionAutoRetry===focus);button?.focus({preventScroll:true})}
 }
 window.renderSubscriptionAutocheckHosts=renderSubscriptionAutocheckHosts;
 window.subscriptionAutocheck={snapshot:checker.snapshot,wake:checker.wake};
 document.addEventListener('visibilitychange',()=>{checker.setVisible(!document.hidden);if(!document.hidden)flushProjection()});
 window.addEventListener('pagehide',()=>checker.suspend());
 window.addEventListener('pageshow',()=>checker.setVisible(!document.hidden));
 window.addEventListener('hashchange',()=>{viewSerial++;pendingProjection=null;renderSubscriptionAutocheckHosts()});
 window.addEventListener('storage',event=>{if(event.key===STORAGE_KEY)checker.setEnabled(event.newValue!=='paused')});
 window.addEventListener('subscription-sources-changed',()=>checker.wake());
 // An unusually slow initial local refresh must not overwrite a finished check.
 // This event only rereads saved projections; it never contacts an RSS source.
 window.addEventListener('subscription-view-loaded',()=>{if(!document.hidden&&checker.snapshot().lastRunAt)void project({isCurrent:()=>!document.hidden}).catch(()=>{})});
 document.addEventListener('focusout',()=>queueMicrotask(flushProjection));
 document.addEventListener('selectionchange',()=>{if(!window.getSelection?.()?.toString())flushProjection()});
 document.addEventListener('close',()=>flushProjection(),true);
 document.addEventListener('click',async event=>{
  const toggle=event.target.closest('[data-subscription-auto-toggle]');
  if(toggle){const next=!checker.snapshot().enabled;try{localStorage.setItem(STORAGE_KEY,next?'enabled':'paused')}catch{}checker.setEnabled(next);return}
  const retry=event.target.closest('[data-subscription-auto-retry]');if(!retry||manualRetry)return;
  manualRetry=true;retry.disabled=true;
  try{const report=await request('/api/subscriptions/refresh',{source_id:retry.dataset.subscriptionAutoRetry});if(typeof notice==='function')notice(typeof subscriptionReadSummary==='function'?subscriptionReadSummary(report):'本次手动读取已完成。');if(!document.hidden){await checker.inspect();await project({isCurrent:()=>!document.hidden});checker.wake()}}
  catch(error){if(typeof notice==='function')notice(error.message,true)}
  finally{manualRetry=false;if(retry.isConnected)retry.disabled=false}
 });
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',()=>checker.start(),{once:true});else checker.start();
})();
