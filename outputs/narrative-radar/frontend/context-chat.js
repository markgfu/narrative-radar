'use strict';
const chatDesk={focus:{kind:'workspace',id:'workspace',label:'研究空间'},draftContext:null,draftAction:'research',draft:'',draftOrigin:'empty',messages:[],parents:new Map(),running:false,open:false};
const chatKnowledgeEnabled=()=>$('chat-use-knowledge')?.checked===true;
const chatKnowledgeRevision=()=>typeof knowledgeDesk==='undefined'?null:knowledgeDesk.state?.revision??null;
const chatThreadKey=(c,a,useKnowledge=chatKnowledgeEnabled(),revision=chatKnowledgeRevision())=>NarrativeAttention.key(c)+'/'+a+'/knowledge:'+(useKnowledge?'on:'+revision:'off')+(c.studyId?'/study:'+c.studyId:'')+(c.reading_selection?'/reading:'+JSON.stringify(c.reading_selection):'');
function chatRecommendations(context){if(context?.reading_selection)return [{label:'这段在解释什么',action:'research',question:'这段原文表达了什么解释？请区分原因、结果与纯事实，保留原文引用。'},{label:'说话人和条件',action:'research',question:'请核对这段原文中是谁的观点、有哪些条件和期限；没有写明的保持未知。'},{label:'是否值得跟踪',action:'research',question:'这段材料有哪些值得继续核对的叙事线索？请区分原文表达与待验证的推测，不把单篇材料当作传播或市场影响证据。'}];if(context?.kind==='knowledge')return [{label:'总结这份资料',action:'research',question:'请总结这份知识库资料的主要观点、条件和说话人，保留保存版本的原文引用。'},{label:'与叙事和ETF有关吗',action:'research',question:'这份知识库资料提供了什么因果解释？它可能与关注的叙事和ETF有什么联系？请区分资料观点与待验证的推测。'},{label:'相反解释与缺口',action:'research',question:'结合允许检索的知识库和已有研究材料，核对这份资料的相反解释与证据缺口；没有依据就保持未知。'}];return NarrativeAttention.recommendations(context)}
const chatAttention=new NarrativeAttention.AttentionTracker(context=>{chatDesk.focus=context;if(chatDesk.draftOrigin!=='manual'){const options=chatRecommendations(context),r=options.find(x=>x.action==='narrative_summary')||options[0];fillChatDraft(context,r.action,r.question,'auto')}renderChatSuggestions()});
function chatLabel(c){return c?.label||'研究空间'}
function saveLayout(key,value){try{localStorage.setItem('narrative-radar.ui.'+key,String(value))}catch{}}
function readLayout(key,fallback){try{const value=localStorage.getItem('narrative-radar.ui.'+key);return value==='true'?true:value==='false'?false:fallback}catch{return fallback}}
function setChatOpen(open){const restoreFocus=!open&&$('context-chat').contains(document.activeElement);chatDesk.open=Boolean(open);$('context-chat').hidden=!open;document.body.classList.toggle('chat-open',Boolean(open));$('context-chat-launch').setAttribute('aria-expanded',String(Boolean(open)));saveLayout('chat-open',Boolean(open));if(open)renderChatSuggestions();else if(restoreFocus)$('context-chat-launch').focus()}
function setSidebarCollapsed(collapsed){document.body.classList.toggle('sidebar-collapsed',collapsed);const label=collapsed?'展开左侧导航':'收起左侧导航';const handle=$('rail-collapse-handle');if(handle){handle.setAttribute('aria-expanded',String(!collapsed));handle.setAttribute('aria-label',label);handle.title=label;handle.textContent=collapsed?'›':'‹'}applySidebarGroups();saveLayout('sidebar-collapsed',collapsed)}
let sidebarLastRoute=null;
function applySidebarGroups(){
  const collapsed=document.body.classList.contains('sidebar-collapsed');
  document.querySelectorAll('[data-nav-group]').forEach(group=>{
    const button=group.querySelector('[data-nav-toggle]'),items=group.querySelector('.nav-group-items');
    const open=!collapsed&&group.dataset.navOpen==='true';
    if(!button||!items)return;
    if(!open&&items.contains(document.activeElement))button.focus();
    button.setAttribute('aria-expanded',String(open));items.hidden=!open;
    group.classList.toggle('is-open',open);
  });
}
function syncSidebarNavigation(route){
  const current=typeof workspacePrimaryPage==='function'?workspacePrimaryPage(route):route==='story'?'overview':route;
  document.querySelectorAll('#navigation-rail [data-page]').forEach(button=>{
    const active=button.dataset.page===current;button.classList.toggle('active',active);
    if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');
  });
  document.querySelectorAll('[data-nav-group]').forEach(group=>{
    const active=Array.from(group.querySelectorAll('[data-page]')).some(button=>button.dataset.page===current);
    group.classList.toggle('has-current',active);
    if(sidebarLastRoute!==route)group.dataset.navOpen=String(active);
  });
  sidebarLastRoute=route;applySidebarGroups();
}
document.addEventListener('click',event=>{
  const button=event.target.closest('[data-nav-toggle]');if(!button)return;
  const group=button.closest('[data-nav-group]');if(!group)return;
  const open=document.body.classList.contains('sidebar-collapsed')||group.dataset.navOpen!=='true';
  if(document.body.classList.contains('sidebar-collapsed'))setSidebarCollapsed(false);
  document.querySelectorAll('[data-nav-group]').forEach(item=>{item.dataset.navOpen=String(item===group&&open)});
  applySidebarGroups();
});
function renderChatSuggestions(){
  $('chat-focus-label').textContent='最近关注：'+chatLabel(chatDesk.focus);
  $('chat-recommend-label').textContent='联想问题 · '+chatLabel(chatDesk.focus);
  $('chat-recommendations').innerHTML=chatRecommendations(chatDesk.focus).map((r,i)=>`<button type="button" data-chat-recommend="${i}">${esc(r.label)}</button>`).join('');
  $('chat-draft-label').textContent='本条使用：'+chatLabel(chatDesk.draftContext||chatDesk.focus);
  if(typeof renderDiscoveryReadingContext==='function')renderDiscoveryReadingContext();
}
function fillChatDraft(context,action,question,origin){chatDesk.inputRevision=(chatDesk.inputRevision||0)+1;chatDesk.draftContext={...context};chatDesk.draftAction=action;chatDesk.draft=question;chatDesk.draftOrigin=origin;$('context-chat-input').value=question}
function stageChat(context,action,question){fillChatDraft(context,action,question,'suggestion');setChatOpen(true);renderChatSuggestions();$('context-chat-input').focus()}
function stageNarrativeStudyChat(view,question){
  const session=view?.study,watch=view?.tracking?.watch,item=view?.knowledge;
  if(!session)throw Error('请先打开当前叙事研究记录');
  if(session.mode==='existing_watch'){
    if(watch?.kind==='registered')return stageChat({kind:'narrative',id:watch.id,label:watch.title},'narrative_summary',question);
    throw Error('请先用入门案例完成保存与核对；已有个人观察可在本页核对资料、继续跟踪。');
  }
  if(!item?.active||!item.use_agent)throw Error('请先收藏本次保存原文，并允许助手引用');
  const context={kind:'knowledge',id:item.id,label:watch?.title||session.title,studyId:session.id};
  $('chat-use-knowledge').checked=true;chatDesk.focus={...context};chatAttention.setLocked(true);
  $('chat-lock').setAttribute('aria-pressed','true');$('chat-lock').textContent='解除锁定';
  stageChat(context,'research',question);
}
function markChatTarget(node,kind,id,label){if(!node||!id)return;node.dataset.chatKind=kind;node.dataset.chatId=id;node.dataset.chatLabel=label}
function annotateContextTargets(){
  if(!catalogue)return;
  document.querySelectorAll('[data-desk-record],[data-record],[data-desk-open],[data-market-record],[data-headline-narrative]').forEach(n=>{
    const id=n.dataset.deskRecord||n.dataset.record||n.dataset.deskOpen||n.dataset.marketRecord||n.dataset.headlineNarrative,r=catalogue.records.find(r=>r.narrative_id===id);
    if(r)markChatTarget(n,'narrative',id,r.definition.title);
  });
  document.querySelectorAll('[data-candidate]').forEach(n=>{const c=catalogue.candidates.find(c=>c.candidate_id===n.dataset.candidate);if(c)markChatTarget(n.closest('.narrative-item')||n,'candidate',c.candidate_id,c.edge.cause+' → '+c.edge.effect)});
  const tickers=document.querySelectorAll('.desk-tickers>div');markChatTarget(tickers[0],'etf','159995.SZ','半导体ETF · 159995');markChatTarget(tickers[1],'etf','510300.SH','沪深300ETF · 510300');
  document.querySelectorAll('.etf-label,.desk-market,.market-chart').forEach(n=>markChatTarget(n,'etf','159995.SZ','半导体ETF · 159995'));
  if($('dossier')&&selectedRecord){const r=catalogue.records.find(x=>x.narrative_id===selectedRecord);if(r)markChatTarget($('dossier'),'narrative',selectedRecord,r.definition.title)}
  if($('desk-chart'))markChatTarget($('desk-chart'),'etf','159995.SZ','半导体ETF · 159995');
  document.querySelectorAll('.desk-chart-legend span,.chart-legend span').forEach(n=>{const code=n.textContent.includes('510300')?'510300':n.textContent.includes('159995')?'159995':null;if(code)markChatTarget(n,'etf',code==='510300'?'510300.SH':'159995.SZ',code==='510300'?'沪深300ETF · 510300':'半导体ETF · 159995')});
  const selected=catalogue.records.find(r=>r.narrative_id===desk.id);if(selected)document.querySelectorAll('.desk-story,.desk-assistant').forEach(n=>markChatTarget(n,'narrative',selected.narrative_id,selected.definition.title));
}
function targetContext(node){if(!node?.closest||node.closest('#context-chat'))return null;const n=node.closest('[data-chat-kind]');return n?{kind:n.dataset.chatKind,id:n.dataset.chatId,label:n.dataset.chatLabel}:null}
document.addEventListener('pointerover',e=>{if(e.pointerType==='touch')return;const c=targetContext(e.target),old=targetContext(e.relatedTarget);if(c&&NarrativeAttention.key(c)!==NarrativeAttention.key(old))chatAttention.enter(c)});
document.addEventListener('pointerout',e=>{const c=targetContext(e.target),next=targetContext(e.relatedTarget);if(c&&NarrativeAttention.key(c)!==NarrativeAttention.key(next))chatAttention.leave(c)});
document.addEventListener('focusin',e=>{const c=targetContext(e.target);if(c)chatAttention.enter(c)});
document.addEventListener('focusout',e=>{const c=targetContext(e.target),next=targetContext(e.relatedTarget);if(c&&NarrativeAttention.key(c)!==NarrativeAttention.key(next))chatAttention.leave(c)});
document.addEventListener('pointerdown',e=>{if(e.pointerType==='touch'){const c=targetContext(e.target);if(c){chatAttention.clear();chatAttention.last=c;if(!chatAttention.locked){chatDesk.focus=c;renderChatSuggestions()}}}});

