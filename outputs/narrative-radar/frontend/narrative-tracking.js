'use strict';
// Topic watches are a separate, local research layer. Rendering and scans do not
// call a model or acquire a platform source; formal narrative measures stay separate.
const trackingDesk={items:[],watchlist:[],id:null,symbol:null,view:null,viewSerial:0,loading:false,serial:0,error:null,tab:'overview',listOnly:false,event:null,graphLayer:'sources',draft:null,reviewDraft:null};
// Disclosure preferences are view state only. Keep an explicitly opened task
// visible through local refreshes without writing source or research data.
const trackingDisclosures=new Map();
const trackingArchiveReads=new WeakMap();
const trackingTabs={overview:'概览',evidence:'证据',spread:'传播'};
function trackingDisclosure(v,key,title,html,{open=false,active=false}={}){
  if(!html)return '';
  const identity=String(v?.watch?.id||trackingDesk.id||'list')+'/'+key;
  const expanded=active||trackingDisclosures.get(identity)===true||(!trackingDisclosures.has(identity)&&open);
  return `<details class="tracking-overview-reference tracking-task-disclosure" data-tracking-disclosure="${esc(identity)}" ${expanded?'open':''}><summary>${esc(title)}</summary><div class="tracking-disclosure-content">${html}</div></details>`;
}
document.addEventListener('toggle',event=>{
  const details=event.target;if(!details?.dataset?.trackingDisclosure||details.isConnected===false)return;
  trackingDisclosures.set(details.dataset.trackingDisclosure,details.open===true);
  if(trackingDisclosures.size>100)trackingDisclosures.delete(trackingDisclosures.keys().next().value);
  if(details.open&&details.dataset.trackingDisclosure===trackingDesk.id+'/comparison')void ensureTrackingComparison();
  if(details.open&&details.dataset.trackingDisclosure===trackingDesk.id+'/archive')void ensureTrackingArchive();
  const slot=details.querySelector?.('[data-tracking-lazy]');
  if(page!=='tracking'||!slot)return;
  if(!details.open){slot.replaceChildren();return}
  if(slot.firstElementChild)return;
  const key=slot.dataset.trackingLazy,view=trackingDesk.view;
  if(key!=='network'&&details.dataset.trackingDisclosure!==view?.watch?.id+'/'+key)return;
  slot.innerHTML=trackingLazyHTML(view,key);
  if(key==='aligned'&&typeof bindAlignedDesk==='function')bindAlignedDesk();
  if(key==='network')animateTrackingGraph(slot);
},true);
function trackingLazyHTML(v,key){
  if(key==='network')return renderNarrativeNetwork();
  const research=trackingAlignedResearch(v),watch=trackingWorkspaceETFs(v).find(item=>item.symbol===research?.symbol);
  return research&&typeof renderAlignedDesk==='function'?renderAlignedDesk(research,{watchName:watch?.name}):'';
}
function trackingLazyDisclosure(v,key,title){
  const expanded=trackingDisclosures.get(v.watch.id+'/'+key)===true;
  return trackingDisclosure(v,key,title,`<div class="tracking-lazy-slot" data-tracking-lazy="${key}">${expanded?trackingLazyHTML(v,key):''}</div>`);
}
function trackingCrossNetworkDisclosure(){
  if(typeof renderNarrativeNetwork!=='function')return '';
  return trackingLazyDisclosure({watch:{id:'cross-narrative-network'}},'network','跨叙事图谱 · 德州数据中心');
}
async function animateTrackingGraph(node){
  if(!node||typeof loadNarrativeNetworkMotion!=='function')return;
  const animate=await loadNarrativeNetworkMotion();
  if(animate&&node.isConnected&&!node.closest('[hidden],details:not([open])')){
    animate(node,{opacity:[.68,1],y:[5,0]},{duration:.2,ease:'easeOut'});
  }
}
function trackingSelectGraph(v,layer,control,kind){
  const id=kind==='node'?control.dataset.trackingNode:control.dataset.trackingEdge;
  const state=trackingRelationshipState(v,layer);
  if(!(kind==='node'?state.nodes:state.edges).has(id)) return;
  const before=state.positions.size;
  state.selection={kind,id};
  if(kind==='node') trackingExpandRelationship(state,id);

  const graph=control.closest('[data-tracking-graph]');
  const canvas=graph?.querySelector('[data-tracking-graph-canvas]');
  if(!canvas){render();return}
  const detail=graph.querySelector('[data-tracking-graph-detail]');
  const restoreFocus=control===document.activeElement;
  if(state.positions.size!==before){
    const previous=canvas.firstElementChild;
    canvas.innerHTML=trackingRelationshipCanvas(state);
    const next=canvas.firstElementChild;
    if(typeof loadNarrativeNetworkMotion==='function'){
      loadNarrativeNetworkMotion().then(animate=>{
        if(animate&&next.isConnected) animateNarrativeNetworkExpansion(previous,next,animate,'data-tracking-');
      });
    }
  }
  for(const item of canvas.querySelectorAll('[aria-pressed]')){
    const pressed=(kind==='node'?item.dataset.trackingNode:item.dataset.trackingEdge)===id;
    item.setAttribute('aria-pressed',String(pressed));
  }
  detail.innerHTML=trackingRelationshipInspector(v,state);
  detail.scrollTop=0;
  animateTrackingGraph(detail);
  if(restoreFocus&&!control.isConnected) canvas.querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
  if(kind==='edge'&&detail.getBoundingClientRect().top>window.innerHeight-85) detail.scrollIntoView({block:'nearest'});
}
function trackingRefreshGraph(v,layer,control,focusSelector){
  const graph=control.closest('[data-tracking-graph]');
  if(!graph){render();return}
  const template=document.createElement('template');
  template.innerHTML=renderTrackingRelationshipGraph(v,layer);
  const next=template.content.firstElementChild;
  graph.replaceWith(next);
  next.querySelector(focusSelector)?.focus({preventScroll:true});
  animateTrackingGraph(next.querySelector('[data-tracking-graph-canvas]'));
}
function trackingGraphContext(){
  if(page==='tracking'&&trackingDesk.view) return {desk:trackingDesk,view:trackingDesk.view};
  if(page==='study'&&typeof narrativeStudyDesk!=='undefined'&&narrativeStudyDesk.view?.tracking){
    return {desk:narrativeStudyDesk,view:narrativeStudyDesk.view.tracking};
  }
  return null;
}
document.addEventListener('click',event=>{
  const context=trackingGraphContext();
  if(!context) return;
  const {desk,view}=context,target=event.target;
  const node=target.closest('[data-tracking-node]'),edge=target.closest('[data-tracking-edge]');
  if(node||edge){
    trackingSelectGraph(view,desk.graphLayer,node||edge,node?'node':'edge');
    return;
  }
  const layer=target.closest('[data-tracking-graph-layer]');
  if(layer){
    desk.graphLayer=layer.dataset.trackingGraphLayer;
    trackingRefreshGraph(view,desk.graphLayer,layer,'[data-tracking-graph-layer].active');
    return;
  }
  const reset=target.closest('[data-tracking-graph-reset]');
  if(reset){
    trackingRelationshipViews.get(view)?.delete(desk.graphLayer);
    trackingRefreshGraph(view,desk.graphLayer,reset,'[data-tracking-graph-reset]');
  }
});
document.addEventListener('keydown',event=>{
  if(!['Enter',' '].includes(event.key)) return;
  const context=trackingGraphContext();
  if(!context) return;
  const node=event.target.closest?.('[data-tracking-node]'),edge=event.target.closest?.('[data-tracking-edge]');
  if((!node&&!edge)||(node||edge).tagName==='BUTTON') return;
  event.preventDefault();
  const {desk,view}=context;
  trackingSelectGraph(view,desk.graphLayer,node||edge,node?'node':'edge');
});
const trackingRelationLabels={literal_match_pending_review:'关键词召回 · 主张待核',same_claim:'同一解释',counterargument:'反对解释',related_context:'相关背景',undetermined:'归属未定',user_confirmed_candidate:'随记提取 · 用户确认候选',user_suggested_related_candidate:'用户选择关联 · 主张一致性待核',origin_for_previous_definition:'随记来源 · 观察定义已改变'};
const trackingPlatformLabels={x:'X',xueqiu:'雪球',news:'财经新闻',weibo:'微博',xiaohongshu:'小红书',subscription_rss:'个人RSS',personal_note:'个人随手记'};
const trackingGraphKinds={topic:'观察命题',narrative:'叙事档案',document:'原文',source:'观察到的来源标签',provider:'观察到的来源标签',account:'平台账号',platform_account:'平台账号',body_group:'相同正文组',same_body_group:'相同正文组',identical_body_group:'相同正文组',reference_target:'引用目标',reference:'引用目标',referenced_post:'引用目标',cause:'解释中的原因',effect:'解释中的结果',etf:'用户关注ETF',ETF:'用户关注ETF',claim:'原文中的解释',mechanism:'原文中的解释'};
const trackingEventLabels={source_publication:'原文发表',publication:'原文发表',source_availability:'本项目可得',availability:'本项目可得',personal_note_created:'个人随记保存',create:'建立观察',watch_created:'建立观察',update:'修改观察设定',definition_updated:'修改观察设定',scan:'保存材料扫描',saved_text_scan:'保存材料扫描',review:'片段关系复核',register:'叙事建档',source_observation_review:'来源复核'};
const trackingArray=x=>Array.isArray(x)?x:[];
const trackingTime=x=>Number.isFinite(Date.parse(x))?fmt(x):'未知';
const trackingPublished=d=>d?.published_at?trackingTime(d.published_at):/^\d{4}-\d{2}-\d{2}$/.test(d?.published_date||'')?d.published_date+'（时分未知）':'未知';
// The repaired candidate sample is kept outside scans and outside daily metrics.
const trackingAILabor={watchId:'topic-1e09ffafc0fe4b71b98fda9b',view:null,loading:false,error:null,serial:0,readerSerial:0,filter:'related',date:'',job:null,starting:false,pollSerial:0};
const trackingAILaborMembership={target_discussion:'目标叙事讨论 · 分子T / 分母N',adjacent_only:'相邻讨论 · 仅分母N',NONE:'领域外 · 不进入分子分母'};
// Review drafts are local form state, never collection inputs or chat messages.
const trackingDailyReview={serial:0,documentSerial:0,runId:null,view:null,document:null,selected:null,marker:null,scopeSerial:null,loading:false,busy:false,error:null,message:null,drafts:new Map()};
const trackingDailyMembership={...trackingAILaborMembership,unknown:'待定 · 保留缺口，不视为零讨论'};
const trackingDailyStances={support:'认可',reject:'反对',mixed:'混合立场',reported:'仅报道 / 转述',unclear:'立场未明',none:'未表达母叙事立场'};
function trackingAILaborDailyPoints(data=trackingAILabor.view){return data?.watch_id===trackingAILabor.watchId?trackingArray(data.daily?.points).filter(p=>p?.status==='released_valid'&&p.eligible_daily_point===true&&typeof p.measurement_version==='string'&&p.measurement_version&&/^[a-f0-9]{64}$/.test(p.contract_sha256||'')&&/^[a-f0-9]{64}$/.test(p.measurement_contract_sha256||'')&&Number.isFinite(p.value)&&p.value>=0&&p.value<=1&&Number.isFinite(Date.parse(p.observed_at))&&Number.isFinite(Date.parse(p.feature_available_at))&&Date.parse(p.feature_available_at)>=Date.parse(p.observed_at)&&Number.isInteger(p.N)&&p.N>0&&Number.isInteger(p.T)&&p.T>=0&&p.T<=p.N&&Math.abs(p.value-p.T/p.N)<1e-10):[]}
function trackingAILaborScope(id,serial){return page==='tracking'&&trackingDesk.id===id&&trackingDesk.serial===serial&&(!trackingRouteTarget()||trackingRouteTarget()===id)}
function trackingAILaborReady(v){return v?.watch?.id===trackingAILabor.watchId&&trackingAILabor.view?.watch_id===v.watch.id?trackingAILabor.view:null}
function trackingAILaborCount(value){return Number.isInteger(value)&&value>=0?String(value):'待核'}
function trackingAILaborJobLabel(value){return ({running:'采集中 · 等待本机回执',needs_review:'上次采集服务已退出 · 状态需核对',completed_capture_review_pending:'采集完成 · 正文与标签待复核',timing_not_in_window:'不在采集窗口 · 0次外部请求',blocked_persistent_refusal_hold:'来源处于暂停状态 · 未继续请求',interrupted_partial_preserved:'已中断 · 候选与失败记录保留',unexpected_error_partial_preserved:'采集异常 · 已保留部分记录',failed:'任务失败 · 请核对本机回执',completed:'任务已结束'})[value]||'状态待核'}
function trackingAILaborLocalJob(job){return job?.status==='running'&&job.recovery_state==='coordinator_not_in_current_process_check_preserved_run_before_retry'?{...job,original_status:job.status,status:'needs_review'}:job}
async function trackingLoadAILabor(id,scopeSerial){
  if(id!==trackingAILabor.watchId)return;
  const serial=++trackingAILabor.serial;trackingAILabor.loading=true;trackingAILabor.error=null;
  try{
    const result=await api('/api/tracking/ai-labor/view',{id});
    if(serial!==trackingAILabor.serial||!trackingAILaborScope(id,scopeSerial))return;
    if(result?.watch_id!==id)throw Error('基线返回的叙事身份不匹配，请刷新本机记录。');
    trackingAILabor.view=result;if(!trackingAILabor.date)trackingAILabor.date=result.daily?.today||'';
    if(result.daily?.active_job?.status==='running'){
      const active=result.daily.active_job;
      if(active.watch_id!==id||typeof active.id!=='string')throw Error('日级任务身份不匹配。');
      trackingAILabor.job=trackingAILaborLocalJob(active);if(trackingAILabor.job.status==='running')trackingPollAILabor(trackingAILabor.job,id,scopeSerial);
    }
    if(typeof loadAILaborDirection==='function')await loadAILaborDirection(id,scopeSerial);
  }catch(error){if(serial===trackingAILabor.serial&&trackingAILaborScope(id,scopeSerial))trackingAILabor.error=error.message}
  finally{if(serial===trackingAILabor.serial){trackingAILabor.loading=false;if(trackingAILaborScope(id,scopeSerial))render()}}
}

