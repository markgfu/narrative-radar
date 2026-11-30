'use strict';
// Explicitly saved, versioned personal material. Browsing never imports a source.
const knowledgeDesk={state:null,items:[],tags:[],id:null,document:null,query:'',kind:'all',tag:'',archived:false,loading:false,readerLoading:false,error:null,serial:0,readerSerial:0,drafts:new Map(),saveDrafts:new Map(),saving:new Set()};
const knowledgeArray=v=>Array.isArray(v)?v:[];
const knowledgeKinds={article:'文章 / 社交正文',podcast:'播客节目介绍',evidence:'文章 / 社交正文',subscription:'订阅文字',podcast_description:'播客节目介绍',podcast_note:'播客随记 · 我的转述',saved_excerpt:'原文摘录',pasted_excerpt:'粘贴片段 · 原文待核',idea:'我的想法',note:'个人随记',sector_column:'ETF栏目日报'};
function knowledgeKind(item){const p=item.provenance||{},bodyKind=item.body_kind||p.body_kind||'',quoteKind=item.quote_kind||p.quote_kind||'';if(bodyKind==='saved_sector_column_report')return 'sector_column';if(item.source_kind==='note'||item.kind==='note'){if(p.note_kind)return p.note_kind;if(bodyKind==='user_hearing_paraphrase'||quoteKind==='user_hearing_paraphrase')return 'podcast_note';if(bodyKind==='saved_text_exact_excerpt')return 'saved_excerpt';if(bodyKind==='user_idea')return 'idea';if(bodyKind==='user_pasted_unverified')return 'pasted_excerpt'}if(bodyKind==='description_not_transcript'||quoteKind==='podcast_description_not_spoken_quote'||item.kind==='podcast'||item.feed_kind==='podcast')return 'podcast_description';return item.content_kind||item.kind||'article'}
function knowledgeKindLabel(item){return knowledgeKinds[knowledgeKind(item)]||'已保存文字'}
function knowledgeItemSource(item){return item.source||item.provenance||{}}
function knowledgeTime(value){return value&&Number.isFinite(Date.parse(value))?fmt(value):'未记录'}
function knowledgePublished(item){const s=knowledgeItemSource(item),at=item.published_at||s.published_at,day=item.published_date||s.published_date,precision=item.time_precision||s.time_precision||'';if(at)return knowledgeTime(at)+(/minute|分钟/.test(precision)?'（秒未知）':'');return /^\d{4}-\d{2}-\d{2}$/.test(day||'')?day+'（时分未知）':'未记录'}
function knowledgeSourceNotice(item){const kind=knowledgeKind(item),bodyKind=item.body_kind||knowledgeItemSource(item).body_kind||'',noteKind=item.note_kind||knowledgeItemSource(item).note_kind;if(bodyKind==='saved_sector_column_report')return '已收藏的日报版本，保留材料摘读和来源链接。';if(bodyKind==='saved_text_completeness_unverified')return '已保存来源文字，整篇完整性待核。';if(kind==='podcast_note'||noteKind==='podcast_note')return '播客随记保存的是用户转述和播放位置，引用随记不等于节目原话。';if(kind==='podcast_description'||bodyKind==='podcast_description'||bodyKind==='description_not_transcript'||knowledgeItemSource(item).feed_kind==='podcast')return '已保存RSS节目介绍；未取得音频逐字稿，不代表已经收听或转录。';if(kind==='pasted_excerpt'||kind==='idea')return '用户提供的片段或想法；外部原文、发表日期及事实需另行核对。';if(kind==='saved_excerpt')return '已存原文中的摘录；保存字符位置和原文版本，片段仍须结合上下文判断。';return '只依据这份已保存的文字版本阅读和引用，来源事实与解释分别核对。'}
function knowledgeDraft(item){if(!knowledgeDesk.drafts.has(item.id))knowledgeDesk.drafts.set(item.id,{tags:knowledgeArray(item.tags).join('，'),use_agent:item.use_agent===true});return knowledgeDesk.drafts.get(item.id)}
function knowledgeSettingsDirty(item){const draft=knowledgeDraft(item);return draft.tags!==knowledgeArray(item.tags).join('，')||draft.use_agent!==(item.use_agent===true)}
function knowledgeTags(value){return String(value||'').split(/[，,\n]/).map(v=>v.trim()).filter(Boolean)}
function knowledgeVisible(){return knowledgeDesk.items.filter(i=>knowledgeDesk.archived?i.active===false:i.active!==false)}
function knowledgeScopeHtml(){const s=knowledgeDesk.state;if(!s)return '<span>知识库范围待读取</span>';return `<span>${esc(s.active_count??s.active_items??knowledgeDesk.items.filter(i=>i.active!==false).length)} 份在库资料</span><span>${esc(s.agent_enabled_count??0)} 份允许助手检索</span><span>版本 ${esc(s.revision)}</span>`}
function knowledgeListHtml(){const items=knowledgeVisible();return `<div class="knowledge-list-heading"><b>${knowledgeDesk.archived?'已归档资料':'我的收藏'}</b><span>${items.length} 份</span></div>${knowledgeDesk.loading&&!knowledgeDesk.items.length?'<p class="empty">正在读取本机知识库…</p>':items.map(item=>`<button class="knowledge-card ${item.id===knowledgeDesk.id?'selected':''}" data-knowledge-open="${esc(item.id)}" aria-pressed="${item.id===knowledgeDesk.id}"><span class="knowledge-card-label">${esc(knowledgeKindLabel(item))}<small>${item.use_agent&&item.active!==false?'助手可检索':'仅供我阅读'}</small></span><b>${esc(item.title||'保存的文字')}</b><span class="knowledge-preview">${esc(item.preview||item.excerpt||'')}</span><span class="knowledge-card-meta">${esc(knowledgeItemSource(item).source_name||item.source_name||'个人资料')} · 收藏 ${knowledgeTime(item.saved_at||item.created_at)}</span>${knowledgeArray(item.tags).length?`<span class="knowledge-card-tags">${item.tags.map(t=>`<i>${esc(t)}</i>`).join('')}</span>`:''}</button>`).join('')||`<div class="knowledge-empty"><span>▤</span><b>${knowledgeDesk.archived?'还没有归档资料':'把关心的内容留下来'}</b><p>阅读文章或节目介绍时点击“收藏到知识库”；收听观点先写随记，再收藏。</p><button data-page="subscriptions">去叙事发现 →</button><button data-knowledge-new>记下内容 / 新想法</button></div>`}`}
function knowledgeReaderHtml(){
 if(knowledgeDesk.readerLoading)return '<div class="knowledge-empty"><p>正在打开保存的文字版本…</p></div>';
 const item=knowledgeDesk.document;
 if(!item)return '<div class="knowledge-empty"><span>⌕</span><b>回读自己的资料</b><p>从左侧选择收藏，查看原文、来源与日期。</p><small>每份资料可分别设置是否允许助手引用。</small></div>';
 const s=knowledgeItemSource(item),sourceLink=item.url||s.url;
 return `<header class="knowledge-reading-heading">
 <div class="knowledge-reading-meta"><span>${esc(knowledgeKindLabel(item))}</span><span id="knowledge-reader-use-status">${item.active===false?'已归档 · 助手不检索':item.use_agent?'助手可检索':'仅供我阅读'}</span></div>
 <h2>${esc(item.title||'保存的文字')}</h2>
 <p class="knowledge-publication">${esc(s.source_name||item.source_name||'我的资料')} · 原文发表 ${esc(knowledgePublished(item))}</p>
 ${Number.isFinite(item.playback_seconds??s.playback_seconds)?`<p>随记收听位置 ${typeof notesPlayback==='function'?notesPlayback(item.playback_seconds??s.playback_seconds):esc(item.playback_seconds??s.playback_seconds)+'秒'}</p>`:''}
 <div class="actions">${sourceLink?link(sourceLink,'来源页面'):''}<button data-knowledge-chat="${esc(item.id)}" ${item.active===false||!item.use_agent?'disabled title="在资料设置中允许助手引用后可用"':''}>问助手这份资料</button><a href="#settings/knowledge/${encodeURIComponent(item.id)}">资料设置 →</a></div>
 <p class="knowledge-source-notice">${esc(knowledgeSourceNotice(item))}</p>
 </header>
 <div class="original knowledge-reading-body" tabindex="0" aria-label="已收藏文字">${esc(item.body||item.text||'保存的正文暂不可读。')}</div>
 ${item.comment||s.comment?`<div class="knowledge-personal-comment"><b>我的备注</b><p>${esc(item.comment||s.comment)}</p></div>`:''}
 <details class="knowledge-reader-integrity"><summary>来源时间与保存版本</summary><p>原文发表 ${esc(knowledgePublished(item))}${item.edited_at||s.edited_at?'<br>页面编辑 '+knowledgeTime(item.edited_at||s.edited_at)+'（不替代首次发表）':''}<br>${item.source_kind==='note'?'随记保存':'原文收录'} ${knowledgeTime(item.captured_at||s.captured_at)}<br>收藏 ${knowledgeTime(item.saved_at||item.created_at)}</p>${s.note_source?.title?`<p>随记来源：${esc(s.note_source.source_name||'已存信源')} · ${esc(s.note_source.title)}</p>`:''}<p>保存版本 ${esc(item.id)}<br>正文校验 ${esc(item.body_hash||s.body_hash||'待核')}</p></details>`;
}
function knowledgeSettingsForm(item){
 const draft=knowledgeDraft(item),busy=knowledgeDesk.saving.has(item.id);
 return `<form id="knowledge-edit-form" class="knowledge-edit" data-knowledge-id="${esc(item.id)}"><label>主题标签<input id="knowledge-item-tags" maxlength="500" placeholder="例如：AI，就业，半导体" value="${esc(draft.tags)}"></label><label class="knowledge-agent-check"><input id="knowledge-item-use-agent" type="checkbox" ${draft.use_agent?'checked':''}>允许侧边助手检索和引用这份资料</label><p>只有在库且启用的资料会参与检索。归档后原文仍保留。</p><p id="knowledge-edit-status" class="small muted" role="status">${knowledgeSettingsDirty(item)?'有未保存的修改':''}</p><div class="actions"><button type="submit" ${knowledgeDesk.saving.has(item.id)?'disabled':''}>${knowledgeDesk.saving.has(item.id)?'正在保存…':'保存设置'}</button><button type="button" data-knowledge-archive="${esc(item.id)}" ${busy?'disabled':''}>${item.active===false?'恢复到知识库':'归档这份资料'}</button></div></form>`;
}
function renderKnowledgeLibrary(){
 return `<div class="knowledge-page"><div class="page-head"><div><h1>知识库</h1><p>回读收藏和随记，让助手按你允许的范围引用。</p></div><div class="actions"><button type="button" data-notes-inbox>我的随记</button><button type="button" data-knowledge-new>＋ 记下内容</button></div></div>
 <section class="knowledge-scope" aria-label="知识库引用范围">${knowledgeScopeHtml()}</section>
 <div class="knowledge-library-tools"><form id="knowledge-search-form" class="knowledge-search"><input id="knowledge-query" maxlength="200" aria-label="检索我的知识库" placeholder="搜索标题、正文、标签…" value="${esc(knowledgeDesk.query)}"><select id="knowledge-kind" aria-label="知识库内容类型" ${knowledgeDesk.archived?'disabled':''}><option value="all">全部内容</option>${[['article','文章 / 社交正文'],['podcast','播客节目介绍'],['note','个人随记 / 摘录']].map(([k,v])=>`<option value="${k}" ${knowledgeDesk.kind===k?'selected':''}>${v}</option>`).join('')}</select><select id="knowledge-tag" aria-label="知识库标签"><option value="">全部标签</option>${knowledgeDesk.tags.map(t=>`<option value="${esc(t)}" ${knowledgeDesk.tag===t?'selected':''}>${esc(t)}</option>`).join('')}</select><button type="submit">查找</button></form>
 <div class="knowledge-status-tabs"><div><button data-knowledge-status="active" aria-pressed="${!knowledgeDesk.archived}">在库</button><button data-knowledge-status="archived" aria-pressed="${knowledgeDesk.archived}">已归档</button></div><button class="subtle" data-knowledge-reload>刷新收藏</button></div></div>
 ${knowledgeDesk.error?`<p class="notice warm" role="status">${esc(knowledgeDesk.error)}</p>`:''}<section class="knowledge-workspace"><aside class="knowledge-list" id="knowledge-list" aria-label="收藏列表">${knowledgeListHtml()}</aside><section class="knowledge-reading" id="knowledge-reading" aria-label="收藏阅读区">${knowledgeReaderHtml()}</section></section></div>`;
}
function knowledgeStateOlder(value){return Number.isInteger(value?.revision)&&Number.isInteger(knowledgeDesk.state?.revision)&&value.revision<knowledgeDesk.state.revision}
function knowledgeAcceptState(value){if(value&&!knowledgeStateOlder(value))knowledgeDesk.state=value}
async function loadKnowledgeState(){const state=await api('/api/knowledge/state');knowledgeAcceptState(state.state||state);updateKnowledgeChatHint();return knowledgeDesk.state}
function updateKnowledgeChatHint(){const node=$('chat-knowledge-status');if(node)node.textContent=knowledgeDesk.state?`${knowledgeDesk.state.agent_enabled_count??0} 份已收藏且启用 · v${knowledgeDesk.state.revision}`:'发送前核对已收藏且启用的资料';if(typeof queueReaderAssociations==='function')queueReaderAssociations()}
async function loadKnowledgeLibrary(id=null,readerGuard=null){
 const serial=++knowledgeDesk.serial;knowledgeDesk.loading=true;knowledgeDesk.error=null;
 try{
  const result=await api('/api/knowledge/list',{query:knowledgeDesk.query,kind:knowledgeDesk.archived?'archived':knowledgeDesk.kind,tag:knowledgeDesk.tag||null});
  if(serial!==knowledgeDesk.serial||readerGuard&&(page!=='knowledge'||knowledgeDesk.id!==readerGuard.id||knowledgeDesk.readerSerial!==readerGuard.serial))return;
  if(knowledgeStateOlder(result.state)){knowledgeDesk.error='资料设置已有更新，已保留较新的状态；可刷新收藏读取。';return}
  knowledgeDesk.items=knowledgeArray(result.items);knowledgeDesk.tags=knowledgeArray(result.tags);knowledgeAcceptState(result.state);updateKnowledgeChatHint();
  const selected=id||knowledgeDesk.id;
  if(selected&&knowledgeVisible().some(i=>i.id===selected))await loadKnowledgeDocument(selected,false);
  else{knowledgeDesk.id=null;knowledgeDesk.document=null;knowledgeDesk.readerSerial++}
 }catch(e){if(serial===knowledgeDesk.serial)knowledgeDesk.error=e.message}
 finally{if(serial===knowledgeDesk.serial){knowledgeDesk.loading=false;if(page==='knowledge')render()}}
}
async function loadKnowledgeDocument(id,rerender=true){
 const serial=++knowledgeDesk.readerSerial;
 if(knowledgeDesk.document?.id!==id)knowledgeDesk.document=null;
 knowledgeDesk.id=id;knowledgeDesk.readerLoading=true;
 if(rerender&&page==='knowledge')render();
 try{
  const result=await api('/api/knowledge/document',{id});
  if(serial!==knowledgeDesk.readerSerial||knowledgeDesk.id!==id)return;
  const item=result.item||result.document||result,current=knowledgeDesk.document;
  if(item?.id!==id)throw Error('资料身份不匹配，请重新打开。');
  if(knowledgeStateOlder(result.state)||current?.id===id&&Number.isInteger(current.settings_revision)&&Number.isInteger(item.settings_revision)&&item.settings_revision<current.settings_revision){knowledgeDesk.error='资料设置已有更新，已保留较新的状态；请重新打开资料。';return}
  knowledgeDesk.document=item;knowledgeAcceptState(result.state);updateKnowledgeChatHint();
 }finally{if(serial===knowledgeDesk.readerSerial){knowledgeDesk.readerLoading=false;if(rerender&&page==='knowledge')render()}}
}
function knowledgeSavePayload(selection,tags,useAgent){return {selection:{...selection},tags:knowledgeTags(tags),use_agent:useAgent===true}}
async function saveKnowledgeSelection(selection,tags=[],useAgent=true){const result=await api('/api/knowledge/save',knowledgeSavePayload(selection,Array.isArray(tags)?tags.join('，'):tags,useAgent));knowledgeAcceptState(result.state);updateKnowledgeChatHint();return result}
function openKnowledgeSave(selection,title='当前文字'){const key=JSON.stringify(selection),draft=knowledgeDesk.saveDrafts.get(key)||{selection:{...selection},tags:'',use_agent:true,saving:false};knowledgeDesk.saveDrafts.set(key,draft);modal('收藏到我的知识库',`<p>保存：<b>${esc(title)}</b></p><p class="small muted">${selection.kind==='sector_column'?'保存本期日报版本、摘读和来源链接。':selection.kind==='sector_column_article'?'保存这篇文章的已存文字版本和来源。':'保存当前已存文字版本和来源；这一步不重新抓取内容，也不调用模型。播客节目介绍和收听随记分别保留。'}</p><form id="knowledge-save-form"><label>主题标签<input id="knowledge-save-tags" maxlength="500" placeholder="AI，就业，产业" value="${esc(draft.tags)}"></label><label class="knowledge-agent-check"><input id="knowledge-save-agent" type="checkbox" ${draft.use_agent?'checked':''}>允许侧边助手检索和引用</label><button type="submit" class="primary" ${draft.saving?'disabled':''}>收藏这一份</button></form>`);const form=$('knowledge-save-form'),remember=()=>{draft.tags=$('knowledge-save-tags').value;draft.use_agent=$('knowledge-save-agent').checked===true};form.oninput=remember;form.onchange=remember;form.onsubmit=guarded(async e=>{e.preventDefault();if(draft.saving)return;remember();draft.saving=true;const button=form.querySelector('button');if(button)button.disabled=true;try{const result=await saveKnowledgeSelection(draft.selection,draft.tags,draft.use_agent);knowledgeDesk.saveDrafts.delete(key);if($('knowledge-save-form')===form)$('dialog').close();notice(result.already_saved?'这一文字版本已在知识库，保留已有标签和助手范围。':'已收藏到知识库，助手可按你启用的资料范围检索。');if(page==='knowledge')await loadKnowledgeLibrary(result.item?.id)}finally{draft.saving=false;if(button?.isConnected)button.disabled=false}})}
function openKnowledgeChat(item){if(item.active===false||!item.use_agent)throw Error('先把这份资料恢复到知识库，并允许助手检索。');if($('chat-use-knowledge'))$('chat-use-knowledge').checked=true;stageChat({kind:'knowledge',id:item.id,label:item.title||'知识库资料'},'research','请基于这份知识库资料解释主要观点，结合已有研究资料核对条件和相反解释，保留来源引用。')}
function bindKnowledgeLibrary(){
 if(page!=='knowledge')return;
 const form=$('knowledge-search-form');
 if(form){const remember=()=>{knowledgeDesk.query=$('knowledge-query').value;knowledgeDesk.kind=$('knowledge-kind').value;knowledgeDesk.tag=$('knowledge-tag').value};form.oninput=remember;form.onchange=remember;form.onsubmit=guarded(async e=>{e.preventDefault();remember();await loadKnowledgeLibrary()})}
 bindKnowledgeSettings(knowledgeDesk.document,async (id,serial)=>{
  if(page==='knowledge'&&knowledgeDesk.id===id&&knowledgeDesk.readerSerial===serial)await loadKnowledgeLibrary(id,{id,serial});
 });
}
function bindKnowledgeSettings(item,reload,revision=knowledgeDesk.state?.revision){
 const edit=$('knowledge-edit-form');
 if(edit&&item){
  const id=edit.dataset.knowledgeId,draft=knowledgeDraft(item);
  const remember=()=>{draft.tags=$('knowledge-item-tags').value;draft.use_agent=$('knowledge-item-use-agent').checked===true;const status=$('knowledge-edit-status');if(status)status.textContent=knowledgeSettingsDirty(item)?'有未保存的修改':''};
  edit.oninput=remember;edit.onchange=remember;
  edit.onsubmit=guarded(async e=>{
   e.preventDefault();if(knowledgeDesk.saving.has(id))return;remember();
   if(!Number.isInteger(revision))throw Error('知识库版本不可用，请刷新后保存。');
   const submitted={tags:draft.tags,use_agent:draft.use_agent},readerSerial=knowledgeDesk.readerSerial;
   knowledgeDesk.saving.add(id);const button=edit.querySelector('button[type="submit"]');if(button)button.disabled=true;
   try{
    const result=await api('/api/knowledge/update',{id,changes:{tags:knowledgeTags(submitted.tags),use_agent:submitted.use_agent},expected_revision:revision});
    knowledgeAcceptState(result.state);
    updateKnowledgeChatHint();
    await reload(id,readerSerial);
    const stillUnchanged=knowledgeDesk.drafts.get(id)===draft&&draft.tags===submitted.tags&&draft.use_agent===submitted.use_agent;
    if(stillUnchanged)knowledgeDesk.drafts.delete(id);
    notice(stillUnchanged?'标签和助手资料范围已保存。':'已保存本次提交；之后写下的修改仍是未保存草稿。');
   }finally{
    knowledgeDesk.saving.delete(id);
    if(button?.isConnected)button.disabled=false;
    if($('knowledge-edit-form')!==edit&&$('knowledge-edit-form')?.dataset.knowledgeId===id)render();
   }
  });
 }
}