function chatCandles(etf){
  const bars=etf?.raw_daily_ohlc||[];if(!bars.length)return '<p class="muted">本次范围没有可用的已采日K。</p>';
  const lo=Math.min(...bars.map(b=>Number(b.low))),hi=Math.max(...bars.map(b=>Number(b.high))),pad=Math.max((hi-lo)*.08,.001),min=lo-pad,max=hi+pad;
  const y=v=>190-(Number(v)-min)/(max-min)*160,step=450/bars.length,x=i=>40+(i+.5)*step;
  let svg='<svg class="chat-candles" viewBox="0 0 510 225" role="img" aria-label="当前选中ETF的已采原始日K，红为收盘不低于开盘，绿为收盘低于开盘">';
  for(let i=0;i<4;i++){const v=min+(max-min)*i/3;svg+=`<line x1="40" x2="490" y1="${y(v)}" y2="${y(v)}" stroke="#2b3b47"/><text x="33" y="${y(v)+4}" text-anchor="end">${v.toFixed(3)}</text>`}
  bars.forEach((b,i)=>{const color=Number(b.close)>=Number(b.open)?'#f28e8a':'#54b89c',top=Math.min(y(b.open),y(b.close)),height=Math.max(Math.abs(y(b.open)-y(b.close)),1);svg+=`<g><title>${esc(b.date)} 开${esc(b.open)} 高${esc(b.high)} 低${esc(b.low)} 收${esc(b.close)}</title><line x1="${x(i)}" x2="${x(i)}" y1="${y(b.high)}" y2="${y(b.low)}" stroke="${color}"/><rect x="${x(i)-step*.28}" y="${top}" width="${step*.56}" height="${height}" fill="${color}"/></g>`});
  return svg+`<text x="40" y="218">${bars[0].date}</text><text x="490" y="218" text-anchor="end">${bars.at(-1).date}</text></svg><p class="small muted">${bars.length}个已采日期 · 原始场内开高低收 · 不含分红；成交量尚不可得。红：收≥开，绿：收&lt;开。不是交易信号。</p>`;
}
function chatKnowledgeCitation(c){if(c.library!=='knowledge')return '';const p=c.provenance||{},body=c.body_kind||p.body_kind||'',quote=c.quote_kind||p.quote_kind||'',labels={podcast_note:'播客随记 · 用户转述',podcast_description:'RSS节目介绍 · 未取得音频逐字稿',saved_excerpt:'原文摘录',pasted_excerpt:'粘贴片段 · 外部原文待核',idea:'用户想法',subscription:'已保存订阅文字',evidence:'已保存来源文字',tracking:'已保存追踪来源文字'};let kind=p.note_kind||c.source_kind||c.content_kind||'';if(body==='user_hearing_paraphrase'||quote==='user_hearing_paraphrase'||quote==='personal_paraphrase_not_source_quote')kind='podcast_note';else if(body==='description_not_transcript'||quote==='podcast_description_not_spoken_quote')kind='podcast_description';else if(body==='saved_text_exact_excerpt')kind='saved_excerpt';else if(body==='user_idea')kind='idea';else if(body==='user_pasted_unverified')kind='pasted_excerpt';const time=c.time_metadata||p.time_metadata||{},published=time.published_at?fmt(time.published_at)+(/minute|分钟/.test(time.time_precision||'')?'（秒未知）':''):time.published_date?time.published_date+'（时分未知）':'未记录',position=c.playback_seconds??time.playback_seconds??p.playback_seconds;return `<p class="chat-knowledge-citation">我的知识库 · ${esc(labels[kind]||'个人保存文字')}<br>原文发表 ${esc(published)}${time.edited_at?'<br>页面编辑 '+fmt(time.edited_at)+'（不替代首次发表）':''}${Number.isFinite(position)?' · 随记位置 '+(typeof notesPlayback==='function'?notesPlayback(position):esc(position)+'秒'):''}<br>保存版本 ${esc(c.version_id||c.item_id||'已冻结')}</p>`}
function chatKnowledgeScope(a){const k=a.human_scope?.knowledge||a.knowledge||null;if(!k)return '';const label=k.knowledge_searched?'本次已检索我的知识库':k.enabled?(k.can_read?'本次知识库检索状态待核':'已启用知识库，当前没有可检索资料'):'本次未使用我的知识库';return `<div class="chat-knowledge-scope">${label} · v${esc(k.revision??'未知')}${k.as_of?' · 范围冻结 '+fmt(k.as_of):''}${Number.isInteger(k.item_count)?'<br>'+k.item_count+' 份本次冻结资料':''}</div>`}
function chatReaderCitation(c){if(c.library!=='reader')return '';const p=c.provenance||{},kind=c.body_kind||p.body_kind||'',podcast=kind==='description_not_transcript'||kind==='podcast_description'||p.feed_kind==='podcast';return `<p class="chat-reader-citation">本次所选原文 · ${podcast?'RSS节目介绍，非音频逐字稿':'已保存的订阅文字，网页全文待核'}<br>发表 ${fmt(c.published_at||p.published_at)} · 收录 ${fmt(c.captured_at||p.captured_at)}<br>保存版本 ${esc(c.version_id||p.version_id||'本次冻结版本')}</p>`}
function chatAnswerHtml(a){return `<p>${esc(a.answer_chinese).replace(/\n/g,'<br>')}</p>${chatKnowledgeScope(a)}${a.etf?`<details><summary>查看本次日K资料</summary>${chatCandles(a.etf)}</details>`:''}${a.citations.length?`<details><summary>原文引用、知识库与论文出处</summary>${a.citations.map(c=>`<p class="small"><b>${esc(c.title||'原文片段')}</b>${c.library==='methods'?'<br>以下是已审阅方法笔记，不是论文逐字全文。':''}</p>${chatKnowledgeCitation(c)}${chatReaderCitation(c)}<blockquote>${esc(c.quote)}</blockquote>${c.provenance?.pdf_pages?`<p class="small muted">原PDF定位页：${esc(c.provenance.pdf_pages.join('、'))} · ${esc(c.provenance.section||'')}</p>`:''}${link(c.url)}`).join('')}</details>`:''}<p class="small muted">研究库截止 ${fmt(a.human_scope.as_of)} · 方法资料截止 ${fmt(a.human_scope.method_as_of)}${a.human_scope.reader?.as_of?'<br>本次阅读资料冻结 '+fmt(a.human_scope.reader.as_of):''}<br>引用/范围已核，模型解释仍需语义复核。</p>${a.limitations.length?`<details><summary>研究局限</summary><p class="small muted">${esc(a.limitations.join('；'))}</p></details>`:''}`}
function renderChatMessages(){
  $('chat-messages').innerHTML=chatDesk.messages.length?chatDesk.messages.map(m=>`<article class="chat-message ${m.role==='user'?'chat-user':'chat-assistant'}"><span class="chat-message-label">${m.role==='user'?'你':'研究助手'} · ${esc(m.contextLabel)}</span>${m.answer?chatAnswerHtml(m.answer):`<p>${esc(m.text).replace(/\n/g,'<br>')}</p>`}${m.record&&typeof narrativeRecordReceiptHtml==='function'?narrativeRecordReceiptHtml(m.record):''}${m.workspaceAction&&typeof workspaceAgentReceiptHtml==='function'?workspaceAgentReceiptHtml(m.workspaceAction):''}</article>`).join(''):'<p class="muted">在叙事或ETF上停留1秒，相关问题会自动填入；你手写的内容会保留。按Enter或点击发送提问，Shift+Enter换行。</p>';
  $('context-chat-send').disabled=chatDesk.running;$('context-chat-send').textContent=chatDesk.running?'正在查证…':'发送';
  $('chat-messages').scrollTop=$('chat-messages').scrollHeight;
}
document.addEventListener('click',guarded(async e=>{
  const recommendation=e.target.closest('[data-chat-recommend]');if(recommendation){const r=chatRecommendations(chatDesk.focus)[Number(recommendation.dataset.chatRecommend)];if(r)stageChat(chatDesk.focus,r.action,r.question);return}
  const common=e.target.closest('[data-chat-common]');if(common){
    if(common.dataset.chatCommon==='subscriptions'){page='subscriptions';location.hash=page;render();if(typeof discoverySetMode==='function')discoverySetMode('sources');setChatOpen(false);return}
    if(common.dataset.chatCommon==='etf'){const c=chatDesk.focus.kind==='etf'?chatDesk.focus:{kind:'etf',id:'159995.SZ',label:'半导体ETF · 159995'};stageChat(c,'etf_technical',NarrativeAttention.recommendations(c)[0].question);return}
    stageChat(chatDesk.focus,'papers',NarrativeAttention.recommendations({kind:'workspace'})[0].question);return;
  }
  const open=e.target.closest('[data-open-context-chat]');if(open){const r=catalogue.records.find(x=>x.narrative_id===open.dataset.openContextChat);if(r)stageChat({kind:'narrative',id:r.narrative_id,label:r.definition.title},'narrative_summary',NarrativeAttention.recommendations({kind:'narrative'})[1].question)}
}));
$('context-chat-launch').onclick=()=>setChatOpen(!chatDesk.open);$('context-chat-close').onclick=()=>setChatOpen(false);
if($('rail-collapse-handle'))$('rail-collapse-handle').onclick=()=>setSidebarCollapsed(!document.body.classList.contains('sidebar-collapsed'));
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&!e.isComposing&&!$('dialog').open&&!$('subscription-manager')?.open&&!$('workspace-welcome')?.open&&chatDesk.open)setChatOpen(false);
  const recommendation=e.target?.closest?.('[data-chat-recommend]');
  if(!recommendation||e.key!=='Enter'||e.shiftKey||e.isComposing||e.keyCode===229)return;
  e.preventDefault();
  if(e.repeat)return;
  const r=chatRecommendations(chatDesk.focus)[Number(recommendation.dataset.chatRecommend)];
  if(r)stageChat(chatDesk.focus,r.action,r.question);
});
$('chat-lock').onclick=()=>{chatAttention.setLocked(!chatAttention.locked);$('chat-lock').setAttribute('aria-pressed',String(chatAttention.locked));$('chat-lock').textContent=chatAttention.locked?'解除锁定':'锁定话题'};
$('context-chat-input').oninput=e=>{chatDesk.inputRevision=(chatDesk.inputRevision||0)+1;chatDesk.draft=e.target.value;chatDesk.draftOrigin=chatDesk.draft?'manual':'empty';if(chatDesk.draft&&!chatDesk.draftContext)chatDesk.draftContext={...chatDesk.focus};if(!chatDesk.draft){chatDesk.draftContext=null;chatDesk.draftAction='research'}renderChatSuggestions()};
$('chat-new-topic').onclick=()=>{const c=chatDesk.draftContext||chatDesk.focus;chatDesk.parents.delete(chatThreadKey(c,chatDesk.draftAction));chatDesk.draftContext=null;chatDesk.draftAction='research';chatDesk.draft='';chatDesk.draftOrigin='empty';chatDesk.inputRevision=(chatDesk.inputRevision||0)+1;$('context-chat-input').value='';if(typeof resetWorkspaceAgentContext==='function')resetWorkspaceAgentContext();if(typeof narrativeRecordDesk!=='undefined'){narrativeRecordDesk.selected=null;narrativeRecordDesk.staged=null}if(typeof clearDiscoveryReadingContext==='function')clearDiscoveryReadingContext();const hint=$('chat-record-hint');if(hint)hint.textContent='可发送RSS/公众号链接，或让助手收藏、查找知识库；/record 记线索。';renderChatSuggestions()};
$('context-chat-input').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();if(!e.repeat&&!chatDesk.running)$('context-chat-form').requestSubmit()}};
$('context-chat-form').onsubmit=guarded(async e=>{
  e.preventDefault();if(chatDesk.running)return;
  const question=$('context-chat-input').value.trim();if(!question)return;
  if(typeof discoveryReadingContextValid==='function'&&!discoveryReadingContextValid(chatDesk.draftContext)){chatDesk.messages.push({role:'assistant',text:'附带原文的阅读对象已经改变，问题草稿已保留。请重新选择片段，或移除附带原文后发送。',contextLabel:'原文阅读'});renderChatMessages();return}
  if(typeof tryWorkspaceAgentAction==='function'){chatDesk.running=true;renderChatMessages();if(await tryWorkspaceAgentAction(question))return;chatDesk.running=false;renderChatMessages()}
  const recordCommand=typeof parseNarrativeRecordCommand==='function'?parseNarrativeRecordCommand(question):null;
  if(recordCommand){await runNarrativeRecordChat(recordCommand,question);return}
  if(!catalogue)throw Error('资料还在读取，请稍候。');
  const context={...(chatDesk.draftContext||chatDesk.focus)},action=chatDesk.draftAction,useKnowledge=chatKnowledgeEnabled();let key;
  chatDesk.running=true;chatDesk.messages.push({role:'user',text:question,contextLabel:chatLabel(context)});renderChatMessages();let job;
  try{const revision=useKnowledge?(await loadKnowledgeState()).revision:null;key=chatThreadKey(context,action,useKnowledge,revision);job=await api('/api/chat/run',{selection:{kind:context.kind,id:context.id},action,question,use_knowledge:useKnowledge,...(useKnowledge?{expected_knowledge_revision:revision}:{}),
    ...(context.studyId?{study_id:context.studyId}:{}),...(context.reading_selection?{reading_selection:{...context.reading_selection}}:{}),parent_job_id:chatDesk.parents.get(key)||null,expected_revision:catalogue.revision,expected_dataset_id:catalogue.scope.dataset_id})}
  catch(error){chatDesk.running=false;chatDesk.messages.push({role:'assistant',text:'本次未发起或未完成：'+error.message,contextLabel:chatLabel(context)});renderChatMessages();return}
  if($('context-chat-input').value.trim()===question&&NarrativeAttention.key(chatDesk.draftContext||chatDesk.focus)===NarrativeAttention.key(context)&&chatDesk.draftAction===action&&JSON.stringify((chatDesk.draftContext||chatDesk.focus)?.reading_selection||null)===JSON.stringify(context.reading_selection||null)){chatDesk.draft='';chatDesk.draftOrigin='empty';$('context-chat-input').value='';chatDesk.draftContext=null;chatDesk.draftAction='research'}renderChatSuggestions();
  const poll=async()=>{try{const result=await api('/api/chat/job',{job_id:job.job_id});if(result.status==='running'){setTimeout(poll,1500);return}
    chatDesk.running=false;
    if(result.status==='completed'&&!result.scope_changed_since_request){if(!result.knowledge_changed_since_request)chatDesk.parents.set(key,job.job_id);chatDesk.messages.push({role:'assistant',answer:result.answer,contextLabel:chatLabel(context)});if(result.knowledge_changed_since_request)chatDesk.messages.push({role:'assistant',text:'知识库在本次回答期间发生变化。以上回答保留提交时的资料版本，下一条问题使用新的知识库范围。',contextLabel:chatLabel(context)})}
    else chatDesk.messages.push({role:'assistant',text:result.scope_changed_since_request?'资料范围已更新，本次结果保留在原范围，请刷新后开启新话题。':'本次查证未完成，记录已保留。可核对后手动重试。',contextLabel:chatLabel(context)});
    renderChatMessages();if(context.studyId&&page==='study'&&typeof loadNarrativeStudy==='function')void loadNarrativeStudy(context.studyId);
  }catch(error){chatDesk.running=false;chatDesk.messages.push({role:'assistant',text:'状态暂未读出，未自动重新调用模型。',contextLabel:chatLabel(context)});renderChatMessages()}};setTimeout(poll,1500);
});
renderChatSuggestions();annotateContextTargets();setSidebarCollapsed(readLayout('sidebar-collapsed',false));setChatOpen(readLayout('chat-open',page==='subscriptions'?false:window.matchMedia('(min-width:1100px)').matches));