function trackingAILaborOverview(v){
  if(v?.watch?.id!==trackingAILabor.watchId)return '';
  const data=trackingAILaborReady(v);
  if(!data)return `<section class="surface tracking-baseline"><h2>AI替代工作 · 修订基线</h2><p class="small" role="status">${esc(trackingAILabor.error||'正在读取已保存基线与覆盖记录…')}</p></section>`;
  const b=data.baseline||{},c=data.coverage||{},n=c.denominator??b.domain_eligible_N,t=c.numerator??b.target_discussion_T,percent=Number.isFinite(b.display_percent)?b.display_percent.toFixed(1)+'%':'待核';
  return `<section class="surface tracking-baseline"><div class="section-title"><div><h2>基线样本</h2><p class="small muted">事后补采样本</p></div><button data-tracking-baseline-evidence>查看样本原文 →</button></div><div class="tracking-baseline-share"><b>${esc(percent)}</b><div><strong>${trackingAILaborCount(t)} / ${trackingAILaborCount(n)} 篇</strong><span>样本讨论占比</span></div></div>${data.definition_scope?.current_matches===false?'<p class="small muted">此处显示上一版观察的样本。</p>':''}</section>${trackingAILaborDaily(data)}`;
}
function trackingAILaborDaily(data){
  const daily=data.daily||{},job=trackingAILabor.job,active=job?.status==='running'||trackingAILabor.starting,blocked=daily.collection_blocked_by_definition===true,runs=trackingArray(daily.runs),result=job?.result,jobStatus=job?.status==='needs_review'?'needs_review':result?.status||job?.status;
  const points=trackingAILaborDailyPoints(data);
  return `<section class="surface tracking-baseline-daily"><div class="section-title"><div><h2>日级采集与复核</h2><p class="small muted">已发布 ${trackingAILaborCount(daily.point_count)} 个日级观察</p></div><span class="chip grey">仅手动运行</span></div><div class="tracking-baseline-daily-controls"><label>观察日期（北京时间）<input type="date" id="tracking-ai-labor-date" value="${esc(trackingAILabor.date||daily.today||'')}" ${active?'disabled':''}></label><button class="primary" data-tracking-ai-labor-start ${active||blocked?'disabled':''}>${active?'正在保留采集回执…':blocked?'观察定义已改变，先复核':'手动采集日级快照'}</button><button data-tracking-ai-labor-refresh>刷新本机回执</button></div><p class="small muted">采集时间为北京时间 21:00–21:30。窗口外不占当天采集名额。</p>${job?`<div class="notice ${job.status==='failed'?'warm':''}" role="status"><b>${esc(trackingAILaborJobLabel(jobStatus))}</b><p class="small">观察日期 ${esc(job.target_date||'未知')}${result?' · 本次外部请求 '+trackingAILaborCount(result.new_network_requests??result.counts?.requests??result.request_count):''}${result?.same_day_receipt_reused?' · 已复用当天回执，未重新请求':''}</p>${jobStatus==='needs_review'?'<p class="small">已保留原件，未自动重采。请点击“刷新本机回执”核对已保存记录；原任务状态仍保留为进行中，尚不能认定已完成或失败。</p>':''}${jobStatus==='timing_not_in_window'?'<p class="small">未开始外部采集；请在所选日期的北京时间21:00–21:30手动运行。</p>':''}${job.error?`<p class="small">${esc(typeof job.error==='string'?job.error:job.error.message||'请刷新后核对本机回执。')}</p>`:''}</div>`:''}${trackingAILabor.error?`<p class="small notice warm" role="status">${esc(trackingAILabor.error)}</p>`:''}<details class="tracking-baseline-history" ${runs.some(trackingDailyCanReview)?'open':''}><summary>采集与复核记录 · ${runs.length}</summary>${runs.length?runs.slice(0,366).map(r=>trackingDailyRunHTML(r,points)).join(''):'<p class="small muted">尚无采集记录。</p>'}</details></section>`;
}
function trackingDailyCanReview(run){return typeof run?.run_id==='string'&&run.status!=='timing_not_in_window'&&run.status!=='running'&&run.daily_slot_reserved!==false}
function trackingDailyIsDiagnostic(value){return value?.timing?.attempt_class==='diagnostic'}
function trackingDailyReviewTitle(view){return trackingDailyIsDiagnostic(view)?'诊断采集 · 不进入日级曲线 · 复核与指标计算':'日级采集 · 复核与指标计算'}
function trackingDailyRunHTML(run,points){const point=points.find(p=>p.run_id===run.run_id),review=run.review,historical=review?.released===true&&!point;return `<article>${trackingDailyIsDiagnostic(run)?'<span class="chip grey">诊断采集 · 不进入日级曲线</span> ':''}<b>${esc(run.target_date||run.timing?.target_date||'观察日期待核')} · ${esc(point?'已发布有效日级点':historical?'历史已发布 · 当前观察定义不适用':trackingAILaborJobLabel(run.status))}</b><p class="small muted">开始 ${trackingTime(run.started_at)} · 结束 ${trackingTime(run.completed_at)}<br>请求 ${trackingAILaborCount(run.request_count??run.counts?.requests)} · 返回行 ${trackingAILaborCount(run.counts?.all_returned_rows)} · 保存文字 ${trackingAILaborCount(run.counts?.body_captured)}${point?' · 指标可得 '+trackingTime(point.feature_available_at):historical?' · 原发布与引用保留，不进入当前定义曲线':run.eligible_daily_point===false?' · 未成为有效日级点':''}${review?`<br>已保存复核 ${trackingAILaborCount(review.reviewed)} / ${trackingAILaborCount(review.total)} · 尚未齐备 ${trackingAILaborCount(review.unknown)}`:''}</p>${trackingDailyCanReview(run)?`<button data-tracking-daily-review="${esc(run.run_id)}">${point?'查看已发布复核与原文':historical?'查看历史复核与原文':'复核与计算'}</button>`:''}</article>`}
function trackingDailyDraftKey(runId,documentId){return trackingAILabor.watchId+'/'+runId+'/'+documentId}
function trackingDailyReviewCurrent(){return trackingAILaborScope(trackingAILabor.watchId,trackingDailyReview.scopeSerial)&&$('dialog')?.open&&trackingDailyReview.marker&&$('tracking-daily-review')===trackingDailyReview.marker}
function trackingDailyQuoteMatches(body,text){if(!text)return [];const chars=Array.from(body||''),needle=Array.from(text),found=[];for(let start=0;start<=chars.length-needle.length;start++){if(chars.slice(start,start+needle.length).join('')===text)found.push({start,end:start+needle.length})}return found}
function trackingDailySafeSource(url){return typeof url==='string'&&/^https?:\/\/[^\s]+$/i.test(url)?link(url,'来源页面'):''}
function trackingDailyBodyLabel(value){return ({captured:'已保存文字',captured_text_completeness_unverified:'文字已保存，整篇完整性待核',captured_saved_text_verified:'已校验保存文字',missing:'正文缺失',failed:'正文取得失败',body_fetch_failed:'正文取得失败',unsupported_article_url:'此来源正文地址尚不支持',not_attempted_route_unsupported:'当前固定清单未支持该正文地址',redirect_unfollowed:'重定向正文未取得',blocked:'来源暂停，正文未取得',not_attempted:'尚未取得正文'})[value]||'文字状态待核'}
function trackingDailyReviewFingerprint(review){if(!review)return 'null';return JSON.stringify(Object.fromEntries(['membership','author_stance','reason','speaker','condition','horizon','full_text_read','quotes'].map(key=>[key,review[key]??null])))}
function trackingDailyGetDraft(document,review){const key=trackingDailyDraftKey(trackingDailyReview.runId,document.document_id||document.id),existing=trackingDailyReview.drafts.get(key),revision=trackingDailyReview.view?.revision,fingerprint=trackingDailyReviewFingerprint(review);if(existing?.dirty&&existing.bodyHash===document.body_hash&&!trackingDailyReview.view?.released){if(existing.serverFingerprint===fingerprint){existing.baseRevision=revision;existing.conflict=false}else existing.conflict=true;return existing}const value=review||{},draft={membership:value.membership||'unknown',author_stance:value.author_stance||'unclear',reason:value.reason||'',speaker:value.speaker||'',condition:value.condition||'',horizon:value.horizon||'',full_text_read:value.full_text_read===true,quotes:trackingArray(value.quotes).map(q=>({...q})),quoteText:'',quoteOccurrence:'',bodyHash:document.body_hash,version:0,dirty:false,baseRevision:revision,serverFingerprint:fingerprint,conflict:false};trackingDailyReview.drafts.set(key,draft);return draft}
function trackingDailyDraft(){const d=trackingDailyReview.document;return d?trackingDailyReview.drafts.get(trackingDailyDraftKey(trackingDailyReview.runId,d.document_id||d.id)):null}
function trackingDailyUnsaved(runId=trackingDailyReview.runId){const prefix=trackingAILabor.watchId+'/'+runId+'/';return [...trackingDailyReview.drafts.entries()].some(([key,draft])=>key.startsWith(prefix)&&draft.dirty)}
function trackingDailyCanRelease(view=trackingDailyReview.view){return view?.can_release===true&&view.released!==true&&Number.isInteger(view.calculation?.N)&&view.calculation.N>0&&Number.isFinite(view.calculation.value)&&trackingArray(view.gates).length>0&&view.gates.every(g=>g.passed===true)&&!trackingDailyUnsaved(view.run_id)}
function trackingDailyProvenanceHTML(view){const counts=view.review_provenance?.reviewer_kind_counts||{},codex=Number(counts.codex_saved_text_review)||0,user=Number(counts.local_user)||0;return codex?`<p class="small notice">复核来源：Codex 已存文字复核 ${trackingAILaborCount(codex)} 篇${user?'；用户复核 '+trackingAILaborCount(user)+' 篇':''}。保留原文和判断依据，尚非独立人工核验。</p>`:''}
function trackingDailyCalculationHTML(view){const c=view.calculation||{},valid=Number.isFinite(c.value)&&Number.isInteger(c.N)&&c.N>0&&Number.isInteger(c.T)&&c.T>=0&&c.T<=c.N,percent=valid?(100*c.value).toFixed(1)+'%':'待复核';return `<section class="tracking-daily-calculation">${trackingDailyProvenanceHTML(view)}<div class="tracking-baseline-share"><b>${esc(percent)}</b><div><strong>${valid?trackingAILaborCount(c.T)+' / '+trackingAILaborCount(c.N):''}</strong><span>${view.released?'已发布日级样本讨论占比':'样本讨论占比 · 待发布'}</span></div></div>${view.released?`<div class="notice">已发布，复核与采集原件只读。指标可得 ${trackingTime(view.point?.feature_available_at||view.release?.feature_available_at)}；没有回填到新闻发表或采集时间。</div>`:`<div class="actions"><button class="primary" type="button" data-tracking-daily-release ${trackingDailyReview.busy||!trackingDailyCanRelease(view)?'disabled':''}>发布有效日级点</button><span class="small muted">${trackingDailyUnsaved(view.run_id)?'有未保存草稿；请先保存，再发布。':'全部资格通过后方可发布；保存复核不会自动发布。'}</span></div>`}</section>`}
function trackingDailyDocumentFormHTML(view){const d=trackingDailyReview.document;if(trackingDailyReview.loading)return '<div class="empty" role="status">正在校验已保存正文与时间…</div>';if(!d)return '<div class="empty">选择一篇材料，阅读并标注；缺失材料也保留在列表中。</div>';const draft=trackingDailyDraft(),readOnly=view.released===true,body=typeof d.body==='string'?d.body:'',matches=trackingDailyQuoteMatches(body,draft.quoteText),id=d.document_id||d.id;return `<article class="tracking-daily-selected"><h3>${esc(d.title||id)}</h3><p class="small muted">记录 ${esc(id)} · ${esc(trackingDailyBodyLabel(d.body_status))}<br>发表 ${trackingPublished(d)} · 编辑 ${d.edited_at?trackingTime(d.edited_at):'未知'}<br>采集 ${trackingTime(d.captured_at)} · 原文可得 ${trackingTime(d.available_at)}<br>${trackingDailySafeSource(d.source_url||d.url)}</p><h4>全部已保存文字</h4><div class="original" id="tracking-daily-body">${esc(body||'正文缺失，无法据此判定没有讨论；请保留待定与失败原因。')}</div><p class="small muted">仅复核已保存文字，图片忽略；不认证外部事实或整篇完整性。文字校验 ${esc(d.body_hash||'未知')}。</p><form id="tracking-daily-review-form"><fieldset ${readOnly?'disabled':''}><legend>这篇材料的复核</legend><div class="tracking-daily-form-grid"><label>叙事归属<select id="tracking-daily-membership">${Object.entries(trackingDailyMembership).map(([k,label])=>`<option value="${k}" ${draft.membership===k?'selected':''}>${esc(label)}</option>`).join('')}</select></label><label>作者对母叙事的立场<select id="tracking-daily-stance">${Object.entries(trackingDailyStances).map(([k,label])=>`<option value="${k}" ${draft.author_stance===k?'selected':''}>${esc(label)}</option>`).join('')}</select></label></div><label>判断理由<textarea id="tracking-daily-reason" maxlength="4000" required>${esc(draft.reason)}</textarea></label><div class="tracking-daily-form-grid"><label>说话人／被引述者<input id="tracking-daily-speaker" maxlength="1000" value="${esc(draft.speaker)}" placeholder="未明确可留空"></label><label>适用条件<input id="tracking-daily-condition" maxlength="2000" value="${esc(draft.condition)}" placeholder="未明确可留空"></label></div><label>期限／时态<input id="tracking-daily-horizon" maxlength="1000" value="${esc(draft.horizon)}" placeholder="未明确可留空；预测与已发生分别注明"></label><label class="tracking-daily-checkbox"><input type="checkbox" id="tracking-daily-full-read" ${draft.full_text_read?'checked':''} ${!body?'disabled':''}>我已读完全部已保存文字，再作此判断</label><h4>可定位原文引用</h4><div class="tracking-daily-quotes">${draft.quotes.map((q,i)=>`<blockquote>${esc(q.text)}<small>Unicode位置 ${esc(q.start)}—${esc(q.end)}</small>${!readOnly?`<button type="button" data-tracking-daily-quote-remove="${i}">移除此处引用</button>`:''}</blockquote>`).join('')||'<p class="small muted">尚未保留引用。请复制正文中的原句；领域外判断也应留一处依据。</p>'}</div>${!readOnly?`<label>粘贴正文原句（保留原标点）<textarea id="tracking-daily-quote-text" maxlength="12000" ${!body?'disabled':''}>${esc(draft.quoteText)}</textarea></label><div id="tracking-daily-quote-matches">${trackingDailyQuoteMatchesHTML(matches,draft,!!body)}</div><button type="button" data-tracking-daily-quote-add ${!body?'disabled':''}>保留这处引用</button><div class="actions"><button class="primary" type="submit" ${trackingDailyReview.busy||draft.conflict?'disabled':''}>${trackingDailyReview.busy?'正在保存复核…':'保存这一篇复核'}</button><span class="small muted">${draft.dirty?'草稿尚未保存':'本机复核，不是独立人工金标准'}。保存仅修改复核层，不改变原始采集。</span></div>`:''}</fieldset></form></article>`}
function trackingDailyQuoteMatchesHTML(matches,draft,hasBody){if(!hasBody)return '<p class="small muted">缺正文，无法添加原文引用。</p>';if(!draft.quoteText)return '<p class="small muted">按Unicode字符定位，包含表情也能核对；不会自动改写引句。</p>';if(!matches.length)return '<p class="small notice warm">未在已保存正文中找到完全相同的文字。请重新复制，不能创建不存在的引句。</p>';return matches.length===1?`<p class="small">唯一匹配：位置 ${matches[0].start}—${matches[0].end}</p>`:`<label>同句出现${matches.length}次，请明确选择位置<select id="tracking-daily-quote-occurrence"><option value="">请选择引用位置</option>${matches.map(m=>`<option value="${m.start}" ${String(m.start)===draft.quoteOccurrence?'selected':''}>${m.start}—${m.end}</option>`).join('')}</select></label>`}
function trackingDailyReviewHTML(view){const documents=trackingArray(view.documents);return `<div id="tracking-daily-review">${trackingDailyIsDiagnostic(view)?'<div class="notice warm" role="status"><b>诊断采集 · 不进入日级曲线</b><p class="small">可查看原文和保存复核。</p></div>':''}<p class="small muted">观察日期 ${esc(view.target_date||'待核')} · 复核版本 ${esc(view.revision??'待核')}</p>${trackingDailyCalculationHTML(view)}${trackingDailyReview.error?`<p class="notice warm" role="alert">${esc(trackingDailyReview.error)}</p>`:''}<p class="small" id="tracking-daily-review-message" role="status">${esc(trackingDailyReview.message||'保存复核与发布指标分别执行，均不触发采集或模型调用。')}</p><div class="tracking-daily-review-layout"><nav class="tracking-daily-document-list" aria-label="本轮全部候选材料"><b>全部候选 ${documents.length} 篇</b>${documents.map(d=>{const id=d.document_id||d.id,review=view.reviews?.[id],draft=trackingDailyReview.drafts.get(trackingDailyDraftKey(view.run_id,id));return `<button type="button" data-tracking-daily-document="${esc(id)}" class="${trackingDailyReview.selected===id?'active':''}" ${trackingDailyReview.busy?'disabled':''}><span>${esc(d.title||id)}</span><small>${esc(trackingDailyMembership[review?.membership||d.membership]||'尚未复核')} · ${esc(trackingDailyBodyLabel(d.body_status))}${draft?.dirty?' · 有草稿':''}</small></button>`}).join('')||'<p class="small muted">没有可复核的候选记录；不能据此生成0%日级点。</p>'}</nav><div class="tracking-daily-review-document">${trackingDailyDocumentFormHTML(view)}</div></div></div>`}
function trackingDailyConflictHTML(){const draft=trackingDailyDraft();if(!draft?.conflict||trackingDailyReview.view?.released)return '';const saved=trackingDailyReview.view?.reviews?.[trackingDailyReview.selected];return `<section class="notice warm tracking-daily-conflict" role="alert"><b>这篇材料的已保存复核已改变，手写草稿仍保留</b><p class="small">草稿基于版本 ${esc(draft.baseRevision)}；当前版本 ${esc(trackingDailyReview.view.revision)}。先对照另一处保存的判断，再决定使用哪个版本；此时不能直接保存或发布。</p><p class="small">当前已保存：${esc(trackingDailyMembership[saved?.membership]||'尚未标注')} · ${esc(trackingDailyStances[saved?.author_stance]||'立场待核')}<br>${esc(saved?.reason||'当前没有保存的逐篇理由')}</p><div class="actions"><button type="button" data-tracking-daily-draft-server>采用已保存版本，放弃此草稿</button><button type="button" data-tracking-daily-draft-rebase>保留手写草稿，按当前版本重新复核</button></div></section>`}
function trackingDailyResolveConflict(keepDraft){if(!trackingDailyReviewCurrent()||trackingDailyReview.busy||trackingDailyReview.view?.released)return;const draft=trackingDailyDraft(),state=trackingDailyReview;if(!draft?.conflict||!state.document)return;const review=state.view.reviews?.[state.selected];if(keepDraft){draft.baseRevision=state.view.revision;draft.serverFingerprint=trackingDailyReviewFingerprint(review);draft.conflict=false;draft.full_text_read=false;draft.dirty=true;draft.version++;state.message='已保留手写草稿，并明确改以当前版本继续复核。请对照已保存判断重新阅读，再勾选已读并保存。'}else{state.drafts.delete(trackingDailyDraftKey(state.runId,state.selected));trackingDailyGetDraft(state.document,review);state.message='已采用当前保存的复核；原先这篇未保存草稿已由你明确放弃。'}trackingDailyShowReview()}
function trackingDailyShowReview(){modal(trackingDailyReviewTitle(trackingDailyReview.view),trackingDailyConflictHTML()+trackingDailyReviewHTML(trackingDailyReview.view));trackingDailyReview.marker=$('tracking-daily-review');trackingDailyBindForm()}
function trackingDailyCheckView(value,runId){if(value?.watch_id!==trackingAILabor.watchId||value.run_id!==runId||!Number.isInteger(value.revision)||!Array.isArray(value.documents))throw Error('返回的日级复核身份或版本不匹配，请重新打开本轮记录。');return value}
async function trackingOpenDailyReview(runId){const data=trackingAILaborReady(trackingDesk.view);if(!data||!trackingArray(data.daily?.runs).some(r=>r.run_id===runId&&trackingDailyCanReview(r)))throw Error('请从已保存的实际采集记录打开复核；窗口拒绝不是采集样本。');const serial=++trackingDailyReview.serial,same=trackingDailyReview.runId===runId;trackingDailyReview.scopeSerial=trackingDesk.serial;trackingDailyReview.runId=runId;trackingDailyReview.documentSerial++;trackingDailyReview.loading=false;trackingDailyReview.document=null;if(!same)trackingDailyReview.selected=null;trackingDailyReview.error=null;trackingDailyReview.message=null;trackingDailyReview.busy=false;modal('日级采集 · 复核与指标计算','<div id="tracking-daily-review" role="status">正在读取本轮原始候选、缺失和复核记录…</div>');trackingDailyReview.marker=$('tracking-daily-review');try{const result=await api('/api/tracking/ai-labor/daily/review/view',{id:trackingAILabor.watchId,run_id:runId});if(serial!==trackingDailyReview.serial||!trackingDailyReviewCurrent())return;trackingDailyReview.view=trackingDailyCheckView(result,runId);trackingDailyShowReview();if(trackingDailyReview.selected&&result.documents.some(d=>(d.document_id||d.id)===trackingDailyReview.selected))await trackingSelectDailyDocument(trackingDailyReview.selected)}catch(error){if(serial===trackingDailyReview.serial&&trackingDailyReviewCurrent()){trackingDailyReview.error=error.message;modal('日级复核暂不可用',`<div id="tracking-daily-review" class="notice warm" role="alert">${esc(error.message)}</div>`);trackingDailyReview.marker=$('tracking-daily-review')}}}
async function trackingSelectDailyDocument(documentId){const state=trackingDailyReview;if(!trackingDailyReviewCurrent()||state.busy||!state.view?.documents.some(d=>(d.document_id||d.id)===documentId))return;const serial=++state.documentSerial,runId=state.runId,openSerial=state.serial;state.selected=documentId;state.document=null;state.loading=true;state.error=null;state.message=null;trackingDailyShowReview();const marker=state.marker,current=()=>serial===state.documentSerial&&openSerial===state.serial&&runId===state.runId&&state.selected===documentId&&state.marker===marker&&trackingDailyReviewCurrent();try{const result=await api('/api/tracking/ai-labor/daily/review/document',{id:trackingAILabor.watchId,run_id:runId,document_id:documentId});if(!current())return;if(result?.watch_id!==trackingAILabor.watchId||result.run_id!==runId||(result.document?.document_id||result.document?.id)!==documentId||result.revision!==state.view.revision)throw Error('返回的原文身份或复核版本已改变，请关闭后重新打开本轮复核；草稿保留。');state.document=result.document;trackingDailyGetDraft(result.document,result.review);state.loading=false;trackingDailyShowReview()}catch(error){if(current()){state.loading=false;state.error=error.message;trackingDailyShowReview()}}}
function trackingDailyReadDraft(){const draft=trackingDailyDraft();if(!draft||!$('tracking-daily-review-form'))return;const fields=[['membership','tracking-daily-membership'],['author_stance','tracking-daily-stance'],['reason','tracking-daily-reason'],['speaker','tracking-daily-speaker'],['condition','tracking-daily-condition'],['horizon','tracking-daily-horizon'],['quoteText','tracking-daily-quote-text'],['quoteOccurrence','tracking-daily-quote-occurrence']];let changed=false;for(const [key,id] of fields){const el=$(id);if(el&&draft[key]!==el.value){draft[key]=el.value;changed=true}}const read=$('tracking-daily-full-read');if(read&&draft.full_text_read!==read.checked){draft.full_text_read=read.checked;changed=true}if(changed){draft.version++;draft.dirty=true}return draft}
function trackingDailyBindForm(){const form=$('tracking-daily-review-form');if(!form||trackingDailyReview.view?.released)return;form.oninput=e=>{trackingDailyReadDraft();if(e.target?.id==='tracking-daily-quote-text'){const draft=trackingDailyDraft(),slot=$('tracking-daily-quote-matches');draft.quoteOccurrence='';if(slot)slot.innerHTML=trackingDailyQuoteMatchesHTML(trackingDailyQuoteMatches(trackingDailyReview.document?.body,draft.quoteText),draft,!!trackingDailyReview.document?.body)}};form.onchange=()=>trackingDailyReadDraft();form.onsubmit=guarded(async e=>{e.preventDefault();await trackingSaveDailyReview()})}
function trackingDailyAddQuote(){if(!trackingDailyReviewCurrent()||trackingDailyReview.view?.released||trackingDailyReview.busy)return;const draft=trackingDailyReadDraft(),body=trackingDailyReview.document?.body;if(!draft||!body)throw Error('正文缺失，无法添加原文引用。');const matches=trackingDailyQuoteMatches(body,draft.quoteText),selected=matches.length===1?matches[0]:matches.find(x=>String(x.start)===draft.quoteOccurrence);if(!selected)throw Error(matches.length?'同句出现多次，请明确选择引用位置。':'引句不在已保存正文中，请复制完全相同的原文。');if(!draft.quotes.some(q=>q.start===selected.start&&q.end===selected.end&&q.body_hash===draft.bodyHash))draft.quotes.push({...selected,text:draft.quoteText,body_hash:draft.bodyHash});draft.quoteText='';draft.quoteOccurrence='';draft.version++;draft.dirty=true;trackingDailyShowReview()}
function trackingDailyRemoveQuote(index){const draft=trackingDailyReadDraft();if(!trackingDailyReviewCurrent()||trackingDailyReview.view?.released||trackingDailyReview.busy||!draft||!Number.isInteger(index)||index<0||index>=draft.quotes.length)return;draft.quotes.splice(index,1);draft.version++;draft.dirty=true;trackingDailyShowReview()}
async function trackingSaveDailyReview(){const state=trackingDailyReview;if(!trackingDailyReviewCurrent()||state.busy||state.view?.released)return;const draft=trackingDailyReadDraft(),documentId=state.selected,runId=state.runId,serial=state.serial;if(!draft||!state.document)return;if(draft.conflict||draft.baseRevision!==state.view.revision){state.error='这篇材料的复核版本已变化，请先处理草稿冲突，再保存。';trackingDailyShowReview();return}const version=draft.version,review={membership:draft.membership,author_stance:draft.author_stance,reason:draft.reason.trim(),speaker:draft.speaker.trim(),condition:draft.condition.trim(),horizon:draft.horizon.trim(),full_text_read:draft.full_text_read,quotes:draft.quotes.map(q=>({...q}))},revision=state.view.revision;state.busy=true;state.error=null;state.message='正在保留复核版本；原始采集不变…';trackingDailyShowReview();try{const result=trackingDailyCheckView(await api('/api/tracking/ai-labor/daily/review/save',{id:trackingAILabor.watchId,run_id:runId,document_id:documentId,expected_revision:revision,review}),runId);if(serial!==state.serial||runId!==state.runId||!trackingDailyReviewCurrent())return;state.view=result;draft.baseRevision=result.revision;draft.serverFingerprint=trackingDailyReviewFingerprint(result.reviews?.[documentId]);draft.conflict=false;if(draft.version===version)draft.dirty=false;state.message=draft.dirty?'已保存提交的版本；后续手写修改仍为草稿，请再保存。':'这一篇已保存。检查剩余材料与缺口，全部满足后再发布有效日级点。';if(typeof loadAILaborDirection==='function')await loadAILaborDirection(trackingAILabor.watchId,state.scopeSerial)}catch(error){if(serial===state.serial&&runId===state.runId&&trackingDailyReviewCurrent())state.error=error.message}finally{if(serial===state.serial&&runId===state.runId){state.busy=false;if(trackingDailyReviewCurrent())trackingDailyShowReview()}}}
async function trackingReleaseDailyReview(){const state=trackingDailyReview;if(!trackingDailyReviewCurrent()||state.busy||!trackingDailyCanRelease())return;const serial=state.serial,runId=state.runId,revision=state.view.revision,scopeSerial=state.scopeSerial;state.busy=true;state.error=null;state.message='正在核验全部资格并发布…';trackingDailyShowReview();try{const result=trackingDailyCheckView(await api('/api/tracking/ai-labor/daily/review/release',{id:trackingAILabor.watchId,run_id:runId,expected_revision:revision}),runId);if(serial!==state.serial||runId!==state.runId||!trackingDailyReviewCurrent())return;if(result.released!==true)throw Error('本轮未发布为有效点，请核对资格与缺失记录。');state.view=result;state.message='有效日级点已发布，原始采集与复核版本保留；图表按本次发布的实际可得时间显示。';await trackingLoadAILabor(trackingAILabor.watchId,scopeSerial)}catch(error){if(serial===state.serial&&runId===state.runId&&trackingDailyReviewCurrent())state.error=error.message}finally{if(serial===state.serial&&runId===state.runId){state.busy=false;if(trackingDailyReviewCurrent())trackingDailyShowReview()}}}
function trackingAILaborEvidenceCard(d){return `<article><div class="tracking-evidence-meta"><span>${esc(d.review_key||'记录')}</span><span>${esc(trackingAILaborMembership[d.membership]||'归属待核')}</span>${d.repaired?'<span>本轮补齐正文</span>':''}</div><h3><button data-tracking-baseline-doc="${esc(d.id)}">${esc(d.title||'已保存原文')}</button></h3><p class="small muted">${esc(d.source_name||'来源待核')} · 发表 ${trackingPublished(d)}<br>保存文字 ${trackingTime(d.captured_at)} · 本项目可得 ${trackingTime(d.available_at)}</p>${trackingArray(d.quotes).slice(0,1).map(q=>`<blockquote>${esc(q.text)}<small>原文位置 ${esc(q.start??'未知')}—${esc(q.end??'未知')}</small></blockquote>`).join('')}<p class="small">${esc(d.reason||'判断依据见完整复核记录。')}</p>${d.url?`<div class="actions">${link(d.url,'来源页面')}</div>`:''}</article>`}
function trackingAILaborEvidence(v){
  const data=trackingAILaborReady(v);if(!data)return '';
  const all=trackingArray(data.documents),excluded=all.filter(d=>d.membership==='NONE'),related=all.filter(d=>d.membership!=='NONE');
  const filters=[['related','相关材料'],['target_discussion','分子T'],['denominator','分母N'],['adjacent_only','相邻讨论']];
  const filter=filters.some(([key])=>key===trackingAILabor.filter)?trackingAILabor.filter:'related';
  const matches=(d,key)=>key==='related'||(key==='denominator'?d.domain_eligible===true:d.membership===key);
  const rows=related.filter(d=>matches(d,filter));
  const excludedHTML=excluded.length?`<div class="tracking-baseline-excluded">${trackingDisclosure(v,'baseline-excluded',`排除记录 · ${excluded.length}篇`,`<p class="small muted">这些材料已核为领域外，不进入分子T或分母N。原文、时间和排除理由继续保留，便于以后核对。</p><div class="tracking-baseline-documents" aria-label="领域外排除记录">${excluded.map(trackingAILaborEvidenceCard).join('')}</div>`)}</div>`:'';
  return `<section class="surface tracking-baseline-evidence"><div class="section-title"><div><h2>修订基线 · 原文与逐篇复核</h2><p class="small muted">当前显示${rows.length}/${related.length}篇相关材料 · 已采${all.length}篇${excluded.length?`；${excluded.length}篇领域外材料收在下方“排除记录”`:''}。待定材料仍保留在主列表；图片先忽略，来源标签与整篇完整性仍待独立核对。</p></div></div><div class="tracking-baseline-filters" role="group" aria-label="筛选基线材料">${filters.map(([key,label])=>`<button data-tracking-baseline-filter="${key}" aria-pressed="${filter===key}" class="${filter===key?'active':''}">${label} ${related.filter(d=>matches(d,key)).length}</button>`).join('')}</div><div class="tracking-baseline-documents" aria-label="叙事相关材料">${rows.map(trackingAILaborEvidenceCard).join('')||'<div class="empty">此分类暂无相关材料；待定与排除记录继续保留，不代表市场没有讨论。</div>'}</div>${excludedHTML}</section>`;
}

