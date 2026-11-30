'use strict';
const comparisonLabels={support:'支持',oppose:'反对',report:'转述',mixed:'混合',undetermined:'无法判断'};
const comparisonFields={target:'比较对象',variable:'结果变量',condition:'适用条件',horizon:'预期／解释期限'};
const comparisonDesk={id:null,serial:0,trackingSerial:null,view:null,error:null,busy:false,profiles:new Map(),historical:null,changes:null,readerSerial:0,panel:'platforms',filter:{platform:'all',label:'all'},limit:12,setupOpen:false};
function sameStanceOriginal(original,source){
  const saved=original?.source;
  return Boolean(saved?.scanId&&saved.bodyHash&&saved.watchId===source.watchId&&saved.scanId===source.scanId&&
    saved.evidenceId===source.evidenceId&&saved.bodyHash===source.bodyHash);
}
async function readStanceOriginal(source,cached=null){
  if(sameStanceOriginal(cached,source))return cached;
  const {watchId,scanId,evidenceId,bodyHash}=source;
  const result=await api('/api/tracking/document',{id:watchId,scan_id:scanId,evidence_id:evidenceId});
  const doc=result.document;
  if(result.watch_id!==watchId||doc?.id!==evidenceId||doc.body_hash!==bodyHash||
    (scanId&&result.scan_id!==scanId)||typeof doc.body!=='string'){
    throw Error('原文身份或版本发生变化，请刷新。');
  }
  return {source,doc,drafts:new Map()};
}
function stanceQuoteSpan(body,quote){
  const at=body.indexOf(quote);
  if(!quote||at<0||body.indexOf(quote,at+1)>=0){
    throw Error('引用须在原文中唯一出现，请保留原换行或补充上下文。');
  }
  const start=[...body.slice(0,at)].length;
  return {quote,start,end:start+[...quote].length};
}
function presentStanceReview(options){
  const {original,prefix,title,scope,history='',fields,extra='',quote='',quoteLimit,submitLabel,
    current,save,afterSave,alternatives=[],draftKey,openOriginal=false}=options;
  const doc=original.doc,formId=prefix==='position'?'position-form':'comparison-review-form';
  modal(title,`<h3>${esc(doc.title||'已存原文')}</h3>${alternatives.length?`<nav class="actions" aria-label="切换复核口径">${alternatives.map((item,index)=>`<button type="button" class="subtle" data-stance-review-switch="${index}">${esc(item.label)}</button>`).join('')}</nav>`:''}
    ${scope}<details id="stance-original-details" ${openOriginal?'open':''}><summary>阅读已存原文</summary><div class="original comparison-body" id="stance-review-original">${esc(doc.body)}</div></details>${history}
    <form id="${formId}">${fields}<label for="${prefix}-quote">原文引文（保留原始换行）</label><textarea id="${prefix}-quote" maxlength="${quoteLimit}" required>${esc(quote)}</textarea>
    <label for="${prefix}-reason">复核理由</label><textarea id="${prefix}-reason" maxlength="1000" required placeholder="说明表达主体、条件与期限"></textarea>${extra}
    <div class="actions"><button type="submit" class="primary">${submitLabel}</button></div><p id="${prefix}-review-error" role="alert"></p></form>`);
  const form=$(formId),submit=form.querySelector('button[type="submit"]');
  const inputs=[...form.querySelectorAll('input[id],select[id],textarea[id]')];
  const owns=()=>Boolean($('dialog')?.open&&$(formId)===form);
  const saved=original.drafts.get(draftKey);
  if(saved)for(const input of inputs){
    if(saved.has(input.id))input[input.type==='checkbox'?'checked':'value']=saved.get(input.id);
  }
  $('dialog-body')?.querySelectorAll('[data-stance-review-switch]').forEach(button=>{
    button.onclick=guarded(async()=>{
      if(!owns()||submit.disabled)return;
      original.drafts.set(draftKey,new Map(inputs.map(input=>[input.id,input[input.type==='checkbox'?'checked':'value']])));
      await alternatives[Number(button.dataset.stanceReviewSwitch)].open();
    });
  });
  form.onsubmit=async event=>{
    event.preventDefault();
    if(!owns()||submit.disabled)return;
    const error=$(`${prefix}-review-error`);
    error.textContent='';
    try{
      if(!current())throw Error('原文或复核范围已变化，请重新打开。');
      const span=stanceQuoteSpan(doc.body,$(`${prefix}-quote`).value);
      submit.disabled=true;
      const result=await save(span,$(`${prefix}-reason`).value);
      original.drafts.delete(draftKey);
      if(owns())$('dialog').close();
      await afterSave(result);
    }catch(err){
      if(owns())error.textContent=err.message;
      else if(submit.disabled)notice(err.message,true);
    }finally{
      if(owns())submit.disabled=false;
    }
  };
}
function comparisonCurrent(id,serial){
  return page==='tracking'&&trackingDesk.id===id&&comparisonDesk.id===id&&comparisonDesk.serial===serial&&
    (comparisonDesk.trackingSerial===null||trackingDesk.serial===comparisonDesk.trackingSerial);
}
function comparisonProfileKey(id){const watch=trackingDesk.view?.watch;return id+'@'+(watch?.id===id?watch.revision:'unresolved');}
function comparisonProfile(id){
  const key=comparisonProfileKey(id);
  if(!comparisonDesk.profiles.has(key)){
    const profile={target:'',variable:'',condition:'',horizon:'',start:'',end:''};
    try{const saved=JSON.parse(sessionStorage.getItem('narrative-comparison-scope-v1:'+key)||'null');if(saved&&Object.keys(profile).every(k=>typeof saved[k]==='string'&&saved[k].length<=(k==='start'||k==='end'?10:300))&&['start','end'].every(k=>!saved[k]||/^\d{4}-\d{2}-\d{2}$/.test(saved[k])))Object.assign(profile,Object.fromEntries(Object.keys(profile).map(k=>[k,saved[k]])));}catch{}
    comparisonDesk.profiles.set(key,profile);
  }
  return comparisonDesk.profiles.get(key);
}
function comparisonRememberProfile(id){try{sessionStorage.setItem('narrative-comparison-scope-v1:'+comparisonProfileKey(id),JSON.stringify(comparisonProfile(id)));}catch{}}
function comparisonArgs(id){const p=comparisonProfile(id),values=Object.keys(comparisonFields).map(k=>p[k].trim());if(values.some(Boolean)&&!values.every(Boolean))throw Error('请完整填写对象、变量、条件与期限。');if(Boolean(p.start)!==Boolean(p.end))throw Error('请同时填写观察窗起止日期。');return {id,scope:values.every(Boolean)?Object.fromEntries(Object.keys(comparisonFields).map(k=>[k,p[k].trim()])):null,window:p.start&&p.end?{start:p.start+'T00:00:00+08:00',end:p.end+'T00:00:00+08:00'}:null};}
async function loadNarrativeComparison(id,trackingSerial){
  const changed=comparisonDesk.id!==id;if(changed){comparisonDesk.filter={platform:'all',label:'all'};comparisonDesk.limit=12;comparisonDesk.panel='platforms';comparisonDesk.setupOpen=false;comparisonDesk.historyPair=null;}
  const serial=++comparisonDesk.serial;comparisonDesk.id=id;comparisonDesk.trackingSerial=trackingSerial;comparisonDesk.view=null;comparisonDesk.historical=null;comparisonDesk.changes=null;comparisonDesk.error=null;comparisonDesk.busy=true;
  const requestedProfile={...comparisonProfile(id)};
  try{const result=await api('/api/comparison/view',comparisonArgs(id));if(!comparisonCurrent(id,serial)||trackingSerial!==trackingDesk.serial)return;if(result.watch_id!==id)throw Error('对照结果与当前叙事不匹配。');comparisonDesk.view=result;if(Object.keys(requestedProfile).every(k=>requestedProfile[k]===comparisonProfile(id)[k]))comparisonRememberProfile(id);}
  catch(error){if(comparisonCurrent(id,serial))comparisonDesk.error=error.message;}
  finally{if(comparisonDesk.serial===serial)comparisonDesk.busy=false;}
}
function comparisonSummary(v){if(typeof insightOverview==='function')return insightOverview(v);if(comparisonDesk.id!==v.watch.id)return '';const data=comparisonDesk.view;if(!data)return `<section class="surface comparison-summary"><h2>各平台怎么看</h2><p>${esc(comparisonDesk.error||'正在读取已保存材料…')}</p></section>`;const active=data.platforms.filter(p=>p.saved_records),reviewed=active.reduce((n,p)=>n+p.reviewed_bodies,0);return `<section class="surface comparison-summary"><div class="section-title"><h2>各平台怎么看</h2><button data-comparison-open>查看平台对照与原文 →</button></div><p>${active.length}个平台有相关已存文本 · ${reviewed}份去重正文已有作者立场复核</p><p class="small muted">${active.length?'按平台分别查看支持、反对与转述；旧的叙事关联标签不会自动转换为立场。':'当前没有相关已存文本，不能据此认定无人讨论。'}</p></section>`;}
function comparisonRender(v){
  if(typeof insightWorkspace==='function')return insightWorkspace(v);
  if(comparisonDesk.id!==v.watch.id)return '';
  const state=comparisonDesk,data=state.historical||state.view,p=comparisonProfile(v.watch.id),historical=!!state.historical;
  const inputs=Object.entries(comparisonFields).map(([k,label])=>`<label>${label}<input data-comparison-field="${k}" maxlength="300" value="${esc(p[k])}" placeholder="${k==='condition'?'明确无附加条件时也请写明':k==='horizon'?'例如未来一年；未知请明确填写':'与当前叙事对应'}"></label>`).join('');
  const controls=`<details class="comparison-setup"><summary>设置比较范围与观察窗口</summary><p class="small muted">同对象、同变量、同条件和期限才可以比较。时间窗采用北京时间，截止日期不包含当天；旧文后来补采不会回填为当时可得。</p><div class="comparison-form">${inputs}<label>发表窗口起始日<input type="date" data-comparison-field="start" value="${esc(p.start)}"></label><label>截止日 不含当天<input type="date" data-comparison-field="end" value="${esc(p.end)}"></label></div><button data-comparison-apply ${state.busy?'disabled':''}>应用到当前样本</button></details>`;
  if(!data)return `<section class="surface comparison-panel"><h2>跨平台主张对照</h2>${controls}<p role="status">${esc(state.error||'正在读取本机记录…')}</p></section>`;
  const total=data.platforms.reduce((n,p)=>n+p.unique_bodies,0),reviewed=data.platforms.reduce((n,p)=>n+p.reviewed_bodies,0);
  const cards=data.platforms.map(platform=>{
    const rows=platform.units.map(u=>{const labels=u.label?comparisonLabels[u.label]:'待复核';return `<details class="comparison-unit"><summary><span class="comparison-tag ${u.label||'pending'}">${labels}</span> ${esc(u.title)}${u.source_records>1?' · 同文'+u.source_records+'条':''}</summary>${u.conflicting_reviews?'<p class="notice warm">同文复核冲突，保留各判断；暂不用于方向比较。</p>':''}${u.reviews.map(r=>`<blockquote>${esc(r.quote.text)}<small>${r.perspective==='author'?'作者立场':'被引说话人立场'} · ${comparisonLabels[r.label]} · ${esc(r.reason)}<br>复核时间 ${esc(r.recorded_at)} · 当前样本标注，非独立金标准</small></blockquote>`).join('')||'<p class="small muted">尚无绑定这组比较范围的立场复核。</p>'}${u.evidence_ids.map(id=>`<button data-comparison-read="${esc(id)}">阅读原文${u.evidence_ids.length>1?' '+esc(id.slice(-6)):''}</button>${!historical&&!data.definition_stale?` <button data-comparison-review="${esc(id)}">核对主张立场</button>`:''}`).join(' ')}</details>`;}).join('');
    const countButtons=Object.entries(comparisonLabels).map(([key,label])=>`<span class="comparison-count ${key}">${label} <b>${platform.counts[key]}</b></span>`).join('');
    return `<article class="comparison-platform"><div class="section-title"><h3>${esc(platform.label)}</h3><span class="chip">${platform.saved_records?'已有样本':'未见关联已存正文'}</span></div><p class="small muted">已存 ${platform.saved_records} 条 · 窗内去重正文 ${platform.unique_bodies} 份 · 已复核 ${platform.reviewed_bodies} · 待复核 ${platform.pending_bodies}<br>已知作者 ${platform.known_authors} · 作者身份缺失 ${platform.author_identity_missing_records} 条 · 正文完整性待核 ${platform.incomplete_bodies} 份</p><div class="comparison-counts">${countButtons}</div><p>方向明确文本支持份额：<strong>${platform.support_share===null?'—':(platform.support_share*100).toFixed(1)+'%'}</strong> <span class="small muted">分母 ${platform.directional_denominator}，不含转述与混合</span></p>${platform.share_blockers.length?`<details><summary>为什么暂不比较</summary><p class="small muted">${platform.share_blockers.map(esc).join('；')}。</p></details>`:''}<p class="small muted">窗外 ${platform.outside_window_records} · 时间未知 ${platform.unknown_time_records} · 窗口内不可得 ${platform.not_available_in_window}<br>最近保存 ${esc(platform.last_saved_at||'未知')} · 渠道实时状态未检测</p>${rows||'<p class="small muted">缺失不代表零讨论。扫描现有材料或补充来源后，再读取本机记录。</p>'}</article>`;
  }).join('');
  const history=(state.view?.history||[]),hist=history.map(s=>`<button data-comparison-history="${esc(s.id)}">${esc(s.recorded_at)} · 定义 v${s.definition_revision}</button>`).join('');
  return `<section class="surface comparison-panel"><div class="section-title"><div><h2>跨平台主张对照</h2><p class="small muted">${historical?'历史冻结快照':'当前已存样本'} · ${total}份平台内去重正文 · ${reviewed}份作者立场复核</p></div><button data-comparison-save ${state.busy||historical||data.definition_stale?'disabled':''}>保存观察快照</button></div>${state.error?`<p class="notice warm" role="alert">${esc(state.error)}</p>`:''}<p class="notice">样本描述，不代表全平台情绪或投资者人数。A／S／G保持原有资格门槛。${data.definition_stale?'当前定义已变化，请重新扫描并复核。':''}</p>${historical?`<p>保存时间 ${esc(data.recorded_at)} · 定义 v${data.definition_revision} <button data-comparison-current>返回当前样本</button></p>`:controls}<p class="small muted">比较对象 ${esc(data.scope?.target||'未设置')} · 变量 ${esc(data.scope?.variable||'未设置')} · 条件 ${esc(data.scope?.condition||'未设置')} · 期限 ${esc(data.scope?.horizon||'未设置')}<br>观察窗口 ${data.window?esc(data.window.start)+' 至 '+esc(data.window.end)+'（不含结束时点）':'全部关联已存材料，尚未指定可比时间窗'}</p><div class="comparison-grid">${cards}</div><div class="comparison-divergence"><b>平台间支持份额差距 ${data.divergence===null?'—':(data.divergence*100).toFixed(1)+' 个百分点'}</b><p class="small muted">${data.divergence===null?'至少需要两个满足比较条件的平台。':'仅比较这批可用样本：'+data.divergence_platforms.map(esc).join('、')+'；不套用强弱分档阈值。'} 不把“长期盈利改善”与“短期股价回调”自动判作矛盾。</p></div>${data.source_gaps?.length?`<details><summary>本次材料范围的来源缺口</summary><pre>${esc(JSON.stringify(data.source_gaps,null,2))}</pre></details>`:''}<details class="comparison-history"><summary>已保存观察快照 ${history.length}</summary>${hist||'<p class="small muted">尚未保存快照。</p>'}${history.length>=2?'<button data-comparison-diff>核对最近两次变化</button>':''}${state.changes?`<p>已存条目变化 ${state.changes.sample_changes.saved_records} · 去重正文变化 ${state.changes.sample_changes.unique_bodies} · 已复核变化 ${state.changes.sample_changes.reviewed_bodies}</p><p class="small muted">${state.changes.reasons.map(esc).join('；')}。不据此判定情绪转向或生命周期变化。</p>`:''}</details></section>`;
}
function comparisonStanceScope(id,data){
  const args=comparisonArgs(id);
  if(!args.scope)throw Error('请先填写并应用比较对象、变量、条件和期限。');
  const sameWindow=args.window?data.window&&['start','end'].every(key=>Date.parse(args.window[key])===Date.parse(data.window[key])):!data.window;
  if(!sameWindow||Object.keys(comparisonFields).some(key=>args.scope[key]!==data.scope?.[key])){
    throw Error('比较设定已编辑，请先应用到当前样本。');
  }
  return args;
}
function comparisonStanceAlternative(original){
  const source=original.source,data=comparisonDesk.view;
  if(!source||!data||comparisonDesk.historical||!comparisonCurrent(source.watchId,comparisonDesk.serial)||data.definition_stale)return [];
  const evidence=data.evidence.find(item=>item.id===source.evidenceId);
  if(!sameStanceOriginal(original,{watchId:data.watch_id,scanId:data.scan_id,evidenceId:evidence?.id,bodyHash:evidence?.body_hash})||
    !data.platforms.some(platform=>platform.units.some(unit=>unit.evidence_ids.includes(evidence.id))))return [];
  try{comparisonStanceScope(source.watchId,data)}catch{return []}
  return [{label:'跨平台主张立场',open:()=>comparisonRead(evidence.id,true,original)}];
}
function presentComparisonStance(original,data,scope,current){
  const {watchId:id,evidenceId}=original.source;
  const {doc}=original;
  const previous=data.platforms.flatMap(platform=>platform.units).flatMap(unit=>unit.reviews).find(review=>review.evidence_id===evidenceId);
  const history=previous?`<details><summary>当前范围的已保存复核</summary><div class="scope-note">
    <p>${previous.perspective==='author'?'作者立场':'被引说话人立场'} · ${esc(comparisonLabels[previous.label])} · ${esc(previous.recorded_at)}</p>
    <p>${esc(previous.reason)}</p><blockquote>${esc(previous.quote?.text)}</blockquote></div></details>`:'';
  presentStanceReview({
    original,prefix:'comparison',title:'核对主张立场',draftKey:'comparison:'+data.token,openOriginal:true,
    scope:`<p class="small muted">发表 ${esc(doc.published_at||'未知')} · 项目可得 ${esc(doc.available_at||'未知')}<br>
      比较对象 ${esc(scope.scope.target)} · 变量 ${esc(scope.scope.variable)} · 条件 ${esc(scope.scope.condition)} · 期限 ${esc(scope.scope.horizon)}<br>
      观察窗口 ${data.window?esc(data.window.start)+' 至 '+esc(data.window.end)+'（不含结束时点）':'全部关联已存材料'}</p>`,
    history,fields:`<label>表达主体<select id="comparison-perspective"><option value="author">本文作者对这条主张的立场</option><option value="attributed_speaker">仅被引说话人的立场</option></select></label>
      <label>立场<select id="comparison-label">${Object.entries(comparisonLabels).map(([key,label])=>`<option value="${key}" ${key==='undetermined'?'selected':''}>${label}</option>`).join('')}</select></label>`,
    extra:'<p class="small muted">仅被引说话人的意见不计为作者支持。标注只用于当前样本。</p>',
    quoteLimit:5000,submitLabel:'保存立场复核',current,
    alternatives:typeof trackingStanceAlternatives==='function'?trackingStanceAlternatives(original):[],
    save:async({quote,start,end},reason)=>{
      const refreshed=await api('/api/comparison/review',{...scope,evidence_id:evidenceId,expected_token:data.token,
        label:$('comparison-label').value,perspective:$('comparison-perspective').value,quote:{start,end,text:quote},reason});
      if(refreshed.watch_id!==id)throw Error('复核回执身份不匹配。');
      return refreshed;
    },
    afterSave:refreshed=>{
      if(!current())return;
      comparisonDesk.view=refreshed;
      render();
    }
  });
}
async function comparisonRead(evidenceId,review=false,cached=null){
  const id=comparisonDesk.id,serial=comparisonDesk.serial,reader=++comparisonDesk.readerSerial;
  const historical=comparisonDesk.historical,data=historical||comparisonDesk.view;
  const evidence=data?.evidence.find(item=>item.id===evidenceId);
  if(!evidence)throw Error('请选择本次对照中的原文。');
  if(review&&historical)throw Error('历史快照只读，请返回当前样本核对。');
  const scope=review===true?comparisonStanceScope(id,data):null;
  const current=()=>comparisonCurrent(id,serial)&&reader===comparisonDesk.readerSerial&&
    (comparisonDesk.historical||comparisonDesk.view)===data;
  modal('读取原文','<p id="comparison-reader-loading" role="status">正在校验已保存原文…</p>');
  const marker=$('comparison-reader-loading');
  try{
    const proof=review===true?await readStanceOriginal({watchId:id,scanId:data.scan_id,evidenceId,bodyHash:evidence.body_hash},cached):null;
    const result=proof?null:await api(historical?'/api/comparison/document':'/api/tracking/document',
      historical?{id,snapshot_id:data.id,evidence_id:evidenceId}:{id,scan_id:data.scan_id,evidence_id:evidenceId});
    if(!current()||!$('dialog')?.open||$('comparison-reader-loading')!==marker)return;
    if(proof){presentComparisonStance(proof,data,scope,current);return}
    const doc=result.document;
    if(result.watch_id!==id||doc.id!==evidenceId||doc.body_hash!==evidence.body_hash)throw Error('原文身份或版本发生变化，请刷新。');
    if(review==='affect'){insightReviewAffect(doc,data,id,serial,reader);return;}
    globalThis.narrativeTrackingReader=doc.platform==='personal_note'?null:{...doc,selection:{kind:'tracking',id,evidence_id:evidenceId,scan_id:data.scan_id}};
    presentNarrativeTrackingDocument(doc);
  }catch(error){
    if(current()&&$('dialog')?.open&&$('comparison-reader-loading')===marker)modal('原文暂不可读',`<p role="alert">${esc(error.message)}</p>`);
  }
}
document.addEventListener('input',e=>{const field=e.target.closest?.('[data-comparison-field]');if(field&&page==='tracking'&&comparisonDesk.id===trackingDesk.id)comparisonProfile(comparisonDesk.id)[field.dataset.comparisonField]=field.value;});
document.addEventListener('click',guarded(async e=>{
  if(page!=='tracking'||!trackingDesk.id)return;
  const target=e.target.closest?.('[data-comparison-open],[data-comparison-retry],[data-comparison-apply],[data-comparison-save],[data-comparison-read],[data-comparison-review],[data-comparison-history],[data-comparison-current],[data-comparison-diff]');
  if(!target)return;
  if(target.hasAttribute('data-comparison-open')){
    if(comparisonDesk.id===trackingDesk.id){
      if(comparisonDesk.historical)comparisonDesk.readerSerial++;
      comparisonDesk.historical=null;
      comparisonDesk.panel='platforms';
    }
    if(typeof openTrackingComparison==='function')openTrackingComparison();
    else{trackingDesk.tab='evidence';render()}
    return;
  }
  if(target.hasAttribute('data-comparison-retry')){await ensureTrackingComparison({retry:true});return;}
  if(comparisonDesk.id!==trackingDesk.id)return;
  const id=comparisonDesk.id,serial=comparisonDesk.serial;
  if(!comparisonCurrent(id,serial))return;
  if(target.hasAttribute('data-comparison-read'))return comparisonRead(target.dataset.comparisonRead);
  if(target.hasAttribute('data-comparison-review'))return comparisonRead(target.dataset.comparisonReview,true);
  if(comparisonDesk.busy)return;
  if(target.hasAttribute('data-comparison-apply')){await loadNarrativeComparison(id,trackingDesk.serial);if(trackingDesk.id===id&&page==='tracking')render();return;}
  if(target.hasAttribute('data-comparison-current')){comparisonDesk.historical=null;comparisonDesk.readerSerial++;render();return;}
  comparisonDesk.busy=true;comparisonDesk.error=null;
  try{
    if(target.hasAttribute('data-comparison-save')){const data=comparisonDesk.view;await api('/api/comparison/freeze',{id,scope:data.scope,window:data.window,expected_token:data.token});if(comparisonCurrent(id,serial)){await loadNarrativeComparison(id,trackingDesk.serial);notice('已保存当前样本快照，重复保存复用同一版本。');}}
    else if(target.hasAttribute('data-comparison-history')){const result=await api('/api/comparison/snapshot',{id,snapshot_id:target.dataset.comparisonHistory});if(comparisonCurrent(id,serial)){if(result.snapshot?.watch_id!==id)throw Error('快照身份不匹配。');comparisonDesk.historical=result.snapshot;comparisonDesk.readerSerial++;}}
    else if(target.hasAttribute('data-comparison-diff')){const history=comparisonDesk.view.history;if(history.length>=2){const pair=typeof insightHistoryPair==='function'?insightHistoryPair(history):{left:history[1].id,right:history[0].id};if(pair.left===pair.right)throw Error('请选择两个不同的快照。');const changes=await api('/api/comparison/compare',{id,left_id:pair.left,right_id:pair.right});if(comparisonCurrent(id,serial)&&changes.watch_id===id&&changes.left_id===pair.left&&changes.right_id===pair.right)comparisonDesk.changes=changes;}}
  }catch(error){if(comparisonCurrent(id,serial))comparisonDesk.error=error.message;}
  finally{if(comparisonCurrent(id,serial))comparisonDesk.busy=false;if(page==='tracking'&&trackingDesk.id===id)render();}
}));