document.addEventListener('click',guarded(async e=>{
 if(e.target.closest('[data-knowledge-new]')){if(typeof openNarrativeNote!=='function')throw Error('随记功能还在读取，请稍候。');openNarrativeNote({kind:'idea',save_knowledge:true});return}
 const open=e.target.closest('[data-knowledge-open]');if(open){await loadKnowledgeDocument(open.dataset.knowledgeOpen);return}
 if(e.target.closest('[data-knowledge-reload]')){await loadKnowledgeLibrary();return}
 const status=e.target.closest('[data-knowledge-status]');if(status){knowledgeDesk.archived=status.dataset.knowledgeStatus==='archived';knowledgeDesk.readerSerial++;knowledgeDesk.id=null;knowledgeDesk.document=null;await loadKnowledgeLibrary();return}
 const chat=e.target.closest('[data-knowledge-chat]');if(chat){const item=knowledgeDesk.document;if(item?.id===chat.dataset.knowledgeChat)openKnowledgeChat(item);return}
 const archive=e.target.closest('[data-knowledge-archive]');if(archive){const item=page==='settings'&&typeof settingsKnowledgeItem==='function'?settingsKnowledgeItem():knowledgeDesk.document;if(item?.id!==archive.dataset.knowledgeArchive||knowledgeDesk.saving.has(item.id))return;const readerSerial=knowledgeDesk.readerSerial;const revision=page==='settings'&&typeof settingsKnowledgeRevision==='function'?settingsKnowledgeRevision():knowledgeDesk.state?.revision;if(!Number.isInteger(revision))throw Error('知识库版本不可用，请刷新后保存。');const result=await api('/api/knowledge/update',{id:item.id,changes:{active:item.active===false},expected_revision:revision});knowledgeAcceptState(result.state);updateKnowledgeChatHint();if(page==='knowledge'&&knowledgeDesk.id===item.id&&knowledgeDesk.readerSerial===readerSerial){knowledgeDesk.id=null;knowledgeDesk.document=null;await loadKnowledgeLibrary()}if(page==='settings'&&typeof reloadSettingsKnowledge==='function')await reloadSettingsKnowledge(item.id);notice(item.active===false?'资料已恢复。':'资料已归档，助手不再检索这份资料。');return}
 if(e.target.closest('[data-knowledge-subscription]')){const d=typeof sourceDesk==='undefined'?null:sourceDesk.reader;if(!d?.entry)throw Error('请先打开已收录内容。');openKnowledgeSave({kind:'subscription',id:d.entry.id,version_id:d.entry.version_id},d.sources?.[0]?.title);return}
 const story=e.target.closest('[data-knowledge-story]');if(story){const d=typeof storyDesk==='undefined'?null:storyDesk.detail,s=d?.sources?.[Number(story.dataset.knowledgeStory)];if(!s)throw Error('来源已切换，请重新打开。');const selection=d.entry.kind==='subscription'?{kind:'subscription',id:d.entry.id,version_id:d.entry.version_id}:{kind:'evidence',id:s.document_id};openKnowledgeSave(selection,s.title);return}
 const note=e.target.closest('[data-knowledge-note]');if(note){const id=note.dataset.knowledgeNote,details=typeof narrativeNotesDesk==='undefined'?null:narrativeNotesDesk.details.get(id),item=details?.note;openKnowledgeSave({kind:'note',id},item?.source?.title||item?.text?.slice(0,60)||'我的随记');return}
 if(e.target.closest('[data-knowledge-evidence]')){const d=window.narrativeEvidenceReader;if(!d?.document_id)throw Error('请重新打开已存原文。');openKnowledgeSave({kind:'evidence',id:d.document_id},d.title);return}
 if(e.target.closest('[data-knowledge-tracking]')){const d=window.narrativeTrackingReader;if(!d?.selection)throw Error('追踪来源已切换，请重新打开。');openKnowledgeSave(d.selection,d.title)}
}));
globalThis.saveKnowledgeSelection=saveKnowledgeSelection;globalThis.openKnowledgeChat=openKnowledgeChat;