function trackingAILaborReviewText(value){
  const labels={support:'表述认可',reject:'表述反对',question:'提出疑问',conditional:'附条件认可',unclear:'无法判断',undetermined:'无法判断',unspecified:'原文未明确',none_explicit:'原文未明确',explicit:'原文明确',not_applicable:'不适用',not_expressed:'未表达立场',quote_only_without_author_stance:'仅转述，作者立场未明',no_expressed_position:'未表达立场',discuss_without_position:'讨论但未表明立场',discuss:'讨论，未表明立场',support_of_bounded_rearrangement_proposition_only:'只认可限定范围的任务重新安排',reported:'报道 / 转述',mixed:'混合立场',task_substitution:'具体任务委托 / 替代',job_displacement:'岗位替代',unspecified_job_substitution:'岗位替代，具体机制未明',labor_demand_reduction:'用工需求减少',hiring_reduction:'招聘需求减少',net_employment_loss:'净就业减少',aggregate_net_job_loss:'总体净就业减少',augmentation_or_job_creation:'增强劳动 / 创造岗位',direction_unspecified:'方向未明',assertion:'明确陈述',forecast:'预测',observed_report:'报道的观察',possibility:'可能性'};
  if(value===null||value===undefined||value==='')return '未记录';if(Array.isArray(value))return value.map(trackingAILaborReviewText).join('；')||'未记录';
  if(typeof value==='object'){if('text' in value)return value.text||labels[value.status]||'原文未明确';return Object.values(value).map(trackingAILaborReviewText).join('；')}
  return labels[value]||String(value);
}
function trackingAILaborReviewHTML(review){
  const claims=[],seen=new Set();for(const claim of [...trackingArray(review.claims),...trackingArray(review.subclaims).filter(x=>x&&typeof x==='object')]){const key=claim.claim_id||JSON.stringify([claim.subclaim,claim.expressed_proposition||claim.proposition]);if(seen.has(key))continue;seen.add(key);claims.push(claim)}
  const subclaims=[...new Set(trackingArray(review.subclaims).map(x=>typeof x==='string'?x:x?.subclaim).filter(Boolean))],fields=[['子叙事',subclaims],['作者对母叙事的立场',review.author_stance_parent],['作者立场说明',review.author_position_overview]];
  return `<dl class="tracking-baseline-review-fields">${fields.filter(([,value])=>value!==undefined).map(([label,value])=>`<dt>${label}</dt><dd>${esc(trackingAILaborReviewText(value))}</dd>`).join('')}</dl>${claims.map((claim,i)=>{const rows=[['子叙事',claim.subclaim||claim.subnarrative],['原文表达的命题',claim.expressed_proposition||claim.proposition],['归属的说话人',claim.claim_holder||claim.speaker],['说话人的表述立场',claim.claim_holder_stance],['作者片段立场',claim.author_stance],['适用对象',claim.target],['条件',claim.conditions||claim.condition],['期限',claim.horizon],['表达方式',claim.modality],['复核限制',claim.limitations]];return `<article class="tracking-baseline-claim"><h4>解释 ${i+1}</h4><dl class="tracking-baseline-review-fields">${rows.filter(([,value])=>value!==undefined).map(([label,value])=>`<dt>${label}</dt><dd>${esc(trackingAILaborReviewText(value))}</dd>`).join('')}</dl></article>`}).join('')||'<p class="small muted">这份材料没有另立目标解释；逐篇归属依据见上方理由与原文。</p>'}`;
}
function trackingAILaborDocumentHTML(d){
  const review=d.review||{};
  return `<div id="tracking-baseline-reader"><p class="small muted">${esc(d.source_name||'来源待核')} · ${esc(d.review_key||'')} · ${esc(trackingAILaborMembership[d.membership]||trackingAILaborMembership[review.membership]||'归属待核')}<br>来源发表 ${trackingPublished(d)}${d.publication_precision?'（'+esc(d.publication_precision==='minute'?'精确到分钟，秒未知':d.publication_precision)+'）':''}<br>编辑 ${d.edited_at?trackingTime(d.edited_at):'未知，不能用采集时间代替'} · 采集 ${trackingTime(d.captured_at)} · 本项目可得 ${trackingTime(d.available_at)}<br>${d.url?link(d.url,'来源页面'):''}</p><div class="notice">仅展示已保存并校验的文字，图片忽略；整篇完整性未认证。这里的研究复核不是独立人工金标准，也不认证裁员事实或ETF因果影响。</div><p>${esc(d.reason||review.reason||'逐篇判断未记录')}</p><h3>可定位原文引用</h3>${trackingArray(d.quotes).map(q=>`<blockquote class="tracking-document-quote">${esc(q.text)}<small>原文位置 ${esc(q.start??'未知')}—${esc(q.end??'未知')} · Unicode字符位置</small></blockquote>`).join('')||'<p class="small muted">未记录可定位引用。</p>'}<details><summary>逐篇复核：子叙事、说话人、立场、条件与期限</summary>${trackingAILaborReviewHTML(review)}</details><h3>全部已保存正文</h3><div class="original" id="tracking-baseline-reading-body">${esc(d.body||'正文暂不可得，不能据此判断没有讨论。')}</div><details><summary>正文校验与范围</summary><p class="small muted">校验值 ${esc(d.body_hash||'未知')}<br>冻结命题：AI会替代人类工作。供应商记录ID口径，不代表独立事件、媒体采用或全市场样本。</p></details></div>`;
}
async function trackingOpenAILaborDocument(documentId){
  const id=trackingDesk.id,scopeSerial=trackingDesk.serial,data=trackingAILaborReady(trackingDesk.view);
  if(!data||!trackingArray(data.documents).some(d=>d.id===documentId))throw Error('请先在这份冻结基线中选择原文。');
  const serial=++trackingAILabor.readerSerial;modal('正在读取基线原文','<div id="tracking-baseline-reader-wait" role="status">正在校验已保存正文与引用…</div>');
  const marker=$('tracking-baseline-reader-wait'),isCurrent=()=>serial===trackingAILabor.readerSerial&&trackingAILaborScope(id,scopeSerial)&&$('dialog')?.open&&marker&&$('tracking-baseline-reader-wait')===marker;
  try{const result=await api('/api/tracking/ai-labor/document',{id,document_id:documentId});if(!isCurrent())return;if(result?.watch_id!==id||result.document?.id!==documentId)throw Error('返回的原文身份不匹配，请从基线列表重新打开。');modal(result.document.title||'基线原文',trackingAILaborDocumentHTML(result.document))}
  catch(error){if(isCurrent())modal('基线原文暂不可读',`<p class="notice warm" role="status">${esc(error.message)}</p><p class="small muted">基线与旧原文未被修改，请刷新本机记录后重试。</p>`)}
}
async function trackingPollAILabor(job,id,scopeSerial){
  const pollSerial=++trackingAILabor.pollSerial,jobId=job.id;
  const current=()=>pollSerial===trackingAILabor.pollSerial&&trackingAILaborScope(id,scopeSerial)&&trackingAILabor.job?.id===jobId;
  try{
    while(current()&&trackingAILabor.job.status==='running'){
      await new Promise(resolve=>setTimeout(resolve,1000));if(!current())return;
      const result=await api('/api/tracking/ai-labor/daily/job',{id,job_id:jobId});if(!current())return;
      if(result?.job?.id!==jobId||result.job.watch_id!==id)throw Error('返回的日级任务身份不匹配，请刷新本机回执。');
      trackingAILabor.job=trackingAILaborLocalJob(result.job);render();
    }
    if(current()&&trackingAILabor.job.status!=='needs_review')await trackingLoadAILabor(id,scopeSerial);
  }catch(error){if(current()){trackingAILabor.error='本机任务状态读取失败：'+error.message;render()}}
}
async function trackingStartAILabor(){
  const id=trackingDesk.id,scopeSerial=trackingDesk.serial;if(id!==trackingAILabor.watchId||!trackingAILaborReady(trackingDesk.view)||trackingAILabor.starting||trackingAILabor.job?.status==='running')return;
  if(trackingAILabor.view?.daily?.collection_blocked_by_definition===true)throw Error('当前观察定义已改变，请先复核冻结命题与采集清单。');
  const targetDate=$('tracking-ai-labor-date')?.value||trackingAILabor.date;if(!/^\d{4}-\d{2}-\d{2}$/.test(targetDate))throw Error('请选择日级观察日期。');
  trackingAILabor.date=targetDate;trackingAILabor.starting=true;trackingAILabor.error=null;render();
  try{const result=await api('/api/tracking/ai-labor/daily/start',{id,target_date:targetDate});if(!trackingAILaborScope(id,scopeSerial))return;if(typeof result?.job?.id!=='string'||result.job.watch_id!==id||result.job.target_date!==targetDate)throw Error('日级任务回执身份不匹配，请刷新本机记录。');trackingAILabor.job=trackingAILaborLocalJob(result.job);if(trackingAILabor.job.status==='running')trackingPollAILabor(trackingAILabor.job,id,scopeSerial);else if(trackingAILabor.job.status!=='needs_review')await trackingLoadAILabor(id,scopeSerial)}
  catch(error){if(trackingAILaborScope(id,scopeSerial))trackingAILabor.error=error.message}
  finally{trackingAILabor.starting=false;if(trackingAILaborScope(id,scopeSerial))render()}
}
function trackingTopicReview(v){const all=trackingArray(v.evidence),rows=all.filter(e=>String(e.document_ref||'').startsWith('topic:'));if(!rows.length)return '';const groups=[['same_claim','呈现替代解释（含条件、转述）'],['counterargument','质疑替代 / 裁员归因'],['related_context','相关背景'],['undetermined','询问、反讽或歧义待定']];return `<section class="surface tracking-topic-review"><h2>本轮专题材料，哪些表达了这条叙事</h2><p class="small muted">本轮专题 ${rows.length} 份；加上先前线索，当前观察共 ${all.length} 份。任务替代、岗位取消或调岗、净就业减少分别核对；引用和反讽不能直接判定为作者认同。</p><div class="tracking-stats">${groups.map(([key,label])=>`<div><b>${rows.filter(e=>e.review&&e.relation===key).length}</b><span>${esc(label)}</span></div>`).join('')}</div><p class="small muted">${rows.filter(e=>!e.review).length}份尚未保存关系复核。这里是已采文字的开发分类，不认证裁员事实、作者真实信念、独立采用人数或ETF影响；可在下方逐份核对原文和理由。</p></section>`}
const trackingKind=k=>trackingGraphKinds[k]||'证据节点';
const trackingRelation=k=>trackingRelationLabels[k]||'关系待核';
function trackingPublicationBasis(d){if(d?.source_kind==='personal_discovery_seed_not_market_document')return (trackingQuoteKinds[d.quote_kind]||'个人随记')+'；记录日期不当作原来源发布日期';const basis=d?.publication_basis||d?.time_basis||d?.time_precision;const code=typeof basis==='string'?basis:'';const label=/edit|修改|编辑/i.test(code)?'页面编辑日期字段':/original_page_minute/i.test(code)?'原站页面公布到分钟，秒未知':/day|date_only|日期/i.test(code)?'来源日期字段，精度限日':code?'来源保存的发表时间字段':'发表日期依据尚待核对';return `${label}；历史首发未认证${d?.edited_at?' · 编辑 '+trackingTime(d.edited_at):''}`}
function trackingGraphObject(v,layer){if(layer!=='mechanisms'||!v?.explanation_graph)return v?.graph||{};const base=v.graph||{},explanation=v.explanation_graph;const evidenceIds=new Set(trackingArray(explanation.edges).flatMap(e=>trackingArray(e.evidence_ids)));const nodes=[...trackingArray(explanation.nodes),...trackingArray(base.nodes).filter(n=>['topic','narrative','etf','ETF'].includes(n.kind)||n.kind==='document'&&evidenceIds.has(n.evidence_id))];const ids=new Set(nodes.map(n=>n.id));const edges=[...trackingArray(explanation.edges),...trackingArray(base.edges).filter(e=>ids.has(e.source??e.from)&&ids.has(e.target??e.to))];return {nodes,edges}}
function trackingExplanationDetails(e){const d=e.details;if(!d)return '';const names={condition_text:'原文条件',definition_condition:'归档条件',definition_horizon:'归档期限',horizon:'原文时间范围',time_orientation:'时间指向',author_stance:'作者片段立场',epistemic_commitment:'语气 / 承诺程度',mode:'表达方式',source_chain:'说话人与转述链',relation_sign:'解释方向',review_scope:'复核范围'};const labels={unspecified:'原文未指定',undetermined:'无法判定',forecast:'预测',conditional_forecast:'条件预测',hypothetical:'假设',forward_looking:'面向未来',accept:'明确认可',reject:'明确否认',withhold_judgment:'保留判断',no_expressed_position:'未表达立场',reported:'报道 / 转述',existing_development_catalogue_link_not_independent_gold:'已有档案开发复核，非独立金标准'};const text=x=>x===null||x===undefined?'未记录':Array.isArray(x)?x.map(text).join('；'):typeof x==='object'?Object.entries(x).map(([k,val])=>`${({speaker:'说话人',role:'角色',name:'名称',statement:'表述',text:'文字',attribution:'归属'})[k]||k}：${text(val)}`).join('；'):labels[x]||String(x);return `<details class="tracking-explanation-details"><summary>条件、时间与说话人</summary><dl>${Object.entries(names).filter(([key])=>d[key]!==undefined).map(([key,label])=>`<dt>${esc(label)}</dt><dd>${esc(text(d[key]))}</dd>`).join('')}</dl><p class="small muted">上述字段描述原文与档案解释，属于开发复核；没有确认作者真实采用或ETF经济因果影响。</p></details>`}
function trackingWatch(){return trackingDesk.view?.watch||trackingDesk.items.find(w=>w.id===trackingDesk.id)||null}
// Unified detail pages borrow only synchronous render state. Their selections
// stay separate from the original tracking page, including after exceptions.
function withNarrativeTrackingView(view,settings,callback){const previous={...trackingDesk};Object.assign(trackingDesk,settings||{},{view,id:view?.watch?.id||null});try{return callback()}finally{Object.assign(trackingDesk,previous)}}
function renderNarrativeTrackingSections(view,settings,sections){const functions={followups:trackingFollowups,graph:renderTrackingRelationshipGraph,metrics:trackingMetricCards,evidence:trackingEvidence,origin:trackingOrigin,spread:trackingSpread};return withNarrativeTrackingView(view,settings,()=>sections.map(key=>functions[key]?functions[key](view):'').join(''))}
function trackingScanId(){return trackingDesk.view?.scan?.id||trackingDesk.view?.scan?.scan_id||null}
function trackingScanRevision(v=trackingDesk.view){return v?.scan?.definition_revision??v?.scan?.watch_revision??null}
function trackingScopeCurrent(v=trackingDesk.view){return v?.definition_stale!==true&&(!v?.scan||trackingScanRevision(v)===null||trackingScanRevision(v)===v.watch?.revision)}
function trackingScopeBanner(v){if(trackingScopeCurrent(v))return '';const frozen=v.evidence_watch||v.scan?.definition_snapshot;return `<div class="notice warm">当前观察定义已改变；下方保留旧版 v${esc(trackingScanRevision(v)??'未知')} 冻结扫描及其关系复核，不能视为新命题的证据。请重新扫描后再复核。${frozen?`<details><summary>核对材料所依据的旧版观察设定</summary><p><b>${esc(frozen.title)}</b><br>${esc(frozen.proposition||[frozen.cause,frozen.effect].filter(Boolean).join(' → '))}</p><p>${trackingArray(frozen.term_groups).map(g=>g.map(esc).join(' / ')).join(' 且 ')}</p></details>`:''}</div>`}
function trackingDraftFrom(w){return {id:w?.kind==='topic'?w.id:null,revision:w?.revision??null,title:w?.title||'',proposition:w?.proposition||'',cause:w?.cause||'',effect:w?.effect||'',terms:trackingArray(w?.term_groups).map(g=>g.join('，')).join('\n'),symbols:trackingArray(w?.symbols).slice(),reason:w?.reason||''}}
function trackingPropositionHTML(w){const joined=[w.cause,w.effect].filter(Boolean).join(' → '),proposition=String(w.proposition||'');if(!proposition||proposition.replace(/\s/g,'')===joined.replace(/\s/g,''))return '';return `<p>${esc(proposition)}</p>`}
function trackingAIDraft(){return {id:null,revision:null,title:'AI会替代人类工作',proposition:'人工智能的使用将替代部分人类岗位；需要核对适用行业、任务、条件和时间范围。',cause:'人工智能被企业采用',effect:'部分人类工作或岗位被替代',terms:'人工智能，AI，artificial intelligence\n替代工作，就业，失业，岗位，员工，人员，裁员，jobs，employment，employees，headcount，labor',symbols:[],reason:''}}
function trackingTermGroups(value){const groups=String(value||'').split(/\r?\n/).map(line=>[...new Set(line.split(/[,，]/).map(s=>s.trim()).filter(Boolean))]).filter(g=>g.length);if(!groups.length)throw Error('至少填写一组关键词；每行一组，同组词任选其一，不同组都须命中。');return groups}
function trackingSummary(v){const e=trackingArray(v?.evidence),days=trackingArray(v?.spread?.publication_days),content=`<div class="tracking-stats">${[['召回 / 关联原文',v?.spread?.source_documents??e.length],['相同正文组',v?.spread?.exact_body_groups??'未知'],['有记录的发表日',days.length],['历史起源','待核']].map(([name,n])=>`<div><b>${esc(n)}</b><span>${esc(name)}</span></div>`).join('')}</div>`;return v?.watch?.id===trackingAILabor.watchId?`<details class="tracking-definition-scope"><summary>既有档案线索 · 不加入本次基线分母</summary>${content}</details>`:content}
const trackingQuoteKinds={saved_text_exact:'已存文章文字的精确摘录',user_pasted_unverified:'用户粘贴片段 · 原站未核',user_idea:'用户提出的想法',user_hearing_paraphrase:'用户收听转述 · 不是播客原话'};
function trackingAudioStamp(seconds){return Number.isFinite(seconds)&&seconds>=0?Math.floor(seconds/60)+':'+String(Math.floor(seconds%60)).padStart(2,'0'):'未记录'}
function trackingPersonalSeed(v){
 if(Array.isArray(v.personal_seeds))return v.personal_seeds.map(s=>trackingPersonalSeed({personal_seed:s})).join('');
 const s=v.personal_seed;if(!s)return '';
 const c=s.candidate,material=s.evidence_kind==='personal_material'||!c,extra=material||['user_suggested_related_candidate','user_annotated_personal_relationship'].includes(s.relationship),labels={support:'支持这条叙事',counterargument:'反驳这条叙事',conditional:'附条件讨论',related:'相关背景',undetermined:'关系待定'},tag=labels[s.personal_relationship_tag],review=s.candidate_review;
 const meaning=material?'<p class="small muted">本次按个人材料加入；材料关系采用个人标注，未确认AI因果解释。</p>':`<dl><dt>条件 / 范围</dt><dd>${esc(c.condition||'原片段未明确，继续核对')}</dd><dt>时间范围</dt><dd>${esc(c.horizon||'原片段未明确')}</dd><dt>谁的解释</dt><dd>${esc(c.attribution||'说话人待核')}</dd><dt>表达立场</dt><dd>${esc(({endorsed:'片段中表达认可',reported:'报道 / 转述',questioned:'提出疑问',rejected:'明确否认',conditional:'附条件解释',unclear:'无法判定'})[c.stance]||'待核')}</dd></dl>${review?`<p class="small muted">本机复核 v${esc(review.revision)} · ${esc(review.reason||'')}；原模型结果保留在对应线索中。</p>`:''}`;
 return `<section class="surface tracking-personal-seed"><div class="section-title"><h2>${extra?'补充的个人材料':'我从这里发现这条叙事'}</h2><span class="chip grey">个人线索 · 关联定义v${esc(s.origin_definition_revision??1)}</span></div><p><b>${esc(trackingQuoteKinds[s.quote_kind]||'随记来源类型待核')}</b></p>${trackingArray(s.match_passages).map(p=>`<blockquote>${esc(p.quote)}</blockquote>`).join('')}<p class="small muted">${esc(s.source?.title||s.title||'我的想法')} · 保存 ${trackingTime(s.available_at)} · 关联 ${trackingTime(s.confirmed_at)}${s.playback_seconds!==null&&s.playback_seconds!==undefined?' · 收听位置 '+trackingAudioStamp(s.playback_seconds):''}<br>${s.source_published_at||s.source?.published_date?'原来源记录发表 '+trackingPublished({...s.source,published_at:s.source_published_at})+'；':'原来源发表日期未知；'}保存时间只说明个人何时记录，不替代叙事在历史上的起源。</p>${tag?`<p><span class="chip grey">用户标注 · ${esc(tag)}</span></p><p class="small muted">${esc(s.personal_relationship_reason||'')}</p>`:''}${meaning}${s.comment?`<p class="small muted">我的补充：${esc(s.comment)}</p>`:''}<p class="small muted">${material?'材料与命题的关系来自个人标注。':'AI候选及本机复核保存为观察线索。'}${extra?'原有叙事定义保持原版本。':''}${s.relation==='origin_for_previous_definition'?'观察定义已改变；保留原关联版本，不重新解释为当前命题的证据。':''}个人片段不加入市场关注度分母，不能证明作者采纳或ETF受到影响；收听转述不作播客逐字原话。</p><div class="actions"><button data-tracking-doc="${esc(s.id)}">核对随记与引用位置</button>${s.note_id?`<button type="button" data-chat-open-note="${esc(s.note_id)}">查看线索与复核</button>`:''}${s.url?link(s.url,'原来源'):''}</div></section>`;
}
function trackingMetricCards(v){const cards=trackingArray(v.metric_readiness?.cards);if(!cards.length)return '';return `<section class="surface tracking-metric-cards"><div class="section-title"><h2>用论文指标辅助判断</h2><span class="chip grey">定义与数据条件</span></div><p class="small muted">个人随记负责发现叙事；固定来源的连续观察负责判断它是否扩散或衰弱。下面把论文原意与本项目的改编分开记录，缺少分母或有效编码时保留未知。</p><div class="tracking-paper-grid">${cards.map(c=>`<article><div class="section-title"><h3>${esc(c.label)}</h3><span class="chip grey">${c.ready?'可计算':'待数据'}</span></div><p class="small">${esc(c.paper)}</p><p class="small muted"><b>怎么用：</b>${esc(c.project_adaptation)}</p><p class="small muted"><b>还需：</b>${esc(c.requirements)}</p><details><summary>核对论文原意</summary><p class="small muted">${esc(c.source_claim)}</p></details></article>`).join('')}</div><button data-page="methodology">查看文献页与已核PDF依据 →</button></section>`}
function trackingFollowupCount(s){const split=Number.isInteger(s.external_source_documents)&&s.external_source_documents>=0&&Number.isInteger(s.personal_note_documents)&&s.personal_note_documents>=0;return `${split?`${esc(s.external_source_documents)}份外部材料 + ${esc(s.personal_note_documents)}份个人随记`:`${esc(s.source_documents)}份匹配材料（可能含个人随记）`} / ${esc(s.input_documents)}份输入材料（全部已存范围）`}
function trackingFollowups(v){if(v.watch?.kind!=='topic')return '';const items=trackingArray(v.followups?.items);return `<section class="surface tracking-followups"><div class="section-title"><h2>每次追踪，材料发生了什么变化</h2><span class="chip grey">最近10次本机扫描</span></div><p class="small muted">保存新增材料后，再点击“扫描已采材料”，保留一次观察。以下记录已存输入变化；匹配条数包括可能的个人随记，不是独立信源数，也不直接判定叙事升温、退潮或消亡。</p>${items.length?`<div class="tracking-followup-list">${items.slice().reverse().map(s=>`<article><b>${trackingTime(s.recorded_at)} · 观察v${esc(s.definition_revision)}</b><p>${trackingFollowupCount(s)}</p>${s.changes?`<p>新增匹配材料 ${esc(s.changes.new_observed_documents)} · 已存正文变化 ${esc(s.changes.changed_saved_text_documents)} · 本次输入未出现 ${esc(s.changes.absent_from_current_input)}</p><small>上述新增或缺失是已存匹配材料变化，不表示独立来源增加或减少。${s.changes.scope_unchanged?'输入范围标识一致':'输入范围已改变，材料增减不能视为同范围趋势'}${s.changes.coverage_complete?'':'；存在覆盖缺口或排除材料'}</small>`:`<small>${s.comparison_status==='definition_changed'?'观察定义已改变，本次不与旧定义计算增减':'首次保留的扫描，先建立材料基线'}</small>`}</article>`).join('')}</div>`:'<div class="empty">扫描后建立首份材料基线，再逐次保留变化。</div>'}</section>`}

