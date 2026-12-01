'use strict';
// Workspace actions return receipts; source prose and hover suggestions never submit them.
const workspaceAgentDesk={epoch:0,messageBoundary:0,lastNoteId:null,lastKnowledgeId:null,retry:null,continuations:new Map(),usedContinuations:new Set(),choiceRetries:new Map(),sourceProjectionSerial:0,knowledgeProjectionSerial:0,sectorJobSubscriptions:new Set(),socialJobs:new Map()};
function resetWorkspaceAgentContext(){workspaceAgentDesk.epoch++;workspaceAgentDesk.messageBoundary=chatDesk.messages.length;workspaceAgentDesk.lastNoteId=null;workspaceAgentDesk.lastKnowledgeId=null;workspaceAgentDesk.retry=null;workspaceAgentDesk.continuations.clear();workspaceAgentDesk.usedContinuations.clear();workspaceAgentDesk.choiceRetries.clear();for(const unsubscribe of workspaceAgentDesk.sectorJobSubscriptions)unsubscribe();workspaceAgentDesk.sectorJobSubscriptions.clear();for(const entry of workspaceAgentDesk.socialJobs.values())entry.stop();workspaceAgentDesk.socialJobs.clear()}
function workspaceAgentSelection(entry){const source=entry?.selection;if(!source||typeof source.id!=='string'||!source.id||!['subscription','evidence','tracking','note'].includes(source.kind))return null;const result={kind:source.kind,id:source.id};for(const key of ['version_id','evidence_id','scan_id'])if(typeof source[key]==='string'&&source[key])result[key]=source[key];return result}
function workspaceAgentContext(){
 let reader=null;
 if(typeof narrativeRecordSources==='function'&&typeof validNarrativeRecordEntry==='function'){
  const staged=typeof narrativeRecordDesk==='undefined'?null:narrativeRecordDesk.staged;
  if(validNarrativeRecordEntry(staged,true))reader=workspaceAgentSelection(staged);
  else{const entries=narrativeRecordSources().filter(entry=>validNarrativeRecordEntry(entry));if(entries.length===1)reader=workspaceAgentSelection(entries[0])}
 }
 const messages=chatDesk.messages.slice(workspaceAgentDesk.messageBoundary);
 for(let i=messages.length-1;i>=0;i--){const message=messages[i],note=message.record||(workspaceAgentHasSavedNote(message.workspaceAction||{})?message.workspaceAction?.note:null);if(message.role==='assistant'&&typeof note?.id==='string'){workspaceAgentDesk.lastNoteId=note.id;break}}
 let knowledgeId=null;
 const draft=chatDesk.draftContext;
 if(typeof page!=='undefined'&&page==='knowledge'&&typeof knowledgeDesk!=='undefined'&&!knowledgeDesk.readerLoading&&knowledgeDesk.id&&knowledgeDesk.document?.id===knowledgeDesk.id)knowledgeId=knowledgeDesk.id;
 else if((typeof page==='undefined'||page!=='knowledge')&&draft?.kind==='knowledge'&&typeof draft.id==='string')knowledgeId=draft.id;
 const context={reader_selection:reader,last_note_id:workspaceAgentDesk.lastNoteId,knowledge_id:knowledgeId,last_knowledge_id:workspaceAgentDesk.lastKnowledgeId};
 if(typeof page!=='undefined'&&['subscriptions','collection-list'].includes(page)&&(page!=='subscriptions'||typeof discoveryActiveMode!=='function'||discoveryActiveMode()==='etf')&&typeof sectorNewsDesk!=='undefined'&&sectorNewsDesk.opened===true&&typeof sectorNewsDesk.sectorId==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(sectorNewsDesk.sectorId)){context.sector_id=sectorNewsDesk.sectorId;const profile=sectorNewsDesk.catalogue?.profiles?.find(profile=>profile.sector_id===sectorNewsDesk.sectorId),symbol=profile?.symbol||profile?.etf_tickers?.[0];if(typeof symbol==='string'&&/^\d{6}\.(?:SZ|SH)$/.test(symbol))context.etf_symbol=symbol}
 if(draft?.kind==='etf'&&typeof draft.id==='string'&&/^\d{6}\.(?:SZ|SH)$/.test(draft.id))context.etf_symbol=draft.id;
 else if(typeof page!=='undefined'&&['etfs','etf-library'].includes(page)&&typeof selectedWatch==='function'){const watch=selectedWatch();if(typeof watch?.symbol==='string'&&/^\d{6}\.(?:SZ|SH)$/.test(watch.symbol))context.etf_symbol=watch.symbol}
 if(context.sector_id&&draft?.kind==='etf'&&context.etf_symbol===draft.id){const profile=typeof sectorNewsDesk!=='undefined'?sectorNewsDesk.catalogue?.profiles?.find(profile=>profile.sector_id===context.sector_id):null,symbol=profile?.symbol||profile?.etf_tickers?.[0];if(symbol&&symbol!==draft.id)delete context.sector_id}
 return context;
}
function workspaceAgentSnapshot(question){return {question,value:$('context-chat-input').value,inputRevision:chatDesk.inputRevision||0,epoch:workspaceAgentDesk.epoch,contextKey:JSON.stringify(chatDesk.draftContext||chatDesk.focus||null),action:chatDesk.draftAction,onlineDisplayEpoch:typeof sectorNewsOnlineDesk!=='undefined'?sectorNewsOnlineDesk.displayEpoch:null}}
function workspaceAgentUnchanged(snapshot){return snapshot.epoch===workspaceAgentDesk.epoch&&snapshot.inputRevision===(chatDesk.inputRevision||0)&&$('context-chat-input').value===snapshot.value&&snapshot.contextKey===JSON.stringify(chatDesk.draftContext||chatDesk.focus||null)&&snapshot.action===chatDesk.draftAction}
function workspaceAgentClearSubmitted(snapshot){
 if(!workspaceAgentUnchanged(snapshot))return;
 chatDesk.draft='';chatDesk.draftOrigin='empty';chatDesk.draftContext=null;chatDesk.draftAction='research';$('context-chat-input').value='';renderChatSuggestions();
}
function workspaceAgentSucceeded(result){return ['completed','success','succeeded','saved','already_saved'].includes(result.status)}
function workspaceAgentHasSavedNote(result){return workspaceAgentSucceeded(result)||result.status==='partial'&&result.note_saved===true}
async function refreshWorkspaceAgentSources(){
 const serial=++workspaceAgentDesk.sourceProjectionSerial,value=await api('/api/subscriptions');
 if(serial!==workspaceAgentDesk.sourceProjectionSerial||!Array.isArray(value?.sources)||typeof feeds==='undefined')return;
 feeds=value.sources;
 if(typeof page==='undefined'||page!=='subscriptions'||typeof subscriptionSourceRail!=='function'||typeof sourceDesk==='undefined')return;
 const rail=document.getElementById('subscription-source-rail');if(!rail)return;
 const filter=rail.querySelector('#subscription-filter'),focused=filter===document.activeElement;
 if(filter)sourceDesk.query=filter.value;
 const position={railTop:rail.scrollTop,railLeft:rail.scrollLeft,x:window.scrollX,y:window.scrollY,start:filter?.selectionStart,end:filter?.selectionEnd,direction:filter?.selectionDirection};
 rail.innerHTML=subscriptionSourceRail();rail.scrollTop=position.railTop;rail.scrollLeft=position.railLeft;
 if(focused){const next=rail.querySelector('#subscription-filter');next?.focus({preventScroll:true});if(typeof next?.setSelectionRange==='function'&&Number.isInteger(position.start)&&Number.isInteger(position.end))next.setSelectionRange(position.start,position.end,position.direction||'none')}
 if(typeof window.scrollTo==='function'&&Number.isFinite(position.x)&&Number.isFinite(position.y))window.scrollTo({left:position.x,top:position.y,behavior:'instant'});
}
function workspaceAgentSyncKnowledgeScope(){
 if(typeof page==='undefined'||page!=='knowledge'||typeof knowledgeDesk==='undefined'||!knowledgeDesk.state)return;
 const scope=document.querySelector?.('.knowledge-scope'),spans=scope?.querySelectorAll('span');if(!spans||spans.length<3)return;
 const state=knowledgeDesk.state;spans[0].textContent=(state.active_count??state.active_items??knowledgeDesk.items?.filter(item=>item.active!==false).length??0)+' 份在库资料';spans[1].textContent=(state.agent_enabled_count??0)+' 份允许助手检索';spans[2].textContent='版本 '+state.revision;
}
function workspaceAgentKnowledgeFilter(){return {query:knowledgeDesk.query||'',kind:knowledgeDesk.archived?'archived':knowledgeDesk.kind||'all',tag:knowledgeDesk.tag||null}}
async function refreshWorkspaceAgentKnowledgeList(){
 if(typeof knowledgeDesk==='undefined'||typeof page==='undefined'||page!=='knowledge')return;
 const serial=++workspaceAgentDesk.knowledgeProjectionSerial,filter=workspaceAgentKnowledgeFilter(),key=JSON.stringify(filter),value=await api('/api/knowledge/list',filter);
 if(serial!==workspaceAgentDesk.knowledgeProjectionSerial||page!=='knowledge'||key!==JSON.stringify(workspaceAgentKnowledgeFilter())||!Array.isArray(value?.items)||!Number.isInteger(value.state?.revision)||value.state.revision<(knowledgeDesk.state?.revision??-1))return;
 const unique=new Map();for(const item of value.items)if(typeof item?.id==='string'&&!unique.has(item.id))unique.set(item.id,item);
 knowledgeDesk.items=[...unique.values()];if(Array.isArray(value.tags))knowledgeDesk.tags=value.tags;knowledgeDesk.state=value.state;
 if(typeof updateKnowledgeChatHint==='function')updateKnowledgeChatHint();workspaceAgentSyncKnowledgeScope();
 const list=document.getElementById?.('knowledge-list');if(!list||typeof knowledgeListHtml!=='function')return;
 const position={top:list.scrollTop,left:list.scrollLeft,x:window.scrollX,y:window.scrollY},active=document.activeElement,focusedId=list.contains?.(active)?active?.dataset?.knowledgeOpen:null;
 list.innerHTML=knowledgeListHtml();list.scrollTop=position.top;list.scrollLeft=position.left;
 if(focusedId)Array.from(list.querySelectorAll('[data-knowledge-open]')).find(card=>card.dataset.knowledgeOpen===focusedId)?.focus({preventScroll:true});
 if(typeof window.scrollTo==='function'&&Number.isFinite(position.x)&&Number.isFinite(position.y))window.scrollTo({left:position.x,top:position.y,behavior:'instant'});
}
function workspaceAgentSyncKnowledgeItem(result){
 const item=result.item,old=knowledgeDesk.document;
 if(result.action!=='knowledge_update'||!item?.id||old?.id!==item.id||Number.isInteger(old.settings_revision)&&Number.isInteger(item.settings_revision)&&item.settings_revision<old.settings_revision)return;
 const metadata={};for(const key of ['tags','active','use_agent','settings_revision'])if(Object.hasOwn(item,key))metadata[key]=item[key];
 const draft=knowledgeDesk.drafts?.get(item.id),tags=value=>typeof knowledgeTags==='function'?knowledgeTags(value):String(value||'').split(/[，,\n]/).map(tag=>tag.trim()).filter(Boolean);
 const form=document.getElementById?.('knowledge-edit-form'),currentForm=form?.dataset.knowledgeId===item.id,tagInput=currentForm?document.getElementById('knowledge-item-tags'):null,agentInput=currentForm?document.getElementById('knowledge-item-use-agent'):null;
 if(draft&&currentForm){if(tagInput)draft.tags=tagInput.value;if(agentInput)draft.use_agent=agentInput.checked===true}
 const dirty=!!draft&&(JSON.stringify(tags(draft.tags))!==JSON.stringify(old.tags||[])||draft.use_agent!==(old.use_agent===true));
 knowledgeDesk.document={...old,...metadata};if(Array.isArray(knowledgeDesk.items))knowledgeDesk.items=knowledgeDesk.items.map(entry=>entry.id===item.id?{...entry,...metadata}:entry);
 if(draft&&!dirty){draft.tags=(knowledgeDesk.document.tags||[]).join('，');draft.use_agent=knowledgeDesk.document.use_agent===true;if(tagInput)tagInput.value=draft.tags;if(agentInput)agentInput.checked=draft.use_agent}
 if(typeof page==='undefined'||page!=='knowledge'||knowledgeDesk.id!==item.id)return;
 const updated=knowledgeDesk.document,allowed=updated.active!==false&&updated.use_agent===true;
 const readerStatus=document.getElementById?.('knowledge-reader-use-status');if(readerStatus)readerStatus.textContent=updated.active===false?'已归档 · 助手不检索':allowed?'助手可检索':'仅供我阅读';
 document.querySelectorAll('[data-knowledge-open]').forEach(card=>{if(card.dataset.knowledgeOpen!==item.id)return;const label=card.querySelector('.knowledge-card-label small');if(label)label.textContent=allowed?'助手可检索':'仅供我阅读';let tagList=card.querySelector('.knowledge-card-tags');if(tagList)tagList.innerHTML=(updated.tags||[]).map(tag=>`<i>${esc(tag)}</i>`).join('')});
 document.querySelectorAll('[data-knowledge-chat]').forEach(button=>{if(button.dataset.knowledgeChat===item.id)button.disabled=!allowed});
 document.querySelectorAll('[data-knowledge-archive]').forEach(button=>{if(button.dataset.knowledgeArchive===item.id)button.textContent=updated.active===false?'恢复到知识库':'归档这份资料'});
 const heading=document.querySelector?.('.knowledge-reading-heading');if(heading){
  heading.querySelectorAll('.chip.warm').forEach(chip=>{if(chip.textContent.startsWith('已归档'))chip.remove()});
  let status=document.getElementById?.('agent-knowledge-setting-status');if(!status){status=document.createElement('p');status.id='agent-knowledge-setting-status';status.className='knowledge-source-notice';status.setAttribute('role','status');heading.appendChild(status)}
  status.textContent=(updated.active===false?'已归档，助手不检索。':allowed?'当前允许助手检索和引用。':'当前仅供你阅读，助手不检索。')+(dirty?'助手已更新设置，表单有未保存草稿，保存将应用草稿。':'助手已同步当前资料设置。');
 }
}
function workspaceAgentRemember(result,context,epoch){
 if(workspaceAgentSucceeded(result)&&result.source){
  void refreshWorkspaceAgentSources().catch(()=>{if(typeof notice==='function')notice('信源已保存；列表暂未刷新，可稍后重新查看。',true)});
  if(typeof window.dispatchEvent==='function'&&typeof CustomEvent==='function')window.dispatchEvent(new CustomEvent('subscription-sources-changed'));
 }
 if(epoch!==workspaceAgentDesk.epoch)return;
 if(workspaceAgentHasSavedNote(result)){
  if(typeof result.note?.id==='string')workspaceAgentDesk.lastNoteId=result.note.id;
 }
 if((workspaceAgentSucceeded(result)||result.status==='partial')&&typeof result.item?.id==='string')workspaceAgentDesk.lastKnowledgeId=result.item.id;
 if((workspaceAgentSucceeded(result)||result.status==='partial')&&typeof knowledgeDesk!=='undefined'&&Number.isInteger(result.state?.revision)&&result.state.revision>=(knowledgeDesk.state?.revision??-1)){
  knowledgeDesk.state=result.state;if(typeof updateKnowledgeChatHint==='function')updateKnowledgeChatHint();workspaceAgentSyncKnowledgeItem(result);workspaceAgentSyncKnowledgeScope();
  if(result.item?.id&&['knowledge_save','save_link_to_knowledge'].includes(result.action))void refreshWorkspaceAgentKnowledgeList().catch(()=>{if(typeof notice==='function')notice('资料已保存；收藏列表暂未刷新，可稍后重新查看。',true)});
 }
 if(result.continuation_id&&Array.isArray(result.choices)&&result.choices.length)workspaceAgentDesk.continuations.set(result.continuation_id,{context,epoch,choices:result.choices});
}
function workspaceAgentMessage(result){if(result.action==='xiaohongshu_collect')return result.job&&!workspaceAgentValidSocialJob(result.job)?'小红书任务身份尚未通过核对，请勿重复提交。':workspaceAgentSocialStatus(result.job?.status||result.status,result.job?.failure_codes);return typeof result.message==='string'&&result.message?result.message:result.status==='needs_input'?'请补充或选择要处理的内容。':'已收到操作结果，请查看回执。'}
function workspaceAgentSectorJobHtml(result){
 if(result.open_news_setup&&/^[-a-zA-Z0-9_]{1,80}$/.test(result.open_news_setup.sector_id||''))return `<p class="small muted">${esc(result.message||'先确认信源清单和中英文检索词。')}</p><button type="button" data-sector-news-setup="${esc(result.open_news_setup.sector_id)}">配置日报采集 →</button>`;
 if(result.status==='needs_configuration'&&!result.job)return `<p class="small muted">${esc(result.message||'在线搜索需要配置。')}${result.env_path?'<br>本机配置文件：<code>'+esc(result.env_path)+'</code>':''} 请勿把密钥发到对话。</p>`;
 const job=result.job;if(!job||typeof job.job_id!=='string')return '<p class="small muted">日报请求已收到，任务身份尚未读出。请核对原请求，勿重复提交新一轮。</p>';
 if(result.online_job_error)return `<p class="small muted">${esc(result.online_job_error)}</p>`;
 const entry=typeof sectorNewsOnlineDesk!=='undefined'?sectorNewsOnlineDesk.jobs.get(job.job_id):null;
 const hasPrior=typeof job.run_id==='string'&&typeof job.brief_id==='string',empty=job.status==='completed'&&job.no_new_material===true&&!hasPrior;
 const content=typeof sectorNewsOnlineJobContent==='function'?sectorNewsOnlineJobContent(entry||job):`<div class="sector-news-online-progress"><b>${esc(job.status==='completed'?(empty?'检查完成，暂无可发布资讯':job.no_new_material===true?'检查完成，原日报已保留':'日报已生成'):'日报任务已提交')}</b><p>${esc(job.message||result.message||'正在核对任务进度')}</p>${job.status==='completed'&&!empty?`<button data-sector-online-open="${esc(job.job_id)}">${job.no_new_material===true?'查看保留的日报':'查看已生成日报'} →</button>`:''}</div>`;
 return `<div class="chat-agent-sector-news" data-agent-sector-job="${esc(job.job_id)}">${content}</div>`;
}
function workspaceAgentTrackSectorJob(result,epoch,displayEpoch=null){
 if(result.action!=='sector_news_generate'||!result.job||typeof sectorNewsOnlineTrackJob!=='function')return;
 try{const unsubscribe=sectorNewsOnlineTrackJob(result.job,entry=>{
  if(epoch!==workspaceAgentDesk.epoch)return;result.job=entry.job;result.status=entry.job.status;
  for(const node of document.querySelectorAll?.('[data-agent-sector-job]')||[])if(node.dataset.agentSectorJob===entry.job.job_id)node.innerHTML=sectorNewsOnlineJobContent(entry);
 },Number.isInteger(displayEpoch)?{displayEpoch}:{});workspaceAgentDesk.sectorJobSubscriptions.add(unsubscribe)}
 catch(error){result.online_job_error='日报任务身份尚未通过核对，没有自动重发生成请求。'}
}
function workspaceAgentSocialStatus(status,codes=[]){if(Array.isArray(codes)){if(codes.includes('blocked_previous_browser_stop'))return '沿用此前暂停记录，需先在同一会话复核原检索词；本轮未重新搜索或自动重试。';if(codes.includes('profile_in_use'))return '既有采集会话正在占用，未启动另一轮浏览器。'}return ({queued:'小红书采集任务已排队。',running:'正在读取小红书讨论，请查看采集回执。',completed:'小红书采集已结束，请逐篇核对文字、日期和互动数。',partial:'本轮采集取得部分材料，缺失与失败记录已保留。',failed:'本轮小红书采集未完成，失败记录已保留。',needs_login:'小红书需要本人正常登录；请在既有采集会话中完成登录并复核原检索词。',blocked:'小红书要求人工验证或暂不允许继续访问，本轮已停止。',interrupted:'采集任务已中断，本轮没有自动重试。',needs_configuration:'小红书采集环境尚未配置，请先完成本机采集设置。'})[status]||'小红书任务回执尚未通过核对，请勿重复提交。'}
function workspaceAgentValidSocialJob(job){return !!job&&/^social-job-[a-f0-9]{24}$/.test(job.job_id||'')&&job.platform==='xiaohongshu'&&typeof job.query==='string'&&job.query.trim().length>0&&job.query.length<=120&&Number.isInteger(job.max_details)&&job.max_details>=1&&job.max_details<=3&&['queued','running','completed','partial','failed','needs_login','blocked','interrupted','needs_configuration'].includes(job.status)}
function workspaceAgentSocialSource(record){return typeof record?.post_id==='string'&&/^[a-f0-9]{24}$/.test(record.post_id)&&['explore','search_result'].some(route=>record.source_url===`https://www.xiaohongshu.com/${route}/${record.post_id}`)?record.source_url:null}
function workspaceAgentSocialCount(value){return Number.isSafeInteger(value)&&value>=0?String(value):'未知'}
function workspaceAgentSocialDates(record){const raw=value=>typeof value==='string'&&value.trim()?esc(value):'未知';return `页面日期原串：${raw(record.publication_raw)} · 编辑日期原串：${raw(record.edited_raw)}`}
function workspaceAgentSocialEngagement(record){return [['likes','赞'],['bookmarks','收藏'],['comments','评论'],['reposts','转发']].map(([key,label])=>`${label} ${workspaceAgentSocialCount(record.engagement?.[key])}`).join(' · ')}
function workspaceAgentSocialDocumentHtml(state){
 if(!state?.open)return '';
 if(state.loading)return '<p class="small muted" role="status">正在读取已保存文字…</p>';
 if(state.error)return '<p class="small muted" role="status">文字回执暂未读出，请稍后再次展开核对；没有重新采集。</p>';
 const record=state.record;if(!record)return '';
 return `<div class="chat-agent-note"><p class="small muted">${workspaceAgentSocialDates(record)}</p><p class="small muted">${esc(workspaceAgentSocialEngagement(record))}</p>${typeof record.body==='string'&&record.body?`<blockquote style="white-space:pre-wrap">${esc(record.body)}</blockquote>`:'<p class="small muted">未取得独立文字正文。</p>'}<small>采集观察时间：${typeof record.observed_at==='string'?esc(record.observed_at):'未知'}。页面相对日期保留原样，不能据此确定精确首发时间。图片未核对。</small></div>`;
}
function workspaceAgentSocialJobContent(result){
 const job=result.job;if(!workspaceAgentValidSocialJob(job))return `<p class="small muted">${esc(job?'小红书任务身份尚未通过核对，请勿重复提交。':workspaceAgentSocialStatus(result.status))}</p>`;
 const entry=workspaceAgentDesk.socialJobs.get(job.job_id),current=entry?.epoch===workspaceAgentDesk.epoch?entry:null,shown=current?.job||job;
 const records=Array.isArray(shown.records)?shown.records.slice(0,shown.max_details).filter(workspaceAgentSocialSource):[];
 const state=current?.pollError?'状态读取暂未确认；没有重发采集请求。':current?.exhausted?'已达到本页状态检查上限，没有重发采集请求。':workspaceAgentSocialStatus(shown.status,shown.failure_codes);
 const content=`<b>${esc(state)}</b><p>${esc(shown.query)} · 最多 ${shown.max_details} 篇</p><p class="small muted">保存 ${workspaceAgentSocialCount(shown.record_count)} 篇 · 候选 ${workspaceAgentSocialCount(shown.candidate_count)} 条 · 失败 ${workspaceAgentSocialCount(shown.failure_count)} 条</p>${!['queued','running'].includes(shown.status)&&shown.runtime_process_reaped===false?'<p class="small muted">采集进程尚未确认结束，请勿重复提交。</p>':''}${records.map(record=>{const doc=current?.documents.get(record.post_id);return `<div class="chat-agent-note"><b>${esc(record.title||'未命名讨论')}</b><p>${esc(record.author||'作者未知')}</p><small>${workspaceAgentSocialDates(record)}<br>${esc(workspaceAgentSocialEngagement(record))}</small><p><a href="${esc(record.source_url)}" target="_blank" rel="noopener noreferrer">查看来源 ↗</a> ${shown.result_available===true?`<button type="button" data-agent-social-document="${esc(shown.job_id)}" data-agent-social-post="${esc(record.post_id)}" aria-expanded="${doc?.open===true}">${doc?.open?'收起文字':'展开已保存文字'}</button>`:''}</p>${workspaceAgentSocialDocumentHtml(doc)}</div>`}).join('')}<small>互动数按平台分别保留，未知值不补零；这些样本尚不代表高热讨论或已核实的投资结论。</small>`;
 return content;
}
function workspaceAgentSocialJobHtml(result){
 const content=workspaceAgentSocialJobContent(result);return workspaceAgentValidSocialJob(result.job)?`<div class="chat-agent-sector-news" data-agent-social-job="${esc(result.job.job_id)}">${content}</div>`:content;
}
function workspaceAgentRefreshSocialJob(entry){
 if(entry.epoch!==workspaceAgentDesk.epoch)return;
 for(const result of entry.results){result.job=entry.job;result.status=entry.job.status}
 const result={handled:true,action:'xiaohongshu_collect',status:entry.job.status,job:entry.job};
 const html=workspaceAgentSocialJobContent(result);
 for(const node of document.querySelectorAll?.('[data-agent-social-job]')||[])if(node.dataset.agentSocialJob===entry.job.job_id)node.innerHTML=html;
}
function workspaceAgentTrackSocialJob(result,epoch){
 if(result.action!=='xiaohongshu_collect'||epoch!==workspaceAgentDesk.epoch||!workspaceAgentValidSocialJob(result.job))return;
 const job=result.job,prior=workspaceAgentDesk.socialJobs.get(job.job_id);
 if(prior){if(prior.job.query===job.query&&prior.job.max_details===job.max_details)prior.results.add(result);return}
 const entry={job,epoch,results:new Set([result]),documents:new Map(),polls:0,timer:null,stopped:false,inFlight:false,pollError:false,exhausted:false,stop:null};
 const active=()=>!entry.stopped&&entry.epoch===workspaceAgentDesk.epoch;
 const finished=()=>!['queued','running'].includes(entry.job.status);
 const clear=()=>{if(entry.timer!==null)clearTimeout(entry.timer);entry.timer=null};
 const schedule=()=>{if(!active()||finished()||document.hidden||entry.inFlight||entry.timer!==null||entry.polls>=120)return;entry.timer=setTimeout(()=>{entry.timer=null;void poll()},5000)};
 const visibility=()=>{if(document.hidden)clear();else schedule()};
 entry.stop=()=>{entry.stopped=true;clear();document.removeEventListener?.('visibilitychange',visibility)};
 const poll=async()=>{
  if(!active()||document.hidden||finished())return;
  entry.inFlight=true;entry.polls++;
  try{const value=await api('/api/social/collection/job',{job_id:entry.job.job_id});if(!active())return;const next=value?.job;if(!workspaceAgentValidSocialJob(next)||next.job_id!==job.job_id||next.query!==job.query||next.max_details!==job.max_details)throw Error('Invalid social receipt');entry.job=next;entry.pollError=false}
  catch(error){if(!active())return;entry.pollError=true}
  finally{entry.inFlight=false;if(active()){if(entry.polls>=120&&!finished())entry.exhausted=true;workspaceAgentRefreshSocialJob(entry);if(finished()||entry.exhausted)entry.stop();else schedule()}}
 };
 workspaceAgentDesk.socialJobs.set(job.job_id,entry);
 if(!finished()){document.addEventListener('visibilitychange',visibility);schedule()}
}
async function workspaceAgentOpenSocialDocument(jobId,postId){
 const entry=workspaceAgentDesk.socialJobs.get(jobId);if(!entry||entry.epoch!==workspaceAgentDesk.epoch||entry.job.result_available!==true||!Array.isArray(entry.job.records)||!entry.job.records.some(record=>record.post_id===postId&&workspaceAgentSocialSource(record)))return;
 let state=entry.documents.get(postId);if(state?.loading)return;
 if(state?.record){state.open=!state.open;workspaceAgentRefreshSocialJob(entry);return}
 if(state?.open&&state.error){state.open=false;workspaceAgentRefreshSocialJob(entry);return}
 state={open:true,loading:true,error:false,record:null};entry.documents.set(postId,state);workspaceAgentRefreshSocialJob(entry);
 try{const value=await api('/api/social/collection/document',{job_id:jobId,post_id:postId});if(entry.epoch!==workspaceAgentDesk.epoch||workspaceAgentDesk.socialJobs.get(jobId)!==entry)return;const record=value?.record,advertised=entry.job.records.find(row=>row.post_id===postId);if(record?.post_id!==postId||!workspaceAgentSocialSource(record)||record.source_url!==advertised?.source_url||typeof record.body!=='string'||!/^[a-f0-9]{64}$/.test(record.body_hash||'')||record.body_hash!==advertised?.body_hash)throw Error('Invalid saved social document');state.record=record}
 catch(error){if(entry.epoch!==workspaceAgentDesk.epoch)return;state.error=true}
 finally{state.loading=false;if(entry.epoch===workspaceAgentDesk.epoch)workspaceAgentRefreshSocialJob(entry)}
}
async function tryWorkspaceAgentAction(question){
 const snapshot=workspaceAgentSnapshot(question),retry=workspaceAgentDesk.retry;
 const payload=retry?.question===question&&retry.epoch===snapshot.epoch?retry.payload:{request_id:crypto.randomUUID(),message:question,context:workspaceAgentContext()};
 try{
  const result=await api('/api/agent/act',payload);
  if(result?.handled===false){
   workspaceAgentDesk.retry=null;
   if(workspaceAgentUnchanged(snapshot))return false;
   chatDesk.messages.push({role:'assistant',text:'核对期间输入或研究对象已改变，旧问题尚未发送。请发送当前输入。',contextLabel:'工作台助手'});
   chatDesk.running=false;renderChatMessages();return true;
  }
  if(result?.handled!==true)throw Error('未收到明确的操作回执');
  workspaceAgentDesk.retry=null;workspaceAgentRemember(result,payload.context,snapshot.epoch);
  chatDesk.messages.push({role:'user',text:question,contextLabel:'工作台助手'},{role:'assistant',text:workspaceAgentMessage(result),contextLabel:'工作台助手',workspaceAction:result});
  workspaceAgentTrackSectorJob(result,snapshot.epoch,snapshot.onlineDisplayEpoch);
  workspaceAgentTrackSocialJob(result,snapshot.epoch);
  workspaceAgentClearSubmitted(snapshot);
 }catch(error){
  if(snapshot.epoch===workspaceAgentDesk.epoch)workspaceAgentDesk.retry={question,payload,epoch:snapshot.epoch};
  chatDesk.messages.push({role:'user',text:question,contextLabel:'工作台助手'},{role:'assistant',text:'操作结果暂未确认：'+error.message+'。输入已保留；再次发送同一内容会核对同一次请求。',contextLabel:'工作台助手'});
 }
 chatDesk.running=false;renderChatMessages();return true;
}
function workspaceAgentSafeLink(url,label='查看来源 ↗'){
 if(typeof url!=='string'||!url.trim())return '';
 const trimmed=url.trim();
 if(typeof URL==='function'){
  try{const parsed=new URL(trimmed);if(!['https:','http:'].includes(parsed.protocol)||parsed.username||parsed.password)return '';return `<a href="${esc(parsed.href)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`}
  catch{return ''}
 }
 if(!/^https?:\/\/[^\s/@?#]+(?:[:/?#][^\s]*)?$/i.test(trimmed))return '';
 const authority=trimmed.replace(/^https?:\/\//i,'').split(/[/?#]/)[0];
 if(authority.includes('@'))return '';
 return `<a href="${esc(trimmed)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;
}
function workspaceAgentOpencliCollectHtml(result){
 const statusLabels={completed:'本次检索并保存完成',partial:'部分检索完成（保留缺口）',verified_empty:'本次检索返回空结果',failed:'本次检索未完成，未自动重试',disabled:'工作区未启用 OpenCLI 读取'};
 const platformLabel=result.platform_label||result.platform||'OpenCLI 检索';
 const statusText=statusLabels[result.status]||result.status||'状态待核';
 const items=Array.isArray(result.items)?result.items:[];
 const gaps=Array.isArray(result.gaps)?result.gaps:[];
 return `<div class="chat-agent-opencli"><div class="chat-agent-opencli-head"><b>${esc(platformLabel)}</b><span class="chip">${esc(statusText)}</span></div>${result.query?`<p class="small muted">检索参数：${esc(result.query)}</p>`:''}${result.message?`<p class="small">${esc(result.message)}</p>`:''}${items.length?items.map(item=>`<div class="chat-agent-opencli-item"><b>${esc(item.title||'未命名材料')}</b><small>${esc(item.author||'来源待核')} · ${esc(item.published_at||item.published_date||'发布时间未取得')}</small>${item.excerpt?`<blockquote>${esc(item.excerpt)}</blockquote>`:''}<div class="chat-agent-opencli-meta">${workspaceAgentSafeLink(item.url,'查看来源 ↗')}${item.body_hash?'<small>已核对并保存原文哈希</small>':''}</div></div>`).join(''):'<p class="small muted">本轮未保存可展示的正文条目。</p>'}${gaps.length?`<ul class="chat-agent-opencli-gaps">${gaps.map(gap=>`<li>${esc(typeof gap==='string'?gap:gap.message||gap.code||'覆盖缺口')}</li>`).join('')}</ul>`:''}</div>`;
}
function workspaceAgentKnowledgeCard(item){if(!item||typeof item.id!=='string')return '';return `<button type="button" class="chat-agent-knowledge-card" data-agent-knowledge-open="${esc(item.id)}"><b>${esc(item.title||item.name||'知识库资料')}</b>${item.preview?`<span>${esc(item.preview)}</span>`:''}<small>${esc(item.source_name||item.kind||'已保存资料')} · 打开保存版本 →</small></button>`}
function workspaceAgentReceiptHtml(result){
 if(!result||result.handled!==true)return '';
 let html='';
 if(result.action==='sector_news_generate')html+=workspaceAgentSectorJobHtml(result);
 if(result.action==='xiaohongshu_collect')html+=workspaceAgentSocialJobHtml(result);
 if(result.action==='opencli_collect')html+=workspaceAgentOpencliCollectHtml(result);
 if(result.source){const source=result.source,kind=({podcast:'播客',blog:'博客',newsletter:'Newsletter',wechat:'公众号',other:'其他订阅'})[source.kind]||source.kind;html+=`<div class="chat-agent-source"><b>${esc(source.name||source.title||'订阅信源')}</b><span>${esc(source.status_label||[kind,source.host].filter(Boolean).join(' · ')||'信源操作回执')}</span>${source.url?`<small>${esc(source.url)}</small>`:''}</div>`}
 if(result.note?.id){const note=result.note;html+=`<div class="chat-agent-note"><b>${esc(note.title||'已保存链接线索')}</b>${note.text?`<blockquote>${esc(note.text)}</blockquote>`:''}<small>${esc(['missing','link_only_not_article_body'].includes(note.body_status)?'正文未取得；保留的是链接和你的说明。':note.status_label||'查看保存内容与来源状态。')}</small><button type="button" data-chat-open-note="${esc(note.id)}">查看已记录线索 →</button></div>`}
 html+=workspaceAgentKnowledgeCard(result.item);
 if(result.action!=='opencli_collect'&&Array.isArray(result.items))html+=result.items.map(workspaceAgentKnowledgeCard).join('');
 if(result.continuation_id&&Array.isArray(result.choices)){
  const retry=workspaceAgentDesk.choiceRetries.get(result.continuation_id),used=workspaceAgentDesk.usedContinuations.has(result.continuation_id);
  html+=`<div class="chat-agent-choices">${result.choices.filter(choice=>typeof choice.id==='string').map(choice=>`<button type="button" data-agent-choice="${esc(choice.id)}" data-agent-continuation="${esc(result.continuation_id)}" ${chatDesk.running||used||retry&&retry.choiceId!==choice.id?'disabled':''}><b>${esc(choice.name||choice.id)}</b>${choice.description?`<small>${esc(choice.description)}</small>`:''}</button>`).join('')}</div>`;
 }
 return html?`<div class="chat-agent-receipt">${html}</div>`:'';
}
async function chooseWorkspaceAgentAction(continuationId,choiceId){
 if(chatDesk.running)return;
 const continuation=workspaceAgentDesk.continuations.get(continuationId),retry=workspaceAgentDesk.choiceRetries.get(continuationId);
 if(!continuation||continuation.epoch!==workspaceAgentDesk.epoch||workspaceAgentDesk.usedContinuations.has(continuationId)||retry&&retry.choiceId!==choiceId)return;
 const choice=continuation.choices.find(item=>item.id===choiceId);if(!choice)return;
 const payload=retry?.payload||{request_id:crypto.randomUUID(),message:'',context:continuation.context,choice:{continuation_id:continuationId,choice_id:choiceId}};
 chatDesk.running=true;renderChatMessages();
 try{
  const result=await api('/api/agent/act',payload);if(result?.handled!==true)throw Error('未收到明确的选择回执');
  workspaceAgentDesk.choiceRetries.delete(continuationId);workspaceAgentDesk.usedContinuations.add(continuationId);workspaceAgentRemember(result,continuation.context,continuation.epoch);
  chatDesk.messages.push({role:'user',text:'选择：'+(choice.name||choiceId),contextLabel:'工作台助手'},{role:'assistant',text:workspaceAgentMessage(result),contextLabel:'工作台助手',workspaceAction:result});
 }catch(error){
  if(continuation.epoch===workspaceAgentDesk.epoch)workspaceAgentDesk.choiceRetries.set(continuationId,{choiceId,payload});
  chatDesk.messages.push({role:'assistant',text:'选择结果暂未确认：'+error.message+'。可点击同一选项核对原请求。',contextLabel:'工作台助手'});
 }finally{chatDesk.running=false;renderChatMessages()}
}
document.addEventListener('click',guarded(async event=>{
 const social=event.target.closest('[data-agent-social-document]');if(social){await workspaceAgentOpenSocialDocument(social.dataset.agentSocialDocument,social.dataset.agentSocialPost);return}
 const choice=event.target.closest('[data-agent-choice]');if(choice){await chooseWorkspaceAgentAction(choice.dataset.agentContinuation,choice.dataset.agentChoice);return}
 const open=event.target.closest('[data-agent-knowledge-open]');if(open){if(typeof navigateWorkspacePage==='function')await navigateWorkspacePage('knowledge');else{page='knowledge';location.hash='knowledge';render()}await loadKnowledgeDocument(open.dataset.agentKnowledgeOpen)}
}));
