'use strict';
// Read-only direction summaries. Collection, coding and release remain separate
// explicit actions in the daily-review workflow.
const aiLaborDirectionState={watchId:'topic-1e09ffafc0fe4b71b98fda9b',view:null,loading:false,error:null,serial:0};
const aiLaborDirectionEditor={serial:0,scopeSerial:null,runId:null,documentId:null,value:null,marker:null,loading:false,busy:false,error:null,message:null,drafts:new Map()};
const aiLaborDirectionStances=[['support','支持替代命题'],['reject','反驳替代命题'],['mixed','混合立场'],['reported','仅报道 / 转述'],['unclear','立场未明']];
const aiLaborDirectionMetricSpec=[['support_share','支持构成','support'],['reject_share','反驳构成','reject'],['mixed_share','混合立场构成','mixed'],['reported_share','仅转述构成','reported'],['unclear_share','立场未明构成','unclear'],['conditional_share','附条件讨论构成',null]];
const aiLaborDirectionSubclaims=[['task_substitution','具体任务替代'],['labor_demand_reduction','用工 / 招聘 / 岗位缩减'],['aggregate_net_job_loss','总就业净减少'],['multiple','同时涉及多个层次'],['unclear','具体替代层次未明']];
const aiLaborDirectionArray=value=>Array.isArray(value)?value:[];
const aiLaborDirectionCount=value=>Number.isInteger(value)&&value>=0?String(value):'待核';
const aiLaborDirectionEscape=value=>typeof esc==='function'?esc(value):String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function aiLaborDirectionTime(value){return Number.isFinite(Date.parse(value))?(typeof fmt==='function'?fmt(value):String(value)):'未知'}
function aiLaborDirectionPublicationTime(document){
  const value=document?.published_at;if(!Number.isFinite(Date.parse(value)))return '未知';
  const formatted=aiLaborDirectionTime(value);
  return document.publication_precision==='minute'?formatted.replace(/(\d{2}:\d{2}):\d{2}(?:\.\d+)?/,'$1')+'（分钟精度，秒未知）':formatted;
}
function aiLaborDirectionSupplementStatus(row){
  if(row?.status==='completed_supplement_review_pending'){
    const documents=aiLaborDirectionArray(row.documents),reviewed=documents.length>0&&documents.every(document=>['target_discussion','adjacent_only','NONE'].includes(document.membership));
    return reviewed?'补文已保存 · 归属已复核':'补文已保存 · 归属待核';
  }
  return ({running:'补文进行中',failed:'补文尚未完成',interrupted_partial_preserved:'补文已中断，保留已取得部分'})[row?.status]||row?.status_label||'补文状态待核';
}
function aiLaborDirectionSourceLink(url){
  const approved=typeof url==='string'&&!/\s/.test(url)&&/^https?:\/\/(?:finance|stock|auto)\.eastmoney\.com\/a\/[0-9]+\.html$/.test(url);
  return approved?`<a href="${aiLaborDirectionEscape(url)}" target="_blank" rel="noopener noreferrer">查看来源原页 ↗</a>`:'<span>来源链接待核</span>';
}
function aiLaborDirectionCurrent(id,scopeSerial){
  return typeof page!=='undefined'&&page==='tracking'&&typeof trackingDesk!=='undefined'&&trackingDesk.id===id&&trackingDesk.serial===scopeSerial&&
    (typeof trackingRouteTarget!=='function'||!trackingRouteTarget()||trackingRouteTarget()===id);
}
async function loadAILaborDirection(id,scopeSerial=typeof trackingDesk==='undefined'?null:trackingDesk.serial){
  if(id!==aiLaborDirectionState.watchId||!aiLaborDirectionCurrent(id,scopeSerial))return;
  const serial=++aiLaborDirectionState.serial;aiLaborDirectionState.view=null;aiLaborDirectionState.loading=true;aiLaborDirectionState.error=null;
  if(typeof render==='function')render();
  try{
    const result=await api('/api/tracking/ai-labor/direction/view',{id});
    if(serial!==aiLaborDirectionState.serial||!aiLaborDirectionCurrent(id,scopeSerial))return;
    if(result?.watch_id!==id)throw Error('叙事方向记录身份不匹配，请刷新本机记录。');
    aiLaborDirectionState.view=result;
  }catch(error){if(serial===aiLaborDirectionState.serial&&aiLaborDirectionCurrent(id,scopeSerial))aiLaborDirectionState.error=error?.message||'叙事方向记录暂不可读。'}
  finally{if(serial===aiLaborDirectionState.serial){aiLaborDirectionState.loading=false;if(aiLaborDirectionCurrent(id,scopeSerial)&&typeof render==='function')render()}}
}
function aiLaborDirectionReady(state=aiLaborDirectionState){
  const view=state?.watch_id?state:state?.view;
  return view?.watch_id===aiLaborDirectionState.watchId?view:null;
}
function aiLaborDirectionRunClass(run){return run?.attempt_class||run?.timing?.attempt_class||'unknown'}
function aiLaborDirectionStanceCounts(counts={}){return counts.stance_counts||{}}
function aiLaborDirectionConditionalCounts(counts={}){return counts.conditional_counts||{}}
function aiLaborDirectionEvidenceStates(point){
  if(!point?.metric_evidence)return null;
  const gate=point.metric_evidence,states=gate.metric_states,ids=['discussion_share','support_share','reject_share','mixed_share','reported_share','unclear_share','conditional_share'];
  return gate.status==='evidence_gated_descriptive'&&typeof gate.registry_version==='string'&&gate.registry_version.length>0&&/^[a-f0-9]{64}$/.test(gate.registry_sha256||'')&&typeof gate.measurement_version==='string'&&gate.measurement_version.length>0&&states&&ids.every(key=>typeof states[key]?.enabled==='boolean'&&typeof states[key]?.M1_pass==='boolean'&&(!states[key].enabled||states[key].M1_pass))?states:false;
}
function aiLaborDirectionRatioValid(point,key,expected){
  const states=aiLaborDirectionEvidenceStates(point),value=point?.ratios?.[key];
  if(states===false)return false;
  if(states&&!states[key]?.enabled)return value===null;
  return Number.isFinite(value)&&value>=0&&value<=1&&Math.abs(value-expected)<1e-10;
}
function aiLaborDirectionPointValid(point){
  const observed=Date.parse(point?.observed_at),available=Date.parse(point?.feature_available_at),target=Date.parse(point?.target_date+'T00:00:00Z');
  const ratios=point?.ratios||{},keys=aiLaborDirectionMetricSpec.map(([id])=>id),counts=point?.counts||{},stances=counts.stance_counts||{},conditions=counts.conditional_counts||{};
  const stanceKeys=aiLaborDirectionStances.map(([key])=>key),countsValid=stanceKeys.every(key=>Number.isInteger(stances[key])&&stances[key]>=0)&&stances.unknown===0&&
    stanceKeys.reduce((sum,key)=>sum+stances[key],0)===point?.T&&Number.isInteger(conditions.present)&&conditions.present>=0&&Number.isInteger(conditions.absent)&&conditions.absent>=0&&conditions.unknown===0&&conditions.present+conditions.absent===point?.T&&counts.target_T===point?.T&&counts.domain_N===point?.N;
  return point?.eligible_daily_point===true&&point.status==='valid_daily_point'&&Number.isInteger(point.N)&&point.N>0&&Number.isInteger(point.T)&&point.T>0&&point.T<=point.N&&
    point.source_complete===true&&point.stance_complete===true&&point.conditional_complete===true&&countsValid&&
    Number.isFinite(observed)&&Number.isFinite(available)&&available>=observed&&/^\d{4}-\d{2}-\d{2}$/.test(point.target_date||'')&&Number.isFinite(target)&&new Date(target).toISOString().slice(0,10)===point.target_date&&
    /^[a-f0-9]{64}$/.test(point.contract_sha256||'')&&/^[a-f0-9]{64}$/.test(point.measurement_definition_sha256||'')&&typeof point.measurement_version==='string'&&point.measurement_version.length>0&&
    aiLaborDirectionMetricSpec.every(([key,,stance])=>aiLaborDirectionRatioValid(point,key,(stance?stances[stance]:conditions.present)/point.T));
}
function aiLaborDirectionMetrics(state=aiLaborDirectionState){
  const view=aiLaborDirectionReady(state),points=aiLaborDirectionArray(view?.series?.points).filter(aiLaborDirectionPointValid),definitions=view?.measurement?.definitions||{};
  return aiLaborDirectionMetricSpec.map(([key,name])=>{const eligible=points.filter(point=>Number.isFinite(point.ratios[key])),evidence=view?.metric_evidence?.metrics?.[key];return {id:'ai_labor_direction_'+key,name:'具体替代命题 · '+(definitions[key]?.name||name),unit:'%',chart_type:'line',domain:[0,100],ready:eligible.length>0,metric_evidence:evidence,legacy_release:view?.legacy_release,points:eligible.map(point=>({...point,at:point.feature_available_at,value:100*point.ratios[key],metric_key:key,measurement_contract_sha256:point.measurement_contract_sha256||point.measurement_definition_sha256})),reason:evidence?.enabled===false&&!eligible.length?evidence.reason:definitions[key]?.reason||'固定样本目标讨论T内的作者立场或独立条件标签构成；按方向复核发布后的实际可得时间入图。任务替代、岗位缩减和总就业变化需分别解释，不能直接视为总就业叙事强化。',missing_reasons:eligible.length?[]:[evidence?.enabled===false?evidence.reason:'尚无正文、时间、叙事归属和方向标签均齐备并已发布的日级方向点。诊断批次和回顾基线不进入曲线。']}});
}
function aiLaborDirectionRunsHTML(view){
  const e=aiLaborDirectionEscape,runs=aiLaborDirectionArray(view.runs);
  if(!runs.length)return '<p class="small muted">尚无可展示的逐篇方向复核。采集后请先核对原文、说话人、条件和期限。</p>';
  return `<div class="ai-labor-direction-runs">${runs.map(run=>{
    const counts=run.counts||{},stances=aiLaborDirectionStanceCounts(counts),conditional=aiLaborDirectionConditionalCounts(counts),kind=aiLaborDirectionRunClass(run),diagnostic=kind==='diagnostic';
    const missing=aiLaborDirectionArray(run.missing),reasons=aiLaborDirectionArray(run.reasons||run.reason),title=run.target_date||run.timing?.target_date||'观察日期待核';
    const runId=typeof run.run_id==='string'?run.run_id:null;
    const conditionalValue=conditional.present,conditionalUnknown=conditional.unknown,documents=aiLaborDirectionArray(run.documents).filter(document=>document.membership==='target_discussion');
    return `<article class="ai-labor-direction-run"><div class="section-title"><h3>${e(title)}</h3><span class="chip ${diagnostic?'grey':run.can_publish?'':'warm'}">${diagnostic?'诊断采集 · 不进入日级曲线':run.released===true?'已发布方向指标':kind==='daily'?'固定清单日级采集':'采集类型待核'}</span></div><p class="small muted">AI—劳动相关 N=${aiLaborDirectionCount(counts.domain_N)} · 目标讨论 T=${aiLaborDirectionCount(counts.target_T)} · 方向复核版本 ${aiLaborDirectionCount(run.review_revision)}${run.feature_available_at?' · 指标可得 '+e(aiLaborDirectionTime(run.feature_available_at)):''}</p>${counts.target_T==null&&Number.isInteger(counts.known_target_T)?`<p class="small muted">归属尚未齐备：已知部分目标讨论 ${aiLaborDirectionCount(counts.known_target_T)} 篇，完整分子分母仍待核；以下构成不是全池比例。</p>`:''}<div class="ai-labor-direction-counts">${aiLaborDirectionStances.map(([key,label])=>`<div><strong>${aiLaborDirectionCount(stances[key])}</strong><span>${e(label)}</span></div>`).join('')}<div class="conditional"><strong>${aiLaborDirectionCount(conditionalValue)}</strong><span>附条件讨论（可与任一立场重叠）</span></div></div><p class="small muted">作者标签待定 ${aiLaborDirectionCount(stances.unknown)} · 条件标注待定 ${aiLaborDirectionCount(conditionalUnknown)} · 作者立场${run.stance_complete===true?'已完整复核':'尚未齐备'} · 条件${run.conditional_complete===true?'已完整复核':'尚未齐备'} · 采集${run.source_complete===true?'通过资格检查':'仍有资格缺口'}。</p>${diagnostic?'<p class="small ai-labor-direction-disclosure">以上为这批已采文字的复核构成，只展示篇数；即使补齐正文，也不转成正式日级点。原日级回执保留补文前的缺失；本面板是后来取得文字后的复核层。</p>':''}${typeof run.reason==='string'?`<p class="small"><b>${run.can_publish===true||run.released===true?'发布状态：':'尚未满足：'}</b>${e(run.reason)}</p>`:reasons.length?`<p class="small">${reasons.map(e).join('；')}</p>`:''}${missing.length?`<details><summary>本轮缺失与未满足条件 · ${missing.length}</summary><ul>${missing.map(item=>`<li>${e(typeof item==='string'?item:item.message||item.reason||item.label||'尚有待核项')}</li>`).join('')}</ul></details>`:''}${runId?`<button data-tracking-daily-review="${e(runId)}">核对采集、归属与全部原文 →</button>`:''}${runId&&documents.length?`<details><summary>具体替代命题的方向标注 · ${documents.length} 篇</summary><div class="ai-labor-direction-document-list">${documents.map(document=>`<button data-ai-labor-direction-document="${e(document.id)}" data-ai-labor-direction-run="${e(runId)}"><span>${e(document.title||document.id)}</span><small>${document.has_direction_review?'已有方向复核':'尚未方向复核'} · ${e(aiLaborDirectionStances.find(([key])=>key===document.author_stance)?.[1]||'立场待定')} · ${document.conditional===true?'有明确条件':document.conditional===false?'未表达明确条件':'条件待定'}</small></button>`).join('')}</div></details>`:''}${runId&&run.can_publish===true?`<div class="actions"><button type="button" class="primary" data-ai-labor-direction-release="${e(runId)}">发布本轮方向指标</button><span class="small muted">独立发布，不触发采集或模型调用。</span></div>`:''}</article>`;
  }).join('')}</div>`;
}
function aiLaborDirectionSupplementsHTML(view){
  const rows=aiLaborDirectionArray(view.supplements);if(!rows.length)return '';
  const e=aiLaborDirectionEscape;
  return `<details class="ai-labor-direction-supplements"><summary>补文与时间核验记录 · ${rows.length}</summary><p class="small muted">补取原文、页面时间和实际取得时间分别保留，不改写原采集回执；补文不会把诊断采集变成正式日级采集。</p>${rows.map(row=>`<article><b>${e(row.title||row.document_id||'已保存补文批次')}</b><p class="small">${e(aiLaborDirectionSupplementStatus(row))}<br>补文开始 ${e(aiLaborDirectionTime(row.started_at))} · 完成 ${e(aiLaborDirectionTime(row.completed_at))}</p>${aiLaborDirectionArray(row.documents).map(d=>`<div class="ai-labor-direction-supplement-document"><b>${e(d.title||d.id)}</b><p class="small">已保存文字 ${aiLaborDirectionCount(d.body_chars)} 字 · 来源发表 ${e(aiLaborDirectionPublicationTime(d))}<br>本次可得 ${e(aiLaborDirectionTime(d.available_at))} · ${d.membership==='NONE'?'领域外，保留原文但不加入分母':d.membership==='adjacent_only'?'相邻讨论，仅加入领域分母':d.membership==='target_discussion'?'目标叙事讨论':'归属待核'}</p>${typeof d.id==='string'&&typeof row.source_run_id==='string'?`<button data-ai-labor-direction-document="${e(d.id)}" data-ai-labor-direction-run="${e(row.source_run_id)}">查看补文原文 →</button>`:''}</div>`).join('')}${row.note||row.reason?`<p class="small muted">${e(row.note||row.reason)}</p>`:''}</article>`).join('')}</details>`;
}
function renderAILaborDirection(state=aiLaborDirectionState){
  if(typeof trackingDesk!=='undefined'&&trackingDesk.id!==aiLaborDirectionState.watchId)return '';
  const e=aiLaborDirectionEscape,view=aiLaborDirectionReady(state),loading=state?.loading===true,error=state?.error;
  if(!view)return `<section class="surface ai-labor-direction" id="ai-labor-direction"><div class="section-title"><h2>叙事方向：支持、反驳与条件</h2><button data-ai-labor-direction-refresh ${loading?'disabled':''}>刷新方向复核</button></div><p class="small" role="status">${e(error||'正在读取已保存的方向复核与指标资格…')}</p></section>`;
  const points=aiLaborDirectionArray(view.series?.points).filter(aiLaborDirectionPointValid),validPointCount=points.length;
  const measurement=view.measurement||{},definitions=Object.values(measurement.definitions||{}),gaps=aiLaborDirectionArray(view.series?.gaps);
  return `<section class="surface ai-labor-direction" id="ai-labor-direction"><div class="section-title"><div><h2>叙事方向：支持、反驳与条件</h2><p class="small muted">命题参照：AI会替代人类工作。作者立场和被引述者立场分别保留。</p></div><button data-ai-labor-direction-refresh ${loading?'disabled':''}>${loading?'正在刷新…':'刷新方向复核'}</button></div>${error?`<p class="small notice warm" role="status">${e(error)}；下面保留上次成功读取的记录。</p>`:''}<div class="ai-labor-direction-status" role="status"><strong>有效方向日级点 ${aiLaborDirectionCount(validPointCount)}</strong><span>${validPointCount?'在下方“叙事指标”中切换方向指标，与ETF共用时间轴。':'尚无合格并已发布的方向点；下方曲线留空，不把已复核篇数画成每日值。'}</span></div><p class="small ai-labor-direction-disclosure">支持、反驳、混合、仅转述、立场未明是互斥的作者标签；“附条件”单独标注，可与任何立场同时出现。仅报道他人预测不算作者支持。任务替代、岗位缩减和总就业变化需分别解释；构成上升不直接代表总就业替代叙事强化。</p><details class="ai-labor-direction-definitions"><summary>指标分母、强化与削弱怎么判断</summary><p class="small">讨论占比 T/N 衡量固定样本中替代叙事被讨论的程度；六条方向指标描述目标叙事讨论 T 中，对材料中具体替代命题的作者立场构成及附条件构成。它们不是裁员发生率。</p>${definitions.length?`<dl>${definitions.map(item=>`<dt>${e(item.name||item.id||'指标')}</dt><dd>${e(item.formula||'')} ${e(item.description||item.reason||'')}</dd>`).join('')}</dl>`:''}<p class="small">讨论占比上升只能说明样本中的讨论变多。只有相同清单、定义和分母规则下的连续有效点，才能比较支持与反驳构成；条件改变也要回到原文看适用范围。当前不自动输出“已强化／已削弱”的交易结论。</p><p class="small muted">${e(measurement.scope_note||'曲线使用方向复核发布后的实际可得时间；缺失日、规则改变或集中补审保持断点。正文、时间、归属或标签待定均不能按零填补。')} ${e(measurement.version?'方向测量版本 '+measurement.version:'')}</p></details><details class="ai-labor-direction-history"><summary>已采材料的方向复核构成 · ${aiLaborDirectionArray(view.runs).length} 批</summary>${aiLaborDirectionRunsHTML(view)}</details>${gaps.length?`<details class="ai-labor-direction-gaps"><summary>连续曲线仍缺什么 · ${gaps.length}</summary><ul>${gaps.map(item=>`<li>${e(typeof item==='string'?item:item.reason||item.message||item.label||'本日仍缺合格数据')}</li>`).join('')}</ul></details>`:''}${aiLaborDirectionSupplementsHTML(view)}<p class="small muted">Codex对已存文字的复核仍需独立人工核验；它不认证外部事实、整篇原文完整性、ETF因果影响或预测效果。</p></section>`;
}
function bindAILaborDirection(){
  const root=typeof $==='function'?$('ai-labor-direction'):null;
  if(!root||typeof root.querySelector!=='function')return;
  const button=root.querySelector('[data-ai-labor-direction-refresh]');if(!button)return;
  button.onclick=()=>loadAILaborDirection(aiLaborDirectionState.watchId,typeof trackingDesk==='undefined'?null:trackingDesk.serial);
}
function aiLaborDirectionEditorCurrent(){
  const state=aiLaborDirectionEditor;
  return aiLaborDirectionCurrent(aiLaborDirectionState.watchId,state.scopeSerial)&&typeof $==='function'&&$('dialog')?.open===true&&state.marker&&$('ai-labor-direction-editor')===state.marker;
}
function aiLaborDirectionDraftKey(runId,documentId){return runId+'/'+documentId}
function aiLaborDirectionFingerprint(review){return JSON.stringify(review?Object.fromEntries(['body_hash','author_stance','conditional','condition_text','reason','full_text_read','quotes','speaker','stance_target'].map(key=>[key,review[key]??null])):null)}
function aiLaborDirectionDraft(){const state=aiLaborDirectionEditor;return state.documentId?state.drafts.get(aiLaborDirectionDraftKey(state.runId,state.documentId)):null}
function aiLaborDirectionTakeDraft(value){
  const state=aiLaborDirectionEditor,d=value.document,review=value.existing_review,key=aiLaborDirectionDraftKey(state.runId,state.documentId),old=state.drafts.get(key),fingerprint=aiLaborDirectionFingerprint(review);
  if(old?.dirty){
    if(old.bodyHash!==d.body_hash||old.serverFingerprint!==fingerprint)old.conflict=true;
    else{old.baseRevision=value.revision;old.conflict=false}
    return old;
  }
  const draft={author_stance:review?.author_stance||'',conditional:review?.conditional===true?'true':review?.conditional===false?'false':'unknown',condition_text:review?.condition_text||'',reason:review?.reason||'',speaker:review?.speaker||'',subclaim:review?.stance_target?.subclaim||'',proposition:review?.stance_target?.proposition||'',full_text_read:review?.full_text_read===true,quotes:aiLaborDirectionArray(review?.quotes).map(q=>({...q})),quoteText:'',quoteOccurrence:'',bodyHash:d.body_hash,baseRevision:value.revision,serverFingerprint:fingerprint,dirty:false,conflict:false,version:0};
  state.drafts.set(key,draft);return draft;
}
function aiLaborDirectionReadDraft(){
  const draft=aiLaborDirectionDraft();if(!draft||!$('ai-labor-direction-form'))return draft;
  const fields=['author_stance','conditional','condition_text','reason','speaker','subclaim','proposition','quoteText','quoteOccurrence'];let changed=false;
  for(const key of fields){const input=$('ai-labor-direction-'+key);if(input&&draft[key]!==input.value){draft[key]=input.value;changed=true}}
  const read=$('ai-labor-direction-full-read');if(read&&draft.full_text_read!==read.checked){draft.full_text_read=read.checked;changed=true}
  if(changed){draft.dirty=true;draft.version++}return draft;
}
function aiLaborDirectionQuoteMatches(body,text){
  if(!text)return [];const chars=Array.from(body||''),needle=Array.from(text),matches=[];
  for(let start=0;start<=chars.length-needle.length;start++)if(chars.slice(start,start+needle.length).join('')===text)matches.push({start,end:start+needle.length});
  return matches;
}
function aiLaborDirectionQuoteMatchesHTML(){
  const draft=aiLaborDirectionDraft(),body=aiLaborDirectionEditor.value?.document?.body,e=aiLaborDirectionEscape;
  if(!body)return '<p class="small muted">缺正文，无法保留原文引用。</p>';
  if(!draft?.quoteText)return '<p class="small muted">精确匹配已保存正文；位置按Unicode字符计数，不自动改写引句。</p>';
  const matches=aiLaborDirectionQuoteMatches(body,draft.quoteText);
  if(!matches.length)return '<p class="small notice warm">未找到完全相同的原句，请重新复制正文。</p>';
  if(matches.length===1)return `<p class="small">唯一匹配：${matches[0].start}—${matches[0].end}</p>`;
  return `<label>同句出现${matches.length}次，请选择位置<select id="ai-labor-direction-quoteOccurrence"><option value="">请选择</option>${matches.map(match=>`<option value="${match.start}" ${String(match.start)===draft.quoteOccurrence?'selected':''}>${e(match.start)}—${e(match.end)}</option>`).join('')}</select></label>`;
}
function aiLaborDirectionEditorHTML(){
  const state=aiLaborDirectionEditor,value=state.value,e=aiLaborDirectionEscape,draft=aiLaborDirectionDraft(),d=value?.document;
  if(!d||!draft)return `<div id="ai-labor-direction-editor" role="status">${e(state.error||'正在读取已保存正文和方向标签…')}</div>`;
  const run=aiLaborDirectionArray(aiLaborDirectionState.view?.runs).find(item=>item.run_id===state.runId),nonTarget=typeof d.membership==='string'&&d.membership!=='target_discussion',readonly=run?.released===true||value.released===true||nonTarget,hasBody=typeof d.body==='string'&&d.body.length>0;
  const review=value.existing_review,reviewer=review?.reviewer_kind||review?.reviewer?.kind;
  const provenance=reviewer==='codex_saved_text_review'?'Codex 已存文字复核，尚非独立人工核验':reviewer==='local_user'?'用户保存的方向复核':'尚未保存方向复核';
  const quoteHTML=draft.quotes.map((quote,index)=>`<blockquote>${e(quote.text)}<small>Unicode位置 ${e(quote.start)}—${e(quote.end)}</small>${readonly?'':`<button type="button" data-ai-labor-direction-quote-remove="${index}">移除此处引用</button>`}</blockquote>`).join('');
  const header=`<div id="ai-labor-direction-editor" class="ai-labor-direction-editor"><h3>${e(d.title||d.id)}</h3><p class="small muted">来源发表 ${e(aiLaborDirectionPublicationTime(d))} · 编辑 ${e(aiLaborDirectionTime(d.edited_at))}<br>本项目采集 ${e(aiLaborDirectionTime(d.captured_at))} · 可得 ${e(aiLaborDirectionTime(d.available_at))}<br>${aiLaborDirectionSourceLink(d.source_url)}<br>${e(provenance)} · 方向复核版本 ${e(value.revision)}</p>${aiLaborDirectionRunClass(run)==='diagnostic'?'<p class="notice warm small">诊断采集：可复核这批文字，但不发布为日级方向点。</p>':''}${state.error?`<p class="notice warm small" role="alert">${e(state.error)}</p>`:''}${state.message?`<p class="small" role="status">${e(state.message)}</p>`:''}${draft.conflict?`<div class="notice warm"><b>已保存复核或正文发生变化，手写草稿仍保留</b><p class="small">请先比较当前已保存的判断，不能直接覆盖。</p><p class="small">${e(value.existing_review?.reason||'当前尚无保存的方向复核')}</p><button type="button" data-ai-labor-direction-conflict-server>采用已保存版本，放弃此草稿</button><button type="button" data-ai-labor-direction-conflict-keep>保留草稿，按当前原文重新复核</button></div>`:''}<h4>全部已保存正文</h4><div class="original" id="ai-labor-direction-body">${e(d.body||'正文缺失；无法据此判断没有支持、反驳或条件表达。')}</div><p class="small muted">图片忽略。复核已保存文字，不认证整篇完整性；被引述者预测与作者采用分别判断。任务替代、岗位缩减和总就业变化不能混为同一结论。</p><details><summary>原采集归属和引用</summary><p class="small">${e(value.capture_review?.reason||'尚无归属理由')}</p>${aiLaborDirectionArray(value.capture_review?.quotes).map(quote=>`<blockquote>${e(quote.text)}<small>Unicode位置 ${e(quote.start)}—${e(quote.end)}</small></blockquote>`).join('')}</details>`;
  if(nonTarget)return header+`<div class="notice small">${d.membership==='NONE'?'领域外材料：保留全文和核验记录，不加入本次叙事分子分母。':d.membership==='adjacent_only'?'相邻讨论：保留全文，不加入目标叙事方向构成。':'材料归属尚待核对，暂不编辑方向指标。'}</div><p class="small">${e(review?.reason||'本次补文归属判断待核。')}</p>${quoteHTML}</div>`;
  return header+`<form id="ai-labor-direction-form"><fieldset ${readonly||state.busy?'disabled':''}><legend>这篇材料的具体替代命题与作者立场</legend><div class="ai-labor-direction-form-grid"><label>替代层次<select id="ai-labor-direction-subclaim" required><option value="">请选择</option>${aiLaborDirectionSubclaims.map(([key,name])=>`<option value="${key}" ${draft.subclaim===key?'selected':''}>${e(name)}</option>`).join('')}</select></label><label>作者对这条具体命题的立场<select id="ai-labor-direction-author_stance" required><option value="">请选择</option>${aiLaborDirectionStances.map(([key,name])=>`<option value="${key}" ${draft.author_stance===key?'selected':''}>${e(name)}</option>`).join('')}</select></label></div><label>判断所针对的具体命题<input id="ai-labor-direction-proposition" maxlength="2000" value="${e(draft.proposition)}" placeholder="例如：在人工审批条件下，把部分重复任务交给AI" required></label><label>明确适用条件<select id="ai-labor-direction-conditional"><option value="unknown" ${draft.conditional==='unknown'?'selected':''}>待定，不能按无条件处理</option><option value="true" ${draft.conditional==='true'?'selected':''}>有明确条件</option><option value="false" ${draft.conditional==='false'?'selected':''}>已读全文，未表达明确条件</option></select></label><label>条件原意（期限另行理解，不自动视为条件）<input id="ai-labor-direction-condition_text" maxlength="2000" value="${e(draft.condition_text)}" placeholder="未明确可留空；有条件时说明适用边界"></label><label>作者／被引述者及归属说明<input id="ai-labor-direction-speaker" maxlength="2000" value="${e(draft.speaker)}" placeholder="未明确可留空"></label><label>判断理由<textarea id="ai-labor-direction-reason" maxlength="4000" required>${e(draft.reason)}</textarea></label><label class="ai-labor-direction-checkbox"><input type="checkbox" id="ai-labor-direction-full-read" ${draft.full_text_read?'checked':''} ${hasBody?'':'disabled'}>我已读完全部已保存文字，区分作者与引述者后作出判断</label><h4>本次方向判断的原文依据</h4>${quoteHTML||'<p class="small muted">尚无方向引用；原采集引用不会自动当作本次方向判断。</p>'}${readonly?'':`<label>粘贴完全相同的原句<textarea id="ai-labor-direction-quoteText" maxlength="8000" ${hasBody?'':'disabled'}>${e(draft.quoteText)}</textarea></label><div id="ai-labor-direction-quote-matches">${aiLaborDirectionQuoteMatchesHTML()}</div><button type="button" data-ai-labor-direction-quote-add ${hasBody?'':'disabled'}>保留这处引用</button><div class="actions"><button class="primary" type="submit" ${state.busy||draft.conflict||!hasBody?'disabled':''}>${state.busy?'正在保存…':'保存这篇方向复核'}</button><span class="small muted">${draft.dirty?'手写草稿尚未保存。':'保存与发布分别执行。'}保存不会采集、调用模型或发布曲线。</span></div>`}</fieldset></form></div>`;
}
function aiLaborDirectionShowEditor(){
  modal('具体替代命题 · 方向复核',aiLaborDirectionEditorHTML());aiLaborDirectionEditor.marker=$('ai-labor-direction-editor');aiLaborDirectionBindEditor();
}
function aiLaborDirectionCheckDocument(value,runId,documentId){
  if(value?.watch_id!==aiLaborDirectionState.watchId||value.run_id!==runId||value.document?.id!==documentId||!Number.isInteger(value.revision)||value.revision<0)throw Error('返回的原文身份或方向复核版本不匹配，请重新打开；草稿保留。');
  return value;
}
async function openAILaborDirectionDocument(runId,documentId){
  if(!aiLaborDirectionCurrent(aiLaborDirectionState.watchId,typeof trackingDesk==='undefined'?null:trackingDesk.serial))return;
  const run=aiLaborDirectionArray(aiLaborDirectionState.view?.runs).find(item=>item.run_id===runId);
  if(!run||!aiLaborDirectionArray(run.documents).some(d=>d.id===documentId))throw Error('请从已保存的目标讨论或补文记录打开原文。');
  aiLaborDirectionReadDraft();
  const state=aiLaborDirectionEditor,serial=++state.serial;state.scopeSerial=trackingDesk.serial;state.runId=runId;state.documentId=documentId;state.value=null;state.loading=true;state.busy=false;state.error=null;state.message=null;
  aiLaborDirectionShowEditor();const marker=state.marker,current=()=>serial===state.serial&&state.runId===runId&&state.documentId===documentId&&state.marker===marker&&aiLaborDirectionEditorCurrent();
  try{const result=await api('/api/tracking/ai-labor/direction/document',{id:aiLaborDirectionState.watchId,run_id:runId,document_id:documentId});if(!current())return;state.value=aiLaborDirectionCheckDocument(result,runId,documentId);aiLaborDirectionTakeDraft(state.value);state.loading=false;aiLaborDirectionShowEditor()}
  catch(error){if(current()){state.loading=false;state.error=error?.message||'方向复核暂不可读。';aiLaborDirectionShowEditor()}}
}
function aiLaborDirectionBindEditor(){
  const form=$('ai-labor-direction-form');if(!form)return;
  form.oninput=event=>{aiLaborDirectionReadDraft();if(event.target?.id==='ai-labor-direction-quoteText'){const draft=aiLaborDirectionDraft();draft.quoteOccurrence='';const matches=$('ai-labor-direction-quote-matches');if(matches)matches.innerHTML=aiLaborDirectionQuoteMatchesHTML()}};
  form.onchange=()=>aiLaborDirectionReadDraft();
  form.onsubmit=async event=>{event.preventDefault();try{await saveAILaborDirectionDocument()}catch(error){if(aiLaborDirectionEditorCurrent()){aiLaborDirectionEditor.error=error.message;aiLaborDirectionShowEditor()}}};
}
function aiLaborDirectionAddQuote(){
  if(!aiLaborDirectionEditorCurrent()||aiLaborDirectionEditor.busy)return;const draft=aiLaborDirectionReadDraft(),body=aiLaborDirectionEditor.value?.document?.body;
  if(!draft||!body)throw Error('正文缺失，无法添加方向引用。');
  const matches=aiLaborDirectionQuoteMatches(body,draft.quoteText),match=matches.length===1?matches[0]:matches.find(item=>String(item.start)===draft.quoteOccurrence);
  if(!match)throw Error(matches.length?'同句出现多次，请明确选择原文位置。':'引句不在已保存正文中，不能创建引用。');
  if(match.end-match.start>8000)throw Error('每处引用最多8000个Unicode字符，请缩短到判断所需原句。');
  if(!draft.quotes.some(quote=>quote.start===match.start&&quote.end===match.end&&quote.body_hash===draft.bodyHash)){if(draft.quotes.length>=20)throw Error('每篇最多保留20处方向引用。');draft.quotes.push({...match,text:draft.quoteText,body_hash:draft.bodyHash})}
  draft.quoteText='';draft.quoteOccurrence='';draft.dirty=true;draft.version++;aiLaborDirectionShowEditor();
}
function aiLaborDirectionResolveConflict(keep){
  if(!aiLaborDirectionEditorCurrent()||aiLaborDirectionEditor.busy)return;const state=aiLaborDirectionEditor,draft=aiLaborDirectionDraft();if(!draft?.conflict)return;
  if(keep){draft.bodyHash=state.value.document.body_hash;draft.baseRevision=state.value.revision;draft.serverFingerprint=aiLaborDirectionFingerprint(state.value.existing_review);draft.conflict=false;draft.full_text_read=false;draft.quotes=[];draft.quoteText='';draft.quoteOccurrence='';draft.dirty=true;draft.version++;state.message='已保留手写判断；请对照当前原文重新阅读、重新定位引用，再保存。'}
  else{state.drafts.delete(aiLaborDirectionDraftKey(state.runId,state.documentId));aiLaborDirectionTakeDraft(state.value);state.message='已由你明确放弃此草稿，采用当前已保存方向复核。'}
  aiLaborDirectionShowEditor();
}
async function saveAILaborDirectionDocument(){
  const state=aiLaborDirectionEditor;if(!aiLaborDirectionEditorCurrent()||state.busy)return;
  const draft=aiLaborDirectionReadDraft(),document=state.value?.document,run=aiLaborDirectionArray(aiLaborDirectionState.view?.runs).find(item=>item.run_id===state.runId);
  if(!draft||!document||run?.released===true||state.value?.released===true||(typeof document.membership==='string'&&document.membership!=='target_discussion'))return;
  if(draft.conflict||draft.baseRevision!==state.value.revision)throw Error('方向复核已改变，请先处理草稿冲突。');
  if(!document.body||draft.bodyHash!==document.body_hash)throw Error('正文缺失或校验值已改变，不能保存方向判断。');
  if(!aiLaborDirectionStances.some(([key])=>key===draft.author_stance)||!aiLaborDirectionSubclaims.some(([key])=>key===draft.subclaim)||!draft.proposition.trim())throw Error('请明确替代层次、具体命题和作者立场。');
  if(!draft.full_text_read||!draft.reason.trim()||!draft.quotes.length)throw Error('请读完已保存全文，填写判断理由并保留原文引用。');
  if(draft.conditional==='true'&&!draft.condition_text.trim())throw Error('已标注有明确条件，请说明条件原意。');
  const review={body_hash:draft.bodyHash,author_stance:draft.author_stance,conditional:draft.conditional==='true'?true:draft.conditional==='false'?false:null,condition_text:draft.condition_text.trim()||null,reason:draft.reason.trim(),full_text_read:draft.full_text_read,quotes:draft.quotes.map(quote=>({...quote})),speaker:draft.speaker.trim()||null,stance_target:{subclaim:draft.subclaim,proposition:draft.proposition.trim()}},runId=state.runId,documentId=state.documentId,serial=state.serial,version=draft.version;
  state.busy=true;state.error=null;state.message='正在保留新的方向复核版本…';aiLaborDirectionShowEditor();const marker=state.marker;
  const current=()=>serial===state.serial&&state.runId===runId&&state.documentId===documentId&&state.marker===marker&&aiLaborDirectionEditorCurrent();
  try{const result=await api('/api/tracking/ai-labor/direction/save',{id:aiLaborDirectionState.watchId,run_id:runId,document_id:documentId,expected_revision:draft.baseRevision,review});if(!current())return;state.value=aiLaborDirectionCheckDocument(result,runId,documentId);draft.baseRevision=result.revision;draft.serverFingerprint=aiLaborDirectionFingerprint(result.existing_review);draft.conflict=false;if(draft.version===version)draft.dirty=false;state.message=draft.dirty?'已保存提交版本，后续手写修改仍为草稿。':'方向复核已保存；尚未发布为曲线点。';await loadAILaborDirection(aiLaborDirectionState.watchId,state.scopeSerial)}
  catch(error){if(current())state.error=error?.message||'保存未完成，草稿保留。'}
  finally{if(serial===state.serial){state.busy=false;if(aiLaborDirectionEditorCurrent())aiLaborDirectionShowEditor()}}
}
async function releaseAILaborDirection(runId){
  const scopeSerial=typeof trackingDesk==='undefined'?null:trackingDesk.serial;if(!aiLaborDirectionCurrent(aiLaborDirectionState.watchId,scopeSerial)||aiLaborDirectionEditor.busy)return;
  const run=aiLaborDirectionArray(aiLaborDirectionState.view?.runs).find(item=>item.run_id===runId);
  if(!run||run.can_publish!==true||run.released===true||aiLaborDirectionRunClass(run)!=='daily'||!Number.isInteger(run.review_revision))return;
  if([...aiLaborDirectionEditor.drafts.entries()].some(([key,draft])=>key.startsWith(runId+'/')&&draft.dirty))throw Error('这轮仍有未保存方向草稿，请先保存后再发布。');
  aiLaborDirectionEditor.busy=true;aiLaborDirectionState.error=null;
  try{const result=await api('/api/tracking/ai-labor/direction/release',{id:aiLaborDirectionState.watchId,run_id:runId,expected_revision:run.review_revision});if(!aiLaborDirectionCurrent(aiLaborDirectionState.watchId,scopeSerial))return;if(result?.watch_id!==aiLaborDirectionState.watchId)throw Error('发布返回的叙事身份不匹配，请刷新记录。');aiLaborDirectionState.view=result}
  catch(error){if(aiLaborDirectionCurrent(aiLaborDirectionState.watchId,scopeSerial))aiLaborDirectionState.error=error?.message||'方向发布未完成，请刷新本机记录。'}
  finally{aiLaborDirectionEditor.busy=false;if(aiLaborDirectionCurrent(aiLaborDirectionState.watchId,scopeSerial)&&typeof render==='function')render()}
}
if(typeof document!=='undefined')document.addEventListener('click',async event=>{
  if(typeof page==='undefined'||page!=='tracking')return;
  try{
    const button=event.target.closest?.('[data-ai-labor-direction-document]');if(button){await openAILaborDirectionDocument(button.dataset.aiLaborDirectionRun,button.dataset.aiLaborDirectionDocument);return}
    if(event.target.closest?.('[data-ai-labor-direction-quote-add]')){aiLaborDirectionAddQuote();return}
    const remove=event.target.closest?.('[data-ai-labor-direction-quote-remove]');if(remove){const draft=aiLaborDirectionReadDraft(),index=Number(remove.dataset.aiLaborDirectionQuoteRemove);if(aiLaborDirectionEditorCurrent()&&!aiLaborDirectionEditor.busy&&draft&&Number.isInteger(index)&&index>=0&&index<draft.quotes.length){draft.quotes.splice(index,1);draft.dirty=true;draft.version++;aiLaborDirectionShowEditor()}return}
    if(event.target.closest?.('[data-ai-labor-direction-conflict-server]')){aiLaborDirectionResolveConflict(false);return}
    if(event.target.closest?.('[data-ai-labor-direction-conflict-keep]')){aiLaborDirectionResolveConflict(true);return}
    const release=event.target.closest?.('[data-ai-labor-direction-release]');if(release)await releaseAILaborDirection(release.dataset.aiLaborDirectionRelease);
  }catch(error){if(aiLaborDirectionEditorCurrent()){aiLaborDirectionEditor.error=error.message;aiLaborDirectionShowEditor()}else if(typeof notice==='function')notice(error.message,true)}
});