function trackingOrigin(v){
  const pub=v?.earliest_candidate?.publication||v?.earliest_observed?.publication,avail=v?.earliest_observed?.availability;
  const fallback=trackingScopeCurrent(v)?trackingArray(v?.evidence).filter(e=>['same_claim','counterargument'].includes(e.relation)&&Number.isFinite(Date.parse(e.published_at))).sort((a,b)=>Date.parse(a.published_at)-Date.parse(b.published_at))[0]:null;
  const reviewed=Object.prototype.hasOwnProperty.call(v,'current_definition_earliest_reviewed')?v.current_definition_earliest_reviewed?.publication:fallback?{at:fallback.published_at,evidence_id:fallback.id}:null;
  const groups=new Map();
  for(const [label,value,empty] of [
    ['本范围最早候选命中',pub,'尚无可定位材料'],
    ['本范围最早项目可得',avail,'尚无可定位材料'],
    ['已复核主张 · 样本内首次',reviewed,'尚无可定位的已复核关联']
  ]){
    const entry=typeof value==='string'?{at:value}:value;
    const id=entry?.evidence_id;
    const key=id||label;
    const group=groups.get(key)||{id,title:'',clocks:[]};
    group.title ||= entry?.title||'';
    group.clocks.push([label,entry?trackingTime(entry.at||entry.published_at||entry.available_at):empty]);
    groups.set(key,group);
  }
  return `<section class="surface tracking-origin"><div class="section-title"><div><div class="eyebrow">OBSERVED ORIGIN / SCOPE</div><h2>缘起：从可核对的第一份材料开始</h2></div><span class="chip grey">历史起源未认证</span></div><div class="tracking-origin-grid">${[...groups.values()].map(group=>`<div>${group.title?`<h3>${esc(group.title)}</h3>`:''}${group.clocks.map(([label,time])=>`<p><small>${label}</small><br>${esc(time)}</p>`).join('')}${group.id?`<button type="button" data-tracking-doc="${esc(group.id)}">核对原文</button>`:''}</div>`).join('')}</div><p class="small muted">最早候选、已复核关联与这条叙事在历史上的起源分别记录。当前材料来自已有采集范围，首条命中不能证明世界上最早提出；编辑时间、采集时间和建档时间也不替代发表时间。${v.watch?.kind==='registered'?'当前归档来源含 Codex 开发复核，属于开发样本，不是独立金标准。':'用户保存的关系复核属于当前观察设定，也不是独立金标准。'}</p><div class="tracking-lifecycle"><span class="chip warm">连续传播与生命周期待核</span><span>形成 ${v?.lifecycle?.born_at?trackingTime(v.lifecycle.born_at):'未知'}</span><span>扩散 / 退潮 / 消亡：尚缺连续可比观察</span></div></section>`;
}
function trackingPublicationBins(v){return trackingArray(v?.spread?.publication_days).map(p=>({...p,count:Number.isFinite(p.source_documents)?p.source_documents:null,at:p.at||p.day+'T23:59:59+08:00'})).filter(p=>Number.isFinite(Date.parse(p.at))&&p.count!==null)}
function trackingSpreadChart(v){const bins=trackingPublicationBins(v),pub=trackingArray(v?.timeline?.publication_events).filter(e=>Number.isFinite(Date.parse(e.at))),avail=trackingArray(v?.timeline?.availability_events).filter(e=>Number.isFinite(Date.parse(e.at))),all=[...bins,...pub,...avail];if(!all.length)return '<div class="empty">尚无可定位的发表或取得时间；日期未知的材料保留在原文列表。</div>';const stamps=all.map(e=>Date.parse(e.at)),start=Math.min(...stamps),end=Math.max(...stamps),span=Math.max(end-start,3600000),x=t=>88+(t-start+span*.03)/(span*1.06)*702,max=Math.max(1,...bins.map(p=>p.count));const selected=[...pub,...avail].find(e=>e.id===trackingDesk.event);const row=(events,y,klass)=>events.map((e,i)=>`<g class="tracking-time-event ${klass} ${selected?.id===e.id?'selected':''}" data-tracking-event="${esc(e.id)}" role="button" tabindex="0" aria-label="${esc((trackingEventLabels[e.kind]||klass)+' '+trackingTime(e.at)+' '+(e.label||''))}"><line x1="${x(Date.parse(e.at))}" x2="${x(Date.parse(e.at))}" y1="${y}" y2="${y+(i%2?9:-9)}"/><circle cx="${x(Date.parse(e.at))}" cy="${y+(i%2?9:-9)}" r="6"/><title>${esc(trackingTime(e.at)+' · '+(e.label||''))}</title></g>`).join('');return `<div class="tracking-chart-scroll"><svg class="tracking-spread-chart" viewBox="0 0 840 294" role="img" aria-label="当前观察范围的原文发表、项目取得和回顾性发表日分布"><text x="16" y="51">来源数</text><text x="16" y="202">原文发表</text><text x="16" y="246">项目可得</text><line class="tracking-grid" x1="88" x2="790" y1="157" y2="157"/>${bins.map(p=>`<rect class="tracking-count-bar" x="${x(Date.parse(p.at))-6}" y="${157-p.count/max*98}" width="12" height="${p.count/max*98}"><title>${esc(p.day)} · ${p.count} 份当前关联 / 召回来源</title></rect><text x="${x(Date.parse(p.at))}" y="${148-p.count/max*98}" text-anchor="middle">${p.count}</text>`).join('')}<line class="tracking-grid" x1="88" x2="790" y1="198" y2="198"/><line class="tracking-grid" x1="88" x2="790" y1="242" y2="242"/>${row(pub,198,'publication')}${row(avail,242,'availability')}${selected?`<line class="tracking-cursor" x1="${x(Date.parse(selected.at))}" x2="${x(Date.parse(selected.at))}" y1="35" y2="253"/>`:''}<text x="88" y="281">${esc(trackingTime(new Date(start).toISOString()))}</text><text x="790" y="281" text-anchor="end">${esc(trackingTime(new Date(end).toISOString()))}</text></svg></div>`}
function trackingArchiveOperations(v){
  // Recent scans are shown with their material changes. Preserve earlier
  // archive scans and other operations even when their timestamps coincide.
  const detailed=new Set(v.watch?.kind==='topic'?trackingArray(v.followups?.items).map(scan=>scan.scan_id).filter(Boolean):[]);
  return trackingArray(v.timeline?.archive_events).filter(event=>event.kind!=='saved_text_scan'||!detailed.has(event.id));
}
function trackingPlatformRows(v){
  const counts=v?.spread?.platform_documents||{};
  const rows=Array.isArray(counts)?counts:Object.entries(counts).map(([platform,count])=>({platform,count}));
  return rows.map(row=>({platform:row.platform,label:trackingPlatformLabels[row.platform]||row.platform||'来源平台未知',
    documents:row.source_documents??row.documents??row.count??null}));
}
function openTrackingComparison(){
  trackingDisclosures.set(trackingDesk.id+'/comparison',true);
  trackingDesk.tab='evidence';
  render();
  const summary=$('tracking-comparison-content')?.closest('details')?.querySelector('summary');
  (summary||$('tracking-tab-evidence'))?.focus();
}
function trackingComparisonContent(v){
  if(typeof comparisonDesk==='undefined'||comparisonDesk.id!==v.watch.id||comparisonDesk.trackingSerial!==trackingDesk.serial){
    return '<p class="small muted" role="status">正在读取跨平台对照…</p>';
  }
  return comparisonRender(v)+(comparisonDesk.error&&!comparisonDesk.view?
    '<button type="button" data-comparison-retry>重试读取</button>':'');
}
function trackingComparisonPanel(v,tab){
  if(typeof comparisonRender!=='function')return '';
  const visible=tab==='evidence'&&trackingDisclosures.get(v.watch.id+'/comparison');
  return trackingDisclosure(v,'comparison','跨平台对照',
    `<div id="tracking-comparison-content">${visible?trackingComparisonContent(v):''}</div>`);
}
async function ensureTrackingComparison({retry=false}={}){
  if(typeof loadNarrativeComparison!=='function'||page!=='tracking'||trackingDesk.tab!=='evidence')return;
  const {id,serial,view,viewSerial}=trackingDesk;
  if(!id||view?.watch?.id!==id||viewSerial!==serial||(trackingRouteTarget()||id)!==id||
    !trackingDisclosures.get(id+'/comparison'))return;
  const attempted=comparisonDesk.id===id&&comparisonDesk.trackingSerial===serial&&
    (comparisonDesk.busy||comparisonDesk.view||comparisonDesk.error);
  const update=()=>{
    if(page!=='tracking'||trackingDesk.tab!=='evidence'||trackingDesk.id!==id||
      trackingDesk.serial!==serial||(trackingRouteTarget()||id)!==id||!trackingDisclosures.get(id+'/comparison'))return;
    const host=$('tracking-comparison-content');
    if(host)host.innerHTML=trackingComparisonContent(view);
  };
  if(attempted&&(!retry||comparisonDesk.busy)){
    const host=$('tracking-comparison-content');
    if(host&&!host.firstElementChild)update();
    return;
  }
  const request=loadNarrativeComparison(id,serial);
  update();
  await request;
  update();
}
function trackingArchiveContent(state){
  if(state?.dossier)return renderNarrativeArchiveHistory(state.dossier,true);
  if(state?.error)return `<p role="alert">${esc(state.error)}</p><button type="button" data-tracking-archive-retry>重试读取</button>`;
  return '<p class="small muted" role="status">正在读取已存档案版本…</p>';
}
function trackingArchivePanel(v,tab){
  if(v.watch.kind!=='registered')return '';
  const visible=tab==='evidence'&&trackingDisclosures.get(v.watch.id+'/archive');
  const state=trackingDesk.viewSerial===trackingDesk.serial?trackingArchiveReads.get(v):null;
  return trackingDisclosure(v,'archive','档案版本与历史记录',
    `<div id="tracking-archive-content">${visible?trackingArchiveContent(state):''}</div>`);
}
async function ensureTrackingArchive({retry=false}={}){
  const {id,view,serial,viewSerial}=trackingDesk;
  const current=()=>page==='tracking'&&trackingDesk.id===id&&trackingDesk.view===view&&
    trackingDesk.serial===serial&&(trackingRouteTarget()||id)===id;
  const visible=()=>current()&&trackingDesk.tab==='evidence'&&trackingDisclosures.get(id+'/archive');
  if(!id||view?.watch?.id!==id||view.watch.kind!=='registered'||viewSerial!==serial||!visible())return;
  let state=trackingArchiveReads.get(view);
  const update=(onlyEmpty=false)=>{
    const host=visible()&&$('tracking-archive-content');
    if(host&&(!onlyEmpty||!host.firstElementChild))host.innerHTML=trackingArchiveContent(state);
  };
  if(state&&(!retry||!state.error)){update(true);return}
  state={};
  trackingArchiveReads.set(view,state);
  update();
  try{state.dossier=await readNarrativeArchive(id)}
  catch(error){state.error=error.message||'档案历史暂未读出。'}
  update();
}
function openTrackingArchive(id){
  const watch=trackingDesk.view?.watch;
  if(watch?.kind!=='registered'||watch.id!==id||trackingDesk.id!==id||(trackingRouteTarget()||id)!==id)return;
  trackingDisclosures.set(id+'/archive',true);
  trackingDesk.tab='evidence';
  render();
  $('tracking-archive-content')?.closest('details')?.querySelector('summary')?.focus();
}
document.addEventListener('click',event=>{
  if(page!=='tracking')return;
  const entry=event.target.closest?.('[data-tracking-archive-open]');
  if(entry)openTrackingArchive(entry.dataset.trackingArchiveOpen);
  else if(event.target.closest?.('[data-tracking-archive-retry]'))void ensureTrackingArchive({retry:true});
});
function trackingArchiveEntry(v){
  if(v.watch?.kind==='registered'){
    return `<button type="button" class="subtle" data-tracking-archive-open="${esc(v.watch.id)}">档案版本与历史记录 →</button>`;
  }
  const archive=trackingArchiveOperations(v);
  return archive.length?`<details><summary>保存的观察操作，与市场叙事变化分开</summary>${archive.map(e=>`<p class="small muted">${trackingTime(e.at||e.recorded_at)} · ${esc(trackingEventLabels[e.kind]||'档案操作')} · ${esc(e.label||'')}</p>`).join('')}</details>`:'';
}
function trackingSpread(v){
  const s=v.spread||{};
  const rows=trackingPlatformRows(v);
  const platformEntry=page==='tracking'&&typeof insightWorkspace==='function'
    ?'<button type="button" class="subtle" data-comparison-open>查看平台分布与立场 →</button>'
    :rows.map(row=>`<span>${esc(row.label)} <b>${esc(row.documents??'未知')}</b> 份</span>`).join('')||'<span>平台分布尚不可得</span>';
  return `<section class="surface tracking-spread"><div class="section-title"><div><div class="eyebrow">OBSERVATION / CIRCULATION</div><h2>传播线索与时间分布</h2></div><span class="chip grey">有界样本 · 非全网热度</span></div>${trackingSpreadChart(v)}<p class="small muted">柱形按当前材料的原文发表日回看，日末位置只是显示约定；未覆盖日期留空。平台计数、账号、互动、引用关系分别记录，不能合成认同率或扩散速度。</p><div class="tracking-platforms">${platformEntry}<span>已恢复账号 ${esc(s.recovered_provider_accounts??s.recovered_accounts??'未知')}</span><span>可核引用 / 回复 ${esc(Array.isArray(s.reference_edges)?s.reference_edges.length:s.reference_edges??trackingArray(v.graph?.edges).filter(e=>['quoted_post','reposted_post','reply_to','provider_repost_reference'].includes(e.kind)).length)}</span></div>${trackingDesk.event?trackingEventDetail(v):''}${trackingArchiveEntry(v)}${trackingArray(v.timeline?.unknown_dates).length?`<p class="small muted">${v.timeline.unknown_dates.length} 条日期未知或冲突的记录未放入时间轴。</p>`:''}</section>`}