// This controller moves only the launcher. Chat contents and opening remain
// owned by setChatOpen; no drag, timer or layout event sends a user message.
function installChatLauncher(){
 const button=$('context-chat-launch'),panel=$('context-chat');
 if(!button?.addEventListener||typeof window.addEventListener!=='function'||button.dataset.launcherReady)return;
 button.dataset.launcherReady='true';
 const storageKey='narrative-radar.ui.chat-launch-position.v1',gap=8,idleMs=3000;
 const clamp=(v,min,max)=>Math.max(min,Math.min(max,v));
 let preferred={edge:'right',ratio:1},drag=null,idle=null,hovered=false,suppressClick=false,wasOpen=chatDesk.open;
 const handledTouches=new Map();
 try{const saved=JSON.parse(localStorage.getItem(storageKey));if(saved&&['left','right'].includes(saved.edge)&&Number.isFinite(saved.ratio)&&saved.ratio>=0&&saved.ratio<=1)preferred={edge:saved.edge,ratio:saved.ratio}}catch{}
 function viewport(){const visual=window.visualViewport;return {left:visual?.offsetLeft||0,top:visual?.offsetTop||0,width:Math.min(document.documentElement.clientWidth||window.innerWidth,visual?.width||window.innerWidth),height:visual?.height||window.innerHeight}}
 function bounds(){const view=viewport(),width=button.offsetWidth||136,height=button.offsetHeight||44;return {view,width,height,minX:view.left+gap,maxX:Math.max(view.left+gap,view.left+view.width-width-gap),minY:view.top+gap,maxY:Math.max(view.top+gap,view.top+view.height-height-gap)}}
 function writePosition(x,y){button.style.left=x+'px';button.style.top=y+'px';button.style.right='auto';button.style.bottom='auto'}
 function avoidPlayer(x,y,b){
  const player=$('podcast-player');if(!player||player.hidden)return y;
  const rect=player.getBoundingClientRect();
  const overlaps=top=>rect.width>0&&rect.height>0&&x<rect.right+gap&&x+b.width>rect.left-gap&&top<rect.bottom+gap&&top+b.height>rect.top-gap;
  if(!overlaps(y))return y;
  const choices=[rect.top-gap-b.height,rect.bottom+gap].filter(top=>top>=b.minY&&top<=b.maxY&&!overlaps(top));
  return choices.length?choices.sort((a,c)=>Math.abs(a-y)-Math.abs(c-y))[0]:y;
 }
 function place(){if(drag?.moved||chatDesk.open)return;const b=bounds(),x=preferred.edge==='left'?b.minX:b.maxX,y=b.minY+preferred.ratio*(b.maxY-b.minY);button.dataset.edge=preferred.edge;writePosition(x,avoidPlayer(x,y,b))}
 function clearIdle(){if(idle!==null)clearTimeout(idle);idle=null}
 function keyboardFocus(){try{return document.activeElement===button&&button.matches(':focus-visible')}catch{return document.activeElement===button}}
 function compact(value){button.classList.toggle('is-compact',value);button.dataset.launcherState=value?'compact':'expanded';place()}
 function schedule(){clearIdle();if(chatDesk.open||drag||hovered||keyboardFocus()||document.hidden)return;idle=setTimeout(()=>{idle=null;if(!chatDesk.open&&!drag&&!hovered&&!keyboardFocus())compact(true)},idleMs)}
 function expand(){clearIdle();compact(false)}
 function save(){try{localStorage.setItem(storageKey,JSON.stringify(preferred))}catch{}}
 function finish(event,cancelled=false){
  if(!drag||event&&event.pointerId!==undefined&&event.pointerId!==drag.id)return;
  const previous=drag;drag=null;button.classList.remove('is-dragging');
  if(previous.type==='touch'){const now=Date.now();for(const [id,until]of handledTouches)if(until<now)handledTouches.delete(id);handledTouches.set(previous.id,now+1200)}
  if(previous.moved){suppressClick=true;if(cancelled)preferred=previous.preferred;else{const b=bounds(),rect=button.getBoundingClientRect();preferred={edge:rect.left+b.width/2<b.view.left+b.view.width/2?'left':'right',ratio:b.maxY>b.minY?clamp((rect.top-b.minY)/(b.maxY-b.minY),0,1):0};save()}}
  if(previous.captured&&button.hasPointerCapture?.(previous.id))button.releasePointerCapture(previous.id);
  place();
  // Touch browsers can omit the compatibility click immediately after a drag.
  // Activate a genuine tap once, then consume only that touch's later click.
  if(previous.type==='touch'&&!cancelled&&!previous.moved&&event){const rect=button.getBoundingClientRect();if(event.clientX>=rect.left&&event.clientX<=rect.right&&event.clientY>=rect.top&&event.clientY<=rect.bottom)button.click()}
  schedule();
 }
 button.addEventListener('pointerdown',event=>{
  if(event.isPrimary===false||event.button!==0||chatDesk.open||drag)return;
  suppressClick=false;clearIdle();const rect=button.getBoundingClientRect();
  drag={id:event.pointerId,type:event.pointerType,x:event.clientX,y:event.clientY,left:rect.left,top:rect.top,grabRatio:rect.width?clamp((event.clientX-rect.left)/rect.width,0,1):0.5,moved:false,captured:false,preferred:{...preferred}};
 });
 window.addEventListener('pointermove',event=>{
  if(!drag||event.pointerId!==drag.id)return;
  const dx=event.clientX-drag.x,dy=event.clientY-drag.y;
  if(!drag.moved&&Math.hypot(dx,dy)<7)return;
  if(!drag.moved){drag.moved=true;expand();drag.left=drag.x-drag.grabRatio*(button.offsetWidth||136);button.classList.add('is-dragging');if(button.setPointerCapture){button.setPointerCapture(event.pointerId);drag.captured=true}}
  if(event.pointerType!=='touch')event.preventDefault();const b=bounds();writePosition(clamp(drag.left+dx,b.minX,b.maxX),clamp(drag.top+dy,b.minY,b.maxY));
 });
 window.addEventListener('pointerup',event=>finish(event));
 window.addEventListener('pointercancel',event=>finish(event,true));
 window.addEventListener('lostpointercapture',event=>{if(event.target===button)finish(event,true)});
 button.addEventListener('click',event=>{
  const legacyTouch=event.sourceCapabilities?.firesTouchEvents===true&&[...handledTouches.values()].some(until=>until>=Date.now());
  if(legacyTouch||event.detail>0&&suppressClick){suppressClick=false;event.preventDefault();event.stopImmediatePropagation()}
 },true);
 document.addEventListener('pointerdown',event=>handledTouches.delete(event.pointerId),true);
 document.addEventListener('click',event=>{if(event.pointerType==='touch'&&(handledTouches.get(event.pointerId)||0)>=Date.now()){handledTouches.delete(event.pointerId);event.preventDefault();event.stopImmediatePropagation()}},true);
 button.addEventListener('pointerenter',event=>{if(event.pointerType==='touch')return;hovered=true;expand()});
 button.addEventListener('pointerleave',event=>{if(event.pointerType==='touch')return;hovered=false;schedule()});
 button.addEventListener('focus',()=>{expand();schedule()});
 button.addEventListener('blur',schedule);
 button.addEventListener('keydown',event=>{
  if(event.altKey||event.ctrlKey||event.metaKey||!['ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(event.key))return;
  event.preventDefault();if(drag)finish(null,true);expand();
  const b=bounds(),step=event.shiftKey?48:16,rect=button.getBoundingClientRect();
  if(event.key==='ArrowLeft'||event.key==='ArrowRight')preferred.edge=event.key==='ArrowLeft'?'left':'right';
  else preferred.ratio=b.maxY>b.minY?clamp((rect.top+(event.key==='ArrowUp'?-step:step)-b.minY)/(b.maxY-b.minY),0,1):0;
  save();place();schedule();
 });
 function sync(){const changed=wasOpen!==chatDesk.open;wasOpen=chatDesk.open;if(chatDesk.open){if(drag)finish(null,true);clearIdle()}else{if(changed)expand();else place();if(changed)schedule()}}
 const observer=new MutationObserver(sync);observer.observe(document.body,{attributes:true,attributeFilter:['class']});observer.observe(panel,{attributes:true,attributeFilter:['hidden']});
 const player=$('podcast-player');if(player)observer.observe(player,{attributes:true,attributeFilter:['hidden','class']});
 if(typeof ResizeObserver==='function'&&player)new ResizeObserver(place).observe(player);
 function resize(){if(drag)finish(null,true);place()}
 window.addEventListener('resize',resize);window.visualViewport?.addEventListener('resize',resize);window.visualViewport?.addEventListener('scroll',resize);
 window.addEventListener('blur',()=>{hovered=false;finish(null,true);schedule()});
 document.addEventListener('visibilitychange',()=>{if(document.hidden){finish(null,true);clearIdle()}else{place();schedule()}});
 compact(false);schedule();
}
installChatLauncher();