function trackingEventDetail(v){const events=[...trackingArray(v.timeline?.publication_events),...trackingArray(v.timeline?.availability_events),...trackingArray(v.etf_alignment?.events)];const e=events.find(e=>e.id===trackingDesk.event);if(!e)return '';return `<div class="tracking-time-detail"><b>${esc(trackingEventLabels[e.kind]||e.kind||'原文事件')} · ${trackingTime(e.at)}</b><p>${esc(e.label||'')}</p>${e.quote?`<blockquote>${esc(e.quote)}</blockquote>`:''}${e.evidence_id?`<button data-tracking-doc="${esc(e.evidence_id)}">查看原文与日期依据</button>`:''}${e.url?link(e.url,'已采页面'):''}</div>`}
function trackingNodeEvidence(v,node){const ids=new Set(trackingArray(node?.evidence_ids));if(node?.evidence_id)ids.add(node.evidence_id);for(const e of [...trackingArray(v?.graph?.edges),...trackingArray(v?.explanation_graph?.edges)]){if(e.source===node?.id||e.target===node?.id||e.from===node?.id||e.to===node?.id){trackingArray(e.evidence_ids).forEach(id=>ids.add(id));if(e.evidence_id)ids.add(e.evidence_id)}}return trackingArray(v?.evidence).filter(e=>ids.has(e.id))}
function trackingGraphOriginals(documents){return documents.map(item=>`<button type="button" data-tracking-doc="${esc(item.id)}">${esc(item.title||'核对原文')}</button>`).join('')}
function trackingColumnReferences(documents){return typeof sectorColumnReferenceButtons==='function'?sectorColumnReferenceButtons(documents.flatMap(item=>trackingArray(item.daily_columns))):''}
const trackingRelationshipViews=new WeakMap();
const trackingRelationshipPageSize=5;
const trackingPendingKinds=new Set([
  'literal_match','literal_match_pending_review','keyword_match','user_etf_hypothesis',
  'etf_hypothesis','cooccurrence','related_context',
]);

function trackingRelationshipState(v,layer) {
  let layers=trackingRelationshipViews.get(v);
  if(!layers) trackingRelationshipViews.set(v,layers=new Map());
  if(layers.has(layer)) return layers.get(layer);
  const graph=trackingGraphObject(v,layer);
  const nodes=new Map(trackingArray(graph.nodes).map(n=>[n.id,n]));
  const root=nodes.get('watch:'+v.watch.id)||[...nodes.values()].find(n=>['topic','narrative'].includes(n.kind))
    ||{id:'watch:'+v.watch.id,kind:'topic',label:v.watch.title};
  nodes.set(root.id,root);
  const adjacent=new Map([...nodes.keys()].map(id=>[id,[]]));
  const edges=new Map();
  for(const raw of trackingArray(graph.edges)) {
    const source=raw.source??raw.from,target=raw.target??raw.to;
    if(!adjacent.has(source)||!adjacent.has(target)||edges.has(raw.id)) continue;
    edges.set(raw.id,{...raw,source,target});
    adjacent.get(source).push({id:target,edge:raw.id});
    if(target!==source) adjacent.get(target).push({id:source,edge:raw.id});
  }
  // Make each detached component reachable without drawing a relationship to the watch.
  const visited=new Set(),detached=[];
  for(const id of [root.id,...nodes.keys()]) {
    if(visited.has(id)) continue;
    if(id!==root.id) detached.push(id);
    const queue=[id];
    visited.add(id);
    for(const member of queue) for(const neighbor of adjacent.get(member)) {
      if(visited.has(neighbor.id)) continue;
      visited.add(neighbor.id);
      queue.push(neighbor.id);
    }
  }
  const state={root:root.id,nodes,adjacent,edges,detached,positions:new Map([[root.id,{x:0,y:0}]]),selection:{kind:'node',id:root.id}};
  const documents=new Map(trackingArray(v.evidence).map(doc=>[doc.id,doc]));
  const priority=link=>{
    const node=nodes.get(link.id);
    if(String(node.kind).toLowerCase()==='etf') return 0;
    const relation=documents.get(node.evidence_id)?.relation;
    if(['same_claim','counterargument'].includes(relation)) return 1;
    if(relation&&relation!=='literal_match_pending_review') return 2;
    return 3;
  };
  adjacent.get(root.id).sort((a,b)=>priority(a)-priority(b));
  trackingExpandRelationship(state,root.id);
  if(layer==='mechanisms'&&detached.length) {
    const id=detached[0];
    trackingPlaceRelationship(state,id,{x:0,y:0},Math.PI/2,211);
    trackingExpandRelationship(state,id);
  }
  layers.set(layer,state);
  return state;
}

function trackingPlaceRelationship(state,id,anchor,angle,distance) {
  let point;
  do {
    point={x:anchor.x+Math.cos(angle)*distance,y:anchor.y+Math.sin(angle)*distance};
    distance+=88;
  } while([...state.positions.values()].some(p=>Math.abs(p.x-point.x)<151&&Math.abs(p.y-point.y)<92));
  state.positions.set(id,point);
}

function trackingHiddenNeighbors(state,id) {
  return [...new Set(state.adjacent.get(id).map(link=>link.id))].filter(other=>!state.positions.has(other));
}

function trackingExpandRelationship(state,id) {
  if(!state.positions.has(id)) trackingPlaceRelationship(state,id,{x:0,y:0},Math.PI/2,211);
  const anchor=state.positions.get(id);
  const next=trackingHiddenNeighbors(state,id).slice(0,trackingRelationshipPageSize);
  const center=id===state.root;
  const visibleNeighbors=state.adjacent.get(id).filter(link=>state.positions.has(link.id)).length;
  const heading=center
    ?(next.length<=2?0:-Math.PI/2)+visibleNeighbors*.23
    :Math.atan2(anchor.y,anchor.x);
  next.forEach((other,index)=>{
    const offset=center?index*2*Math.PI/next.length:(index-(next.length-1)/2)*.64;
    const angle=heading+offset;
    const distance=(center?159:126)*(1+.28*Math.abs(Math.cos(angle)));
    trackingPlaceRelationship(state,other,anchor,angle,distance);
  });
}

function trackingRelationshipPending(edge) {
  return edge.hypothesis===true||edge.status==='pending_review'||trackingPendingKinds.has(edge.kind);
}

function trackingRelationshipLabel(edge) {
  return trackingRelationLabels[edge.label]||edge.label||edge.kind||'关系';
}

function trackingRelationshipGroup(node) {
  if(['topic','narrative'].includes(node.kind)) return 'infrastructure';
  if(String(node.kind).toLowerCase()==='etf') return 'market';
  if(['cause','effect','claim','mechanism'].includes(node.kind)) return 'labor';
  return node.kind==='document'?'document':'public';
}

function trackingRelationshipCanvas(state) {
  const {nodes,edges,positions,selection,root}=state;
  const points=[...positions.values()];
  const x=Math.min(-156,...points.map(p=>p.x))-100,y=Math.min(-144,...points.map(p=>p.y))-43;
  const width=Math.ceil(Math.max(156,...points.map(p=>p.x))+100-x);
  const height=Math.ceil(Math.max(144,...points.map(p=>p.y))+64-y);
  const selected=(kind,id)=>selection.kind===kind&&selection.id===id;
  const endpoint=(id,arrow=false)=>(id===root?21:12)+(arrow?4:1);
  const pairs=new Map();
  const lines=[];
  for(const e of edges.values()) {
    const from=positions.get(e.source),to=positions.get(e.target);
    if(!from||!to) continue;
    const pair=JSON.stringify([e.source,e.target].sort());
    const order=pairs.get(pair)||0;
    pairs.set(pair,order+1);
    const dx=to.x-from.x,dy=to.y-from.y,length=Math.hypot(dx,dy);
    const start=endpoint(e.source),end=endpoint(e.target,true);
    const bend=(order%2?1:-1)*Math.ceil(order/2)*25*(e.source<=e.target?1:-1);
    const nx=length?dx/length:0,ny=length?dy/length:0;
    const path=length
      ?`M${from.x+nx*start} ${from.y+ny*start} Q${(from.x+to.x)/2-ny*bend} ${(from.y+to.y)/2+nx*bend} ${to.x-nx*end} ${to.y-ny*end}`
      :`M${from.x-start*.7} ${from.y-start*.7} c-35 -35 35 -35 ${start*1.4} 0`;
    const pending=trackingRelationshipPending(e),label=trackingRelationshipLabel(e);
    lines.push(`<g class="narrative-network-edge tracking-relationship-edge ${pending?'hypothesis':''}" data-tracking-edge="${esc(e.id)}" role="button" tabindex="0" aria-pressed="${selected('edge',e.id)}" aria-label="${esc(nodes.get(e.source).label+' → '+nodes.get(e.target).label+' · '+label)}"><path class="narrative-network-hit" d="${path}"/><path class="tracking-relationship-line" marker-end="url(#tracking-relationship-arrow)" d="${path}"/><title>${esc(label)}</title></g>`);
  }
  const dots=[...positions].map(([id,p])=>{
    const n=nodes.get(id),central=id===root,r=central?21:12,hidden=trackingHiddenNeighbors(state,id).length;
    const label=String(n.label||trackingKind(n.kind)),text=[...label];
    const limit=central?17:12;
    const short=[text.slice(0,limit).join(''),text.slice(limit,limit*2).join('')+(text.length>limit*2?'…':'')].filter(Boolean);
    const kind=n.status==='user_defined_hypothesis'?'用户定义假说':central?'当前叙事':trackingKind(n.kind);
    return `<g class="narrative-network-node tracking-relationship-node ${trackingRelationshipGroup(n)} ${central?'is-root':''} ${n.status==='user_defined_hypothesis'?'user-hypothesis':''}" transform="translate(${p.x} ${p.y})" data-tracking-node="${esc(id)}" role="button" tabindex="0" aria-pressed="${selected('node',id)}" aria-label="${esc(kind+' · '+label+(hidden?' · 可展开 '+hidden+' 个节点':''))}"><circle r="${r+5}" class="narrative-network-halo"/><circle r="${r}" class="narrative-network-dot"/><circle r="${central?6:3.5}" class="tracking-relationship-core"/>${hidden?`<text x="${r+6}" y="-6" class="tracking-relationship-more">+${hidden}</text>`:''}<text class="tracking-relationship-caption" text-anchor="middle" y="${r+17}">${short.map((line,i)=>`<tspan x="0" dy="${i?15:0}">${esc(line)}</tspan>`).join('')}</text><title>${esc(label)}</title></g>`;
  });
  return `<svg viewBox="${Math.floor(x)} ${Math.floor(y)} ${width} ${height}" role="group" aria-label="当前叙事的关系网络"><defs><marker id="tracking-relationship-arrow" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0 6 3 0 6Z"/></marker></defs>${lines.join('')}${dots.join('')}</svg>`;
}

function trackingRelationshipInspector(v,state) {
  const {selection,nodes,adjacent,positions,edges}=state;
  if(selection.kind==='edge') {
    const edge=edges.get(selection.id);
    const ids=new Set(trackingArray(edge.evidence_ids));
    if(edge.evidence_id) ids.add(edge.evidence_id);
    const docs=trackingArray(v.evidence).filter(doc=>ids.has(doc.id));
    const pending=trackingRelationshipPending(edge);
    const quote=[...String(edge.quote||'').trim()];
    const preview=quote.length>150?quote.slice(0,150).join('')+'…':quote.join('');
    return `<div class="narrative-network-detail-head"><span class="chip ${pending?'warm':'grey'}">${pending?'待核关系 / 假说':'已记录关系'}</span></div>
      <h4>${esc(trackingRelationshipLabel(edge))}</h4>
      <p class="narrative-network-context">${esc(nodes.get(edge.source).label)} → ${esc(nodes.get(edge.target).label)}</p>
      ${docs.length?`<div><h5>证据与原文</h5><ul class="narrative-network-sources">${docs.map(doc=>`<li><b>${esc(doc.title||'已存原文')}</b><small>${esc(doc.source_name||trackingPlatformLabels[doc.platform]||doc.platform||'来源未明')}${doc.published_at?' · '+trackingTime(doc.published_at):''}</small><button type="button" data-tracking-doc="${esc(doc.id)}">核对这条边的原文</button>${doc.url?link(doc.url,'打开来源网页'):''}${trackingColumnReferences([doc])}</li>`).join('')}</ul></div>`:'<p class="narrative-network-context">暂无可打开的原文证据。</p>'}
      ${preview?`<blockquote class="tracking-relationship-quote">${esc(preview)}</blockquote>`:''}
      ${quote.length>150?`<details><summary>查看完整引文</summary><blockquote class="tracking-relationship-quote">${esc(edge.quote)}</blockquote></details>`:''}
      ${edge.reason?`<p>${esc(edge.reason)}</p>`:''}
      ${trackingExplanationDetails(edge)}`;
  }
  const node=nodes.get(selection.id),hidden=trackingHiddenNeighbors(state,node.id).length;
  const relationships=adjacent.get(node.id).filter(item=>positions.has(item.id));
  const docs=node.id===state.root?[]:trackingNodeEvidence(v,node);
  const detached=node.id===state.root?state.detached.filter(id=>!positions.has(id)):[];
  return `<div class="narrative-network-detail-head"><span class="chip grey">${esc(node.id===state.root?'当前叙事':node.status==='user_defined_hypothesis'?'用户定义假说':trackingKind(node.kind))}</span></div>
    <h4>${esc(node.label||trackingKind(node.kind))}</h4>
    ${hidden?`<button type="button" class="subtle" data-tracking-node="${esc(node.id)}">展开更多关系（${hidden}）</button>`:''}
    ${relationships.length?`<div><h5>直接关系</h5><ul class="narrative-network-links">${relationships.map(item=>`<li><button type="button" data-tracking-edge="${esc(item.edge)}"><span>${esc(nodes.get(item.id).label)}<small>${esc(trackingRelationshipLabel(edges.get(item.edge)))}</small></span></button></li>`).join('')}</ul></div>`:''}
    ${docs.length?`<div><h5>可核对的原文</h5><div class="tracking-graph-originals">${trackingGraphOriginals(docs.slice(0,4))}${docs.length>4?`<details><summary>更多原文（${docs.length-4}）</summary>${trackingGraphOriginals(docs.slice(4))}</details>`:''}</div>${trackingColumnReferences(docs)}</div>`:''}
    ${detached.length?`<details><summary>其他已保存关系（${detached.length} 组）</summary><ul class="narrative-network-links">${detached.map(id=>`<li><button type="button" data-tracking-node="${esc(id)}">${esc(nodes.get(id).label)}</button></li>`).join('')}</ul></details>`:''}
    ${!hidden&&!relationships.length&&!detached.length&&!docs.length?'<p class="narrative-network-context">此节点暂无其他已保存关系。</p>':''}`;
}

function renderTrackingRelationshipGraph(v,layer=trackingDesk.graphLayer) {
  if(typeof loadNarrativeNetworkMotion==='function') loadNarrativeNetworkMotion();
  const state=trackingRelationshipState(v,layer);
  const layers=[['sources','来源 / 引用'],['mechanisms','解释 / ETF']];
  return `<section class="surface tracking-knowledge" data-tracking-graph aria-labelledby="tracking-graph-title"><div class="section-title"><h2 id="tracking-graph-title">关系图谱</h2></div>
    <div class="narrative-network tracking-relationship-network">
      <div class="tracking-relationship-toolbar">
        <div class="tracking-tabs" aria-label="图谱内容">${layers.map(([id,label])=>`<button type="button" data-tracking-graph-layer="${id}" class="${layer===id?'active':''}" aria-pressed="${layer===id}">${label}</button>`).join('')}</div>
        <button type="button" class="subtle" data-tracking-graph-reset>回到叙事</button>
      </div>
      <div class="narrative-network-layout">
        <div class="narrative-network-stage">
          <div class="narrative-network-canvas" data-tracking-graph-canvas>${trackingRelationshipCanvas(state)}</div>
          <div class="narrative-network-legend"><span>点节点展开，点连线查证</span><div class="narrative-network-statuses" aria-label="连线类型"><span class="tracking-relationship-observed"><i aria-hidden="true"></i>已记录关系</span><span class="tracking-relationship-pending"><i aria-hidden="true"></i>待核关系 / 假说</span></div></div>
        </div>
        <aside class="narrative-network-detail" data-tracking-graph-detail aria-label="所选关系与证据" aria-live="polite">${trackingRelationshipInspector(v,state)}</aside>
      </div>
    </div>
  </section>`;
}

function trackingScanScope(v){const s=v.scan;if(!s)return '';const scopes=trackingArray(s.input_scope),names={saved_product_text:'已存文本范围',saved_etf_initialization:'已存ETF初始化材料',saved_topic_collection:'已存专题材料',watch_owned_personal_seed:'本观察的个人随记'},list=s.current_collection_list;const excluded=[['超出读取上限',s.omitted_documents],['可得时间未知，未纳入',s.unknown_availability_excluded],['晚于本次截止，未纳入',s.future_availability_excluded]].filter(([,n])=>Number.isFinite(n)&&n>0);return `<div class="tracking-scan-scope"><dl><dt>本次读取可得截止</dt><dd>${trackingTime(s.evidence_cutoff)}（本次扫描范围的时间上限）</dd>${scopes.filter(x=>x.kind==='saved_product_text').map(x=>`<dt>已存文本快照截止</dt><dd>${trackingTime(x.catalogue_scope?.as_of)}（不是本次扫描时间）</dd>`).join('')}</dl><p class="small muted">本次输入 ${esc(s.input_documents??'未记录')} 份已存材料。扫描只回读本机已有范围；扫描时间不代表原材料更新到了这一时刻。</p>${scopes.length?`<ul>${scopes.map(x=>`<li>${esc(names[x.kind]||'其他已存材料范围')}：${Number.isInteger(x.documents)?esc(x.documents)+'份':'条数未记录'}${x.symbol?' · '+esc(x.symbol):''}${x.kind==='watch_owned_personal_seed'?' · 个人发现线索，不进入市场热度分母':''}${x.kind==='saved_product_text'&&x.current_list_membership?' · 早期材料可能不属于当前采集清单':''}</li>`).join('')}</ul>`:'<p class="small muted">本档案没有记录逐项输入范围摘要，当前只展示已有资料依据。</p>'}<p class="small muted">${list?'保留了当时采集清单版本 '+esc(list.revision)+'；':'当前没有采集清单版本记录；'}此次扫描没有执行清单采集或联网更新。范围条数来自已存元数据，不表示完整覆盖，也不累加为独立采用人数。</p>${trackingArray(s.source_gaps).length||excluded.length?`<p class="small muted">${trackingArray(s.source_gaps).length?'已记录 '+trackingArray(s.source_gaps).length+' 项来源覆盖缺口。':''}${excluded.map(([label,n])=>esc(label)+' '+esc(n)+'份').join('；')} 缺口不能解释为没有讨论。</p>`:''}</div>`}
function trackingAuthorReviewCandidates(evidence){
  const candidates=new Map();
  if(evidence?.relation==='related_context')return candidates;
  for(const explanation of trackingArray(evidence?.explanations)){
    if(explanation.candidate_id&&explanation.relation!=='related_context'){
      candidates.set(explanation.candidate_id,explanation);
    }
  }
  return candidates;
}
function trackingReviewExcerpt(explanation,count){
  const excerpt=[...String(explanation.evidence?.[0]?.quote||'')];
  return count>1&&excerpt.length?` · 「${excerpt.slice(0,28).join('')}${excerpt.length>28?'…':''}」`:'';
}
function trackingStanceAlternatives(original){
  const source=original.source,view=trackingDesk.view;
  if(!source||page!=='tracking'||trackingDesk.tab!=='evidence'||view?.watch?.kind!=='registered'||
    (trackingRouteTarget()||source.watchId)!==source.watchId)return [];
  const evidence=view.evidence.find(item=>item.id===source.evidenceId);
  if(!sameStanceOriginal(original,{watchId:view.watch.id,scanId:trackingScanId(),evidenceId:evidence?.id,bodyHash:evidence?.body_hash}))return [];
  const candidates=trackingAuthorReviewCandidates(evidence);
  return [...candidates].map(([id,explanation])=>({
    label:'档案作者立场'+trackingReviewExcerpt(explanation,candidates.size),
    open:()=>reviewPosition(source.watchId,id,evidence.id,original)
  }));
}
function trackingAuthorReviewButtons(watch,evidence){
  if(page!=='tracking'||watch?.kind!=='registered')return '';
  const candidates=trackingAuthorReviewCandidates(evidence);
  return [...candidates].map(([id,explanation])=>{
    return `<button type="button" data-position="${esc(id)}" data-narrative="${esc(watch.id)}" data-position-evidence="${esc(evidence.id)}">核对作者立场${esc(trackingReviewExcerpt(explanation,candidates.size))}</button>`;
  }).join('');
}
function trackingEvidence(v){
 const personal=trackingArray(v.personal_seeds).length?v.personal_seeds:v.personal_seed?[v.personal_seed]:[];
 const seeds=new Map(personal.map(item=>[item.id,item]));
 const items=trackingArray(v.evidence);
 const seen=new Set(items.map(item=>item.id));
 const materials=[...items,...personal.filter(item=>!seen.has(item.id))];
 return `<section class="surface tracking-evidence"><div class="section-title"><div><div class="eyebrow">ORIGINAL PASSAGES / REVIEW</div><h2>逐份核对来源与主张</h2></div><span class="chip grey">${materials.length} 份当前材料</span></div><p class="small muted">同组关键词任选其一，不同组都须命中。召回及已核引用的一层上下文只是阅读线索，需核对是否表达同一解释、反对解释或相关背景；保存关系复核不表示作者真实信念或全网采用。</p>${materials.map(e=>seeds.has(e.id)?trackingPersonalSeed({personal_seed:seeds.get(e.id)}):`<article class="tracking-evidence-card"><div class="tracking-evidence-meta"><span>${esc(e.source_name||trackingPlatformLabels[e.platform]||e.platform||'来源待核')}</span><span>${esc(trackingRelation(e.relation))}</span></div><h3><button type="button" data-tracking-doc="${esc(e.id)}">${esc(e.title||'已采原文')}</button></h3>${trackingArray(e.match_passages).slice(0,3).map(p=>`<blockquote>${esc(p.quote)}</blockquote>`).join('')}<p class="small muted">发表 ${trackingPublished(e)} · 项目可得 ${trackingTime(e.available_at)}${e.captured_at?' · 采集 '+trackingTime(e.captured_at):''}<br>${e.body_complete?'已采完整文字字段':'当前仅限已采文字，完整性待核'}<br>${esc(trackingPublicationBasis(e))}</p>${e.review?`<p class="small muted">关系复核：${esc(e.review.reason||'已保留复核记录')} · ${trackingTime(e.review.recorded_at||e.review.reviewed_at)}</p>`:''}<div class="actions">${v.watch?.kind==='topic'&&trackingScopeCurrent(v)&&e.source_kind!=='personal_discovery_seed_not_market_document'?`<button data-tracking-review="${esc(e.id)}">复核与观察命题的关系</button>`:''}${trackingAuthorReviewButtons(v.watch,e)}${link(e.url,'已采页面')}</div>${trackingColumnReferences([e])}</article>`).join('')||'<div class="empty">本次固定材料范围尚未召回可展示原文；这不表示该叙事不存在。</div>'}</section>`}
// Only saved narrative relationships are admitted here. A price background is
// never promoted into an association merely because it exists in the response.
function trackingWorkspaceETFs(v=trackingDesk.view,watchlist=trackingDesk.watchlist){
  const w=v?.watch,symbols=new Set([...trackingArray(w?.symbols),...trackingArray(v?.etf_links).map(l=>l.symbol)]);
  return trackingArray(watchlist).filter(w=>symbols.has(w.symbol));
}
function trackingWorkspaceLinkEntry(w){return w?.kind==='topic'?'<p class="small muted">尚未保存ETF观察假说；可以编辑这条观察，选择自选ETF并写下关联机制。</p><button data-tracking-edit>选择ETF，保存观察假说 →</button>':'<p class="small muted">尚未保存ETF观察关系；请到我的ETF选择自选ETF，写下待验证的业务联系。</p><button data-tracking-etf-open>到我的ETF保存观察关系 →</button>'}
function trackingAlignedResearch(v,{symbol=trackingDesk.symbol,watchlist=trackingDesk.watchlist,allowUnlinked=false}={}){
  const a=v?.etf_alignment||{},w=v?.watch;
  if(!w?.id||a.symbol&&a.symbol!==symbol||!allowUnlinked&&!trackingWorkspaceETFs(v,watchlist).some(item=>item.symbol===a.symbol))return null;
  if(typeof aiLaborHistoryActive==='function'&&aiLaborHistoryActive(v)&&typeof aiLaborHistoryAlignedResearch==='function')return aiLaborHistoryAlignedResearch(v,{symbol});
  const evidence=new Map(trackingArray(v.evidence).map(item=>[item.id,item]));
  const enrich=e=>{
    const d=evidence.get(e.evidence_id),personal=e.kind==='personal_note_created';
    return {...e,detail:e.detail||(personal?'个人随记保存':d?.title||e.label),
      saved_evidence_id:d?.id,url:e.url||d?.url,quote:e.quote||d?.match_passages?.[0]?.quote,relation:e.relation||d?.relation,
      time_basis:e.time_basis||(e.kind==='source_publication'?'source_original_publication':e.kind==='source_availability'?'project_actual_availability':'project_archive_recorded_at')};
  };
  const sources=[...trackingArray(v.timeline?.publication_events),...trackingArray(v.timeline?.availability_events)];
  const archive=trackingArray(v.timeline?.archive_events),modes={};
  for(const key of ['daily','intraday']){
    const mode=a.modes?.[key]||{},events=[...trackingArray(mode.events||a.events||sources),...archive],seen=new Set();
    const points=trackingArray(mode.points||a[key==='daily'?'price_points':'intraday_points']);
    modes[key]={...mode,points,events:events.flatMap(event=>{
      const id=event.id||[event.kind,event.at,event.evidence_id].join('/');
      if(seen.has(id))return [];
      seen.add(id);
      return [enrich({...event,id})];
    }),unknown_events:trackingArray(mode.unknown_events||v.timeline?.unknown_dates)};
  }
  const observations=trackingArray(v.observational_series?.publication_day_points||a.observational_series?.publication_day_points);
  const reason='当前选中材料按原文发表日回看；未覆盖日期留空，个人随记不进入来源计数。这些回顾性样本条数不能直接命名为叙事增长或衰弱，也不是当时可得的关注度或预测输入。';
  const metrics=[['observed_documents','已存外部材料数（日回看）','source_documents'],['reviewed_explanation_documents','已复核解释数（日回看）','reviewed_explanation_documents']].map(([id,name,key])=>({id,name,unit:'份',ready:observations.length>0,reason,points:observations.filter(p=>Number.isFinite(p[key])&&Number.isFinite(Date.parse(p.at))).map(p=>({...p,value:p[key]}))}));
  const daily=trackingAILaborReady(v),isAILabor=w.id===trackingAILabor.watchId;
  if(isAILabor){const points=trackingAILaborDailyPoints(daily).map(p=>({...p,at:p.feature_available_at,value:100*p.value}));metrics.unshift({id:'ai_labor_snapshot_share',name:'替代叙事讨论占比（日级样本）',unit:'%',chart_type:'line',domain:[0,100],ready:points.length>0,metric_evidence:daily?.metric_evidence?.metrics?.discussion_share,legacy_release:daily?.legacy_release,points,reason:'固定中性查询前缀中T/N讨论构成；仅已发布有效点进入曲线，x为复核发布后的实际指标可得时点。缺失日期或测量版本变化断线。不是赞成率、全市场关注度或裁员率。',missing_reasons:points.length?[]:['尚无通过采集、全文复核、引用、分母和时间资格检查后发布的日级点；指标留空，不用修订基线或成功采集部分代替。']})}
  if(isAILabor&&typeof aiLaborDirectionMetrics==='function')metrics.push(...aiLaborDirectionMetrics());
  return {symbol:a.symbol||symbol,selected_narrative:{narrative_id:w.id,title:w.title},alignment:{...a,modes,metrics,...(isAILabor?{series_mode:'prospective',preferred_metric:'ai_labor_snapshot_share',daily:daily?.daily||{point_count:0,points:[]}}:{}),correlation:{reason:v.association?.reason}}};
}
function trackingETFPricePreview(research,watch){
  const points=trackingArray(research?.alignment?.modes?.daily?.points)
    .filter(point=>Number.isFinite(point.value)&&Number.isFinite(Date.parse(point.at)))
    .sort((a,b)=>Date.parse(a.at)-Date.parse(b.at));
  if(!points.length)return '<p class="tracking-overview-empty">暂无已保存的收盘行情。</p>';
  const first=points[0],last=points.at(-1),start=Date.parse(first.at),end=Date.parse(last.at);
  const levels=points.flatMap(point=>[point.value,point.benchmark_value]).filter(Number.isFinite);
  const floor=Math.min(...levels),ceil=Math.max(...levels),padding=Math.max((ceil-floor)*.12,.2);
  const x=stamp=>56+(stamp-start)/Math.max(1,end-start)*545;
  const y=value=>119-(value-floor+padding)/(ceil-floor+2*padding)*96;
  const ticks=[floor,ceil].filter((value,index)=>!index||value!==floor);
  const benchmark=points.some(point=>Number.isFinite(point.benchmark_value));
  return `<figure class="tracking-price-preview"><svg viewBox="0 0 624 142" role="img" aria-label="${esc(watch.name)}的已存收盘走势${benchmark?'及沪深300对照':''}">${ticks.map(value=>`<line class="tracking-price-grid" x1="56" x2="601" y1="${y(value)}" y2="${y(value)}"/><text x="47" y="${y(value)+4}" text-anchor="end">${value.toFixed(1)}</text>`).join('')}${benchmark?`<path class="tracking-benchmark-line" d="${alignedLine(points,'benchmark_value',x,y)}"/>`:''}<path class="tracking-price-line" d="${alignedLine(points,'value',x,y)}"/><circle class="tracking-price-point" cx="${x(end)}" cy="${y(last.value)}" r="3.5"><title>${esc(trackingTime(last.at))} · ${last.value.toFixed(2)}</title></circle></svg><figcaption><span>${esc(first.at.slice(0,10))}${last!==first?' 至 '+esc(last.at.slice(0,10)):''}</span><span>${benchmark?'<i class="tracking-benchmark-key" aria-hidden="true"></i>沪深300对照 · ':''}收盘走势 · 起点100</span></figcaption></figure>`;
}
function trackingWorkspaceMarket(v){
  const choices=trackingWorkspaceETFs(v),watch=choices.find(item=>item.symbol===trackingDesk.symbol);
  const research=trackingAlignedResearch(v);
  const selector=choices.length>1?`<select id="tracking-etf" aria-label="相关 ETF">${choices.map(item=>`<option value="${esc(item.symbol)}" ${item===watch?'selected':''}>${esc(item.name)} · ${esc(item.symbol.slice(0,6))}</option>`).join('')}</select>`:watch?`<p class="tracking-etf-name">${esc(watch.name)} <span>${esc(watch.symbol.slice(0,6))}</span></p>`:'';
  return `<section class="surface tracking-etf-overview" aria-labelledby="tracking-market-title"><div class="section-title"><h2 id="tracking-market-title">相关 ETF 走势</h2>${watch?'<button type="button" class="subtle" data-tracking-etf-open>查看 ETF →</button>':''}</div>${selector}${!choices.length?trackingWorkspaceLinkEntry(v.watch):watch&&research?trackingETFPricePreview(research,watch):'<p class="tracking-overview-empty">暂无已保存的收盘行情。</p>'}${research&&typeof renderAlignedDesk==='function'?trackingLazyDisclosure(v,'aligned','查看叙事与行情对照'):''}</section>`;
}

function trackingWorkspaceSnapshot(v){
  const history=typeof aiLaborHistoryActive==='function'&&aiLaborHistoryActive(v);
  const items=history?trackingArray(aiLaborHistoryReady()?.documents):trackingArray(v.evidence);
  const clock=item=>{
    const timestamps=history?[item.published_at,item.published_date]:[item.available_at,item.captured_at,item.published_at,item.published_date];
    return timestamps.map(value=>Date.parse(value)).find(Number.isFinite)??-Infinity;
  };
  const recent=items.filter(item=>item.id).sort((a,b)=>clock(b)-clock(a)).slice(0,3);
  const attribute=history?'data-ai-labor-history-document':'data-tracking-doc';
  const heading=history?'历史样本原文':'最新证据';
  return `<section class="surface tracking-current-state" aria-labelledby="tracking-recent-title"><div class="section-title"><h2 id="tracking-recent-title">${heading}</h2><button type="button" class="subtle" data-tracking-tab="evidence">查看全部证据 →</button></div>${!history&&!trackingScopeCurrent(v)?'<p class="tracking-evidence-status" role="status">以下材料对应上一版观察。</p>':''}${recent.length?`<ol class="tracking-recent-list">${recent.map((item,index)=>{
    const quote=index===0?trackingArray(item.match_passages).find(p=>typeof p.quote==='string'&&p.quote)?.quote:null;
    const source=item.source_name||trackingPlatformLabels[item.platform]||'已保存原文';
    const relation=({literal_match_pending_review:'待复核',user_suggested_related_candidate:'已关联 · 待复核',user_confirmed_candidate:'已确认候选'})[item.relation]||(item.relation?trackingRelation(item.relation):'');
    return `<li><p class="tracking-recent-meta"><span>${esc(source)}</span>${relation?`<span class="tracking-evidence-relation">${esc(relation)}</span>`:''}</p><h3><button type="button" ${attribute}="${esc(item.id)}">${esc(item.title||'阅读已保存原文')}</button></h3>${quote?`<blockquote>${esc(quote)}</blockquote>`:''}<p class="tracking-recent-time">${trackingPublished(item)!=='未知'?'发表 '+esc(trackingPublished(item)):'发表时间未知'}${!history&&Number.isFinite(Date.parse(item.available_at))?' · 收录 '+esc(trackingTime(item.available_at)):''}</p></li>`;
  }).join('')}</ol>`:`<div class="tracking-overview-empty"><p>${history?'当前历史样本暂无原文。':'这条叙事还没有保存证据。'}</p>${!history?`<button type="button" data-note-new data-note-target-watch="${esc(v.watch.id)}">＋ 补充线索</button>`:''}</div>`}</section>`;
}
function trackingWorkspaceDetail(v){
  const w=v.watch,tab=Object.hasOwn(trackingTabs,trackingDesk.tab)?trackingDesk.tab:'overview',isAILabor=w.id===trackingAILabor.watchId,isHistory=typeof aiLaborHistoryActive==='function'&&aiLaborHistoryActive(v);
  const collecting=trackingAILabor.starting||trackingAILabor.job?.status==='running'||trackingDailyReview.busy||[...trackingDailyReview.drafts.values()].some(draft=>draft.dirty);
  const directionActive=typeof aiLaborDirectionEditor!=='undefined'&&(aiLaborDirectionEditor.busy||[...aiLaborDirectionEditor.drafts.values()].some(d=>d.dirty));
  const historySwitch=isAILabor&&typeof renderAILaborHistorySwitch==='function'?renderAILaborHistorySwitch(v):'';
  const sampleTools=isHistory&&typeof renderAILaborHistory==='function'?renderAILaborHistory():trackingDisclosure(v,'sample-workflow','样本与日级采集',trackingAILaborOverview(v),{active:isAILabor&&collecting})+(isAILabor&&typeof renderAILaborDirection==='function'?trackingDisclosure(v,'direction-workflow','支持、反驳与条件 · 复核',renderAILaborDirection(),{active:directionActive}):'');
  const supplement=`<div class="actions tracking-evidence-actions"><button type="button" data-note-new data-note-target-watch="${esc(w.id)}">＋ 补充线索</button>${w.kind==='topic'?'<button data-tracking-scan>扫描已存原文</button>':''}</div>`;
  const panels={
    overview:`<div class="tracking-overview-grid">${trackingWorkspaceSnapshot(v)}${trackingWorkspaceMarket(v)}</div>${renderTrackingRelationshipGraph(v)}${historySwitch}${sampleTools}`,
    evidence:supplement+trackingArchivePanel(v,tab)+(!isHistory&&!trackingScopeCurrent(v)?'<p class="tracking-evidence-status" role="status">以下材料对应上一版观察。</p>':'')+(isHistory&&typeof renderAILaborHistoryEvidence==='function'?renderAILaborHistoryEvidence():trackingAILaborEvidence(v)+trackingTopicReview(v)+trackingEvidence(v))+trackingComparisonPanel(v,tab)+(typeof publicSourcesPanel==='function'?publicSourcesPanel(v):''),
    spread:trackingSpread(v)+trackingDisclosure(v,'origin','叙事缘起',trackingOrigin(v))+trackingDisclosure(v,'followups','材料变化记录',trackingFollowups(v))
  };
  return `<section class="surface tracking-intro" aria-labelledby="tracking-claim-title"><div class="tracking-claim-meta"><span class="chip ${w.kind==='registered'?'':'warm'}">${w.kind==='registered'?'已建档解释':'观察假说'}</span>${w.kind==='topic'?'<button type="button" class="subtle" data-tracking-edit>观察设置</button>':''}</div><h2 id="tracking-claim-title">${esc(w.title)}</h2>${trackingPropositionHTML(w)}${w.cause&&w.effect?`<div class="tracking-mechanism"><span>${esc(w.cause)}</span><b aria-hidden="true">→</b><span>${esc(w.effect)}</span></div>`:''}</section><div class="tracking-workspace-tabs" role="tablist" aria-label="叙事详情">${Object.entries(trackingTabs).map(([key,label])=>`<button type="button" id="tracking-tab-${key}" role="tab" aria-selected="${tab===key}" aria-controls="tracking-panel-${key}" tabindex="${tab===key?'0':'-1'}" class="${tab===key?'active':''}" data-tracking-tab="${key}">${label}</button>`).join('')}</div>${Object.entries(panels).map(([key,html])=>`<div class="tracking-workspace-panel" id="tracking-panel-${key}" role="tabpanel" aria-labelledby="tracking-tab-${key}" ${tab!==key?'hidden':''}>${html}</div>`).join('')}`;
}

function renderNarrativeTracking(){
  const routeId=trackingRouteTarget(),routePending=routeId&&routeId!==trackingDesk.id;
  const error=routePending?null:trackingDesk.error,activeId=routePending?routeId:trackingDesk.id;
  const v=!routePending&&trackingDesk.view?.watch?.id===trackingDesk.id?trackingDesk.view:null;
  return `<div class="page-head tracking-page-head"><div><h1>叙事跟踪</h1></div><div class="actions"><button data-tracking-add class="primary">＋ 新建观察</button><details class="tracking-page-tools"><summary>更多操作</summary><div><button data-tracking-reload>刷新本机记录</button><button type="button" class="subtle" data-page="study">使用指引</button></div></details></div></div><div class="tracking-layout ${v?'has-active-watch':''}"><aside class="surface tracking-watch-list"><h2>我的叙事 <span>${trackingDesk.items.length}</span></h2><nav class="tracking-watch-items" aria-label="选择叙事">${trackingDesk.items.map(x=>`<button class="tracking-watch-item ${x.id===activeId?'selected':''}" data-tracking-select="${esc(x.id)}" ${x.id===activeId?'aria-current="true"':''}><b>${esc(x.title)}</b><small>${x.kind==='registered'?'已建档解释':'观察假说'}</small></button>`).join('')||'<div class="empty">先记录一条观察命题；已有档案会在这里单独列出。</div>'}</nav><details class="tracking-list-tools"><summary>记录与观察工具</summary><button data-note-new>＋ 随手记 / 提出叙事</button><button data-tracking-ai>AI替代工作 · 填入设定</button><button data-tracking-list>回到叙事列表</button></details></aside><div class="tracking-main">${v?`<label class="tracking-mobile-watch">切换叙事<select id="tracking-watch-select">${trackingDesk.items.map(item=>`<option value="${esc(item.id)}" ${item.id===activeId?'selected':''}>${esc(item.title)}</option>`).join('')}</select></label>`:''}${error?`<div class="notice warm" role="status">${esc(error)}</div>`:''}${(trackingDesk.loading||routePending)&&!v?'<div class="empty" role="status">正在读取这条叙事与原文记录…</div>':v?trackingWorkspaceDetail(v):!error?'<div class="empty">选择一条叙事，阅读证据并继续跟踪。</div>':''}${!v&&!routePending&&!trackingDesk.loading?trackingCrossNetworkDisclosure():''}</div></div>`;
}
function trackingWorkspaceHash(id){return id?'#tracking/'+encodeURIComponent(id):'#tracking'}
function trackingRouteTarget(){if(typeof location==='undefined'||!location.hash?.startsWith('#tracking/'))return null;try{return decodeURIComponent(location.hash.slice(10))||null}catch{return null}}
function trackingWriteHash(id){const hash=trackingWorkspaceHash(id);if(typeof location==='undefined'||location.hash===hash)return;if(typeof history!=='undefined'&&typeof history.pushState==='function')history.pushState(null,'',hash);else location.hash=hash}
async function openNarrativeWorkspace(id,{tab=null,symbol=null}={}){
  if(typeof id!=='string'||!id.trim())throw Error('请选择已保存的叙事观察或档案。');
  trackingReadDraft();const changed=trackingDesk.id!==id;page='tracking';trackingDesk.listOnly=false;trackingDesk.id=id;trackingDesk.error=null;
  if(changed){trackingDesk.view=null;trackingDesk.symbol=null;trackingDesk.tab='overview';trackingDesk.event=null}
  if(Object.hasOwn(trackingTabs,tab))trackingDesk.tab=tab;
  if(typeof symbol==='string'&&symbol)trackingDesk.symbol=symbol;
  trackingWriteHash(id);return loadNarrativeTracking(id);
}
async function loadNarrativeTracking(id=null){
  const serial=++trackingDesk.serial,requested=id||trackingDesk.id;
  if(id){const changed=trackingDesk.id!==id;trackingDesk.listOnly=false;trackingDesk.id=id;if(changed){if(typeof resetAILaborHistoryContext==='function')resetAILaborHistoryContext();trackingReadDraft();trackingDesk.view=null;trackingDesk.symbol=null;trackingDesk.tab='overview'}}
  if(trackingDesk.view?.watch?.id!==trackingDesk.id)trackingDesk.view=null;
  trackingDesk.loading=true;trackingDesk.error=null;if(page==='tracking')render();
  try{
    const list=await api('/api/tracking/list');if(serial!==trackingDesk.serial)return;
    trackingDesk.items=trackingArray(list.items);trackingDesk.watchlist=trackingArray(list.watchlist);
    const selected=requested||(trackingDesk.listOnly?null:trackingDesk.items[0]?.id)||null;
    if(!selected){trackingDesk.id=null;trackingDesk.view=null;trackingDesk.symbol=null;return}
    const watch=trackingDesk.items.find(x=>x.id===selected);
    if(!watch){trackingDesk.id=selected;trackingDesk.view=null;trackingDesk.symbol=null;throw Error('这条叙事当前不在本机列表中。请选择列表中的档案，或刷新后重试。')}
    trackingDesk.id=selected;
    const savedSymbols=new Set([...trackingArray(watch.symbols),...(trackingDesk.view?.watch?.id===selected?trackingArray(trackingDesk.view.etf_links).map(l=>l.symbol):[])]);
    const choices=trackingDesk.watchlist.filter(x=>savedSymbols.has(x.symbol));
    if(!choices.some(x=>x.symbol===trackingDesk.symbol))trackingDesk.symbol=choices[0]?.symbol||null;
    const symbol=trackingDesk.symbol,view=await api('/api/tracking/view',{id:selected,...(symbol?{symbol}:{})});
    if(serial!==trackingDesk.serial||trackingDesk.id!==selected||trackingDesk.symbol!==symbol)return;
    if(view?.watch?.id!==selected)throw Error('返回的叙事与当前选择不一致，请重新打开。');
    if(symbol&&view.etf_alignment?.symbol&&view.etf_alignment.symbol!==symbol)throw Error('返回的ETF与当前观察选择不一致，请重新打开。');
    const old=trackingDesk.view,key=selected+'/'+(view.scan?.id||view.scan?.scan_id||'')+'/'+symbol,previous=(old?.watch?.id||'')+'/'+(old?.scan?.id||old?.scan?.scan_id||'')+'/'+(old?.etf_alignment?.symbol||'');
    if(key!==previous){trackingDesk.event=null}
    trackingDesk.view=view;
    trackingDesk.viewSerial=serial;
    if(page==='tracking')render();
    await trackingLoadAILabor(selected,serial);
    if(typeof aiLaborHistoryActive==='function'&&aiLaborHistoryActive(view)&&typeof loadAILaborHistory==='function')await loadAILaborHistory(selected,symbol,serial);
  }catch(error){if(serial===trackingDesk.serial){trackingDesk.error=error.message;throw error}}
  finally{if(serial===trackingDesk.serial){trackingDesk.loading=false;if(page==='tracking')render()}}
}
function trackingFormHTML(d){return `<form id="tracking-watch-form"><label>观察标题<input id="tracking-title" maxlength="120" required value="${esc(d.title)}"></label><label>需要跟踪的命题与条件<textarea id="tracking-proposition" maxlength="1000" required>${esc(d.proposition)}</textarea></label><div class="tracking-form-grid"><label>解释中的原因（可先留空）<input id="tracking-cause" maxlength="300" value="${esc(d.cause)}"></label><label>解释中的结果（可先留空）<input id="tracking-effect" maxlength="300" value="${esc(d.effect)}"></label></div><label>关键词分组，每行一组<textarea id="tracking-terms" maxlength="2000" required placeholder="人工智能，AI，artificial intelligence\n就业，失业，岗位，jobs">${esc(d.terms)}</textarea></label><p class="small muted">最多4组，每组12个词。同一行的词任选其一，不同行必须同时命中。词命中不表示作者赞同命题；仅扫描已经采集的原文。</p><fieldset class="tracking-symbols"><legend>与哪些自选ETF一起观察</legend>${trackingDesk.watchlist.map(w=>`<label><input type="checkbox" data-tracking-symbol="${esc(w.symbol)}" ${d.symbols.includes(w.symbol)?'checked':''}>${esc(w.name)} · ${esc(w.symbol)}</label>`).join('')||'<p class="small muted">先在ETF监测页添加自选。</p>'}</fieldset><label>为什么关注与ETF的关系<textarea id="tracking-reason" maxlength="500" placeholder="说明可能的业务联系、相反机制与需要验证的条件">${esc(d.reason)}</textarea></label><p class="small muted">这里保存用户观察假说。历史起源、生命周期、叙事归属、基金业务暴露和因果影响分别核验。</p><button class="primary">${d.id?'保存观察新版本':'建立观察假说'}</button></form>`}
function trackingReadDraft(){const d=trackingDesk.draft;if(!d||!$('tracking-watch-form'))return;for(const key of ['title','proposition','cause','effect','reason'])d[key]=$('tracking-'+key).value;d.terms=$('tracking-terms').value;d.symbols=Array.from(document.querySelectorAll('[data-tracking-symbol]:checked')).map(x=>x.dataset.trackingSymbol)}
function trackingOpenForm(w=null,ai=false){
  const d=ai?trackingAIDraft():w?trackingDraftFrom(w):trackingDesk.draft?.id?trackingDraftFrom(null):trackingDesk.draft||trackingDraftFrom(null);
  trackingDesk.draft=d;modal(d.id?'编辑叙事观察':'建立叙事观察假说',trackingFormHTML(d));
  const activeForm=$('tracking-watch-form');activeForm.oninput=trackingReadDraft;activeForm.onchange=trackingReadDraft;
  const originalId=d.id,revision=d.revision;
  activeForm.onsubmit=guarded(async e=>{
    e.preventDefault();trackingReadDraft();const form=trackingDesk.draft;
    if(form!==d||form.id!==originalId||form.revision!==revision)throw Error('表单观察范围已改变，请重新打开。');
    const selectedAtSubmit=trackingDesk.id,serialAtSubmit=trackingDesk.serial;
    const fields={title:form.title.trim(),proposition:form.proposition.trim(),cause:form.cause.trim(),effect:form.effect.trim(),term_groups:trackingTermGroups(form.terms),symbols:form.symbols.slice(),reason:form.reason.trim()};
    const result=await api(originalId?'/api/tracking/update':'/api/tracking/create',originalId?{id:originalId,changes:fields,expected_revision:revision}:fields);
    if(trackingDesk.draft===form)trackingDesk.draft=null;
    if($('tracking-watch-form')===activeForm)$('dialog').close();
    if(page==='tracking'&&trackingDesk.id===selectedAtSubmit&&trackingDesk.serial===serialAtSubmit)await openNarrativeWorkspace(result.watch?.id||originalId);
    if(page==='settings'&&typeof reloadSettingsTracking==='function')await reloadSettingsTracking();
    notice('观察已保存；可扫描已有原文并逐份核对主张归属。');
  });
}
async function trackingOpenDocument(id){const watchId=trackingDesk.id,scanId=trackingScanId(),result=await api('/api/tracking/document',{id:watchId,evidence_id:id,...(scanId?{scan_id:scanId}:{})});if(page!=='tracking'||watchId!==trackingDesk.id||scanId!==trackingScanId())return;const d=result.document||result;globalThis.narrativeTrackingReader=d.platform==='personal_note'?null:{...d,selection:{kind:'tracking',id:watchId,evidence_id:id,scan_id:result.scan_id||scanId}};presentNarrativeTrackingDocument(d)}
function presentNarrativeTrackingDocument(d){modal(d.title||'叙事原文证据',`<p class="small muted">${esc(d.source_name||trackingPlatformLabels[d.platform]||'来源待核')} · ${esc(trackingRelation(d.relation))}<br>发表 ${trackingPublished(d)} · 项目可得 ${trackingTime(d.available_at)} · 采集 ${trackingTime(d.captured_at)}<br>${link(d.url,'已采页面')}<br>${esc(trackingPublicationBasis(d))}</p><div class="notice">仅展示已保存且校验过的文字。关键词命中、引用和归档关系仍需分别判断；不能据此推断市场因果影响。${d.source_kind==='personal_discovery_seed_not_market_document'?'<br>'+esc(trackingQuoteKinds[d.quote_kind]||'个人随记')+'；这里的引用来自随记，收听转述不认证为播客逐字原话。':''}</div>${trackingArray(d.match_passages).map(p=>`<blockquote class="tracking-document-quote">${esc(p.quote)}<small>原文位置 ${p.start??'未知'}—${p.end??'未知'} · ${esc(p.term||'已保存解释片段')}</small></blockquote>`).join('')}${d.platform!=='personal_note'?'<button data-tracking-note>摘录选中段落 / 随手记</button><button type="button" data-record-chat>对话记录</button><button data-knowledge-tracking>☆ 收藏到知识库</button><p class="small muted">选中文字后，可摘录或让助手记录；在研究对话输入 /record，也可以说“帮我记下这条线索”。</p>':''}<div class="original" id="tracking-reading-body">${esc(d.body||'完整已采正文暂不可得。')}</div><p class="small muted">正文校验值 ${esc(d.body_hash||'未知')} · ${d.body_complete?'完整文字字段':'当前已采文字 / 完整性待核'}。</p>`)}
async function openNarrativeTrackingStudyDocument(view,evidenceId){const watchId=view?.watch?.id,scanId=view?.scan?.id||view?.scan?.scan_id;if(!watchId)throw Error('请先打开叙事观察。');const result=await api('/api/tracking/document',{id:watchId,evidence_id:evidenceId,...(scanId?{scan_id:scanId}:{})});if(page!=='study'||typeof narrativeStudyDesk==='undefined'||narrativeStudyDesk.view?.tracking?.watch?.id!==watchId)return;const d=result.document||result;globalThis.narrativeTrackingReader=d.platform==='personal_note'?null:{...d,selection:{kind:'tracking',id:watchId,evidence_id:evidenceId,scan_id:result.scan_id||scanId}};presentNarrativeTrackingDocument(d)}
async function trackingOpenReview(id){const w=trackingWatch(),scanId=trackingScanId();if(w?.kind!=='topic'||!scanId||!trackingScopeCurrent())return;const d=trackingArray(trackingDesk.view?.evidence).find(d=>d.id===id);if(!d)return;const stored=trackingDesk.reviewDraft,matching=stored?.id===w.id&&stored?.scan_id===scanId&&stored?.evidence_id===id;const draft=matching?stored:{id:w.id,scan_id:scanId,evidence_id:id,relation:d.relation in trackingRelationLabels&&d.relation!=='literal_match_pending_review'?d.relation:'undetermined',reason:''};trackingDesk.reviewDraft=draft;modal('核对原文与观察命题的关系',`<p><b>观察命题：</b>${esc(w.proposition||w.title)}</p><p class="small muted">${esc(d.title||'来源文字')} · 发表 ${trackingPublished(d)}</p>${trackingArray(d.match_passages).map(p=>`<blockquote>${esc(p.quote)}</blockquote>`).join('')}<form id="tracking-review-form"><label>所采文字与命题的关系<select id="tracking-review-relation">${['undetermined','same_claim','counterargument','related_context'].map(k=>`<option value="${k}" ${draft.relation===k?'selected':''}>${esc(trackingRelation(k))}</option>`).join('')}</select></label><label>复核理由<textarea id="tracking-review-reason" maxlength="500" required minlength="3">${esc(draft.reason)}</textarea></label><p class="small muted">需要考虑说话人、被引述者、任务范围、条件与时间。这个复核只保存片段归属，不自动认证作者真实信念、全网传播或ETF影响。</p><button class="primary">保存关系复核</button></form>`);const saveDraft=()=>{draft.relation=$('tracking-review-relation').value;draft.reason=$('tracking-review-reason').value};const activeForm=$('tracking-review-form');activeForm.oninput=saveDraft;activeForm.onchange=saveDraft;activeForm.onsubmit=guarded(async e=>{e.preventDefault();saveDraft();if(trackingDesk.id!==draft.id||trackingScanId()!==draft.scan_id)throw Error('观察或扫描范围已改变，请重新打开复核。');await api('/api/tracking/review',{...draft,reason:draft.reason.trim()});if(trackingDesk.reviewDraft===draft)trackingDesk.reviewDraft=null;if($('tracking-review-form')===activeForm)$('dialog').close();if(page==='tracking'&&trackingDesk.id===draft.id&&trackingScanId()===draft.scan_id)await loadNarrativeTracking(draft.id);notice('关系复核已保存；原始命中和原文记录保留。')})}
function bindNarrativeTracking(){
  if(page!=='tracking')return;
  void ensureTrackingComparison();
  void ensureTrackingArchive();
  if(typeof bindAlignedDesk==='function')bindAlignedDesk();
  if(typeof bindAILaborDirection==='function')bindAILaborDirection();
  if(typeof narrativeNotesDesk!=='undefined'&&!narrativeNotesDesk.loaded&&!narrativeNotesDesk.loading&&typeof loadNotes==='function')void loadNotes();
  if($('tracking-watch-select'))$('tracking-watch-select').onchange=guarded(e=>openNarrativeWorkspace(e.target.value));
  if($('tracking-etf'))$('tracking-etf').onchange=guarded(async e=>{if(!trackingWorkspaceETFs().some(x=>x.symbol===e.target.value))throw Error('请选择这条叙事已保存观察关系的ETF。');trackingDesk.symbol=e.target.value;trackingDesk.event=null;await loadNarrativeTracking()});
  if($('tracking-ai-labor-date'))$('tracking-ai-labor-date').onchange=e=>{trackingAILabor.date=e.target.value};
}

document.addEventListener('click',guarded(async e=>{if(page!=='tracking')return;const select=e.target.closest('[data-tracking-select]');if(select){await openNarrativeWorkspace(select.dataset.trackingSelect);return}const tab=e.target.closest('[data-tracking-tab]');if(tab){if(Object.hasOwn(trackingTabs,tab.dataset.trackingTab)){trackingDesk.tab=tab.dataset.trackingTab;render();$('tracking-tab-'+trackingDesk.tab)?.focus()}return}if(e.target.closest('[data-tracking-list]')){trackingReadDraft();trackingDesk.serial++;trackingDesk.id=null;trackingDesk.view=null;trackingDesk.symbol=null;trackingDesk.error=null;trackingDesk.loading=false;trackingDesk.listOnly=true;trackingWriteHash(null);render();return}if(e.target.closest('[data-tracking-etf-open]')){const w=trackingWatch(),linked=trackingWorkspaceETFs(),choices=linked.length?linked:trackingDesk.watchlist,symbol=choices.find(x=>x.symbol===trackingDesk.symbol)?.symbol||choices[0]?.symbol||null;if(typeof openETFWorkspace==='function')await openETFWorkspace(symbol,w?.id);else{page='etfs';location.hash='etfs';render()}return}if(e.target.closest('[data-tracking-add]')){trackingOpenForm();return}if(e.target.closest('[data-tracking-ai]')){trackingOpenForm(null,true);return}if(e.target.closest('[data-tracking-edit]')){const watch=trackingWatch();if(watch?.kind==='topic')location.hash='settings/tracking/'+encodeURIComponent(watch.id);return}if(e.target.closest('[data-tracking-reload]')){await loadNarrativeTracking();return}const scan=e.target.closest('[data-tracking-scan]');if(scan){const w=trackingWatch();if(w?.kind!=='topic')return;scan.disabled=true;try{await api('/api/tracking/scan',{id:w.id,expected_revision:w.revision});if(page==='tracking'&&trackingDesk.id===w.id&&(!trackingRouteTarget()||trackingRouteTarget()===w.id))await loadNarrativeTracking(w.id);notice('已扫描本机现有材料，冻结观察设定并保留原文位置。')}finally{if(scan.isConnected)scan.disabled=false}return}const doc=e.target.closest('[data-tracking-doc]');if(doc){await trackingOpenDocument(doc.dataset.trackingDoc);return}const review=e.target.closest('[data-tracking-review]');if(review){await trackingOpenReview(review.dataset.trackingReview);return}const event=e.target.closest('[data-tracking-event]');if(event){trackingDesk.event=event.dataset.trackingEvent;render();return}}));
document.addEventListener('click',guarded(async e=>{
  if(page!=='tracking'||trackingDesk.id!==trackingAILabor.watchId)return;
  if(e.target.closest('[data-tracking-daily-draft-server]')){trackingDailyResolveConflict(false);return}
  if(e.target.closest('[data-tracking-daily-draft-rebase]')){trackingDailyResolveConflict(true);return}
  const dailyReview=e.target.closest('[data-tracking-daily-review]');if(dailyReview){await trackingOpenDailyReview(dailyReview.dataset.trackingDailyReview);return}
  const dailyDoc=e.target.closest('[data-tracking-daily-document]');if(dailyDoc){await trackingSelectDailyDocument(dailyDoc.dataset.trackingDailyDocument);return}
  if(e.target.closest('[data-tracking-daily-quote-add]')){trackingDailyAddQuote();return}
  const removeQuote=e.target.closest('[data-tracking-daily-quote-remove]');if(removeQuote){trackingDailyRemoveQuote(Number(removeQuote.dataset.trackingDailyQuoteRemove));return}
  if(e.target.closest('[data-tracking-daily-release]')){await trackingReleaseDailyReview();return}
  if(e.target.closest('[data-tracking-baseline-evidence]')){trackingDesk.tab='evidence';render();$('tracking-tab-evidence')?.focus();return}
  const filter=e.target.closest('[data-tracking-baseline-filter]');if(filter&&['related','all','denominator','target_discussion','adjacent_only','NONE'].includes(filter.dataset.trackingBaselineFilter)){trackingAILabor.filter=['all','NONE'].includes(filter.dataset.trackingBaselineFilter)?'related':filter.dataset.trackingBaselineFilter;render();return}
  const doc=e.target.closest('[data-tracking-baseline-doc]');if(doc){await trackingOpenAILaborDocument(doc.dataset.trackingBaselineDoc);return}
  if(e.target.closest('[data-tracking-ai-labor-start]')){await trackingStartAILabor();return}
  if(e.target.closest('[data-tracking-ai-labor-refresh]')){await trackingLoadAILabor(trackingDesk.id,trackingDesk.serial);return}
}));
document.addEventListener('keydown',e=>{if(page!=='tracking')return;const tab=e.target.closest?.('[data-tracking-tab]');if(tab&&['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){e.preventDefault();const tabs=Object.keys(trackingTabs),current=tabs.indexOf(trackingDesk.tab),next=e.key==='Home'?0:e.key==='End'?tabs.length-1:(current+(e.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;trackingDesk.tab=tabs[next];render();$('tracking-tab-'+trackingDesk.tab)?.focus();return}if(!['Enter',' '].includes(e.key))return;const event=e.target.closest?.('[data-tracking-event]');if(!event)return;e.preventDefault();trackingDesk.event=event.dataset.trackingEvent;render()});
if(typeof page!=='undefined'&&page==='tracking')guarded(()=>loadNarrativeTracking(trackingRouteTarget()))();
